"""Configuration Status Panel with system logs toggle

Provides UI controls for configuration without modifying ML models,
pipeline logic, or auto-starting ingestion.
"""

import platform
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
    QGroupBox, QGridLayout, QPushButton, QComboBox, QCheckBox, QScrollArea,
    QSystemTrayIcon,
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont

from soc_copilot.security.network import online_enrichment_enabled

from ..config import ConfigManager
from ..kill_switch import KillSwitch
from .assistant_prefs import online_ai_preference, set_online_ai_preference
from .providers_panel import ProvidersCard
from .theme import ThemeManager, set_role, PAGE_MARGIN, PAGE_SPACING
from .motion import crossfade_window
from .components import PageHeader, SettingsCard, Switch, setting_row, text_button
from .icons import icon_label
from .notifications import NOTIFY_PRIORITIES
from .state_constants import (
    get_ingestion_state, get_governance_state,
    INGESTION_STATES, GOVERNANCE_STATES,
    GovernanceState
)


def _palette():
    return ThemeManager.instance().palette


class ToggleSwitch(Switch):
    """Legacy API (``is_on`` / ``set_state`` / ``on_toggle``) on ``Switch``."""

    def __init__(self, initial_state: bool = False, on_toggle=None):
        super().__init__("")
        self.setChecked(bool(initial_state))
        self._on_toggle = on_toggle
        self.toggled.connect(self._emit_toggle)

    def _emit_toggle(self, state: bool):
        if self._on_toggle:
            self._on_toggle(state)

    def is_on(self) -> bool:
        return self.isChecked()

    def set_state(self, state: bool):
        """Set without invoking the callback."""
        self.blockSignals(True)
        self.setChecked(bool(state))
        self.blockSignals(False)
        self.update()


class StatusIndicator(QFrame):
    """Status row: coloured dot, muted label, value."""

    def __init__(self, label: str, status: str = "Unknown", color: str | None = None):
        super().__init__()
        self._init_ui(label, status, color or _palette().text_muted)

    def _init_ui(self, label: str, status: str, color: str):
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)

        self.dot = QLabel("●")
        self.dot.setFixedWidth(12)
        layout.addWidget(self.dot)

        self._label_widget = QLabel(label)
        self._label_widget.setMinimumWidth(150)
        layout.addWidget(self._label_widget)

        self.status_label = QLabel(status)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label, 1)

        self.setLayout(layout)
        # Sit on the card, not on the window background
        self.setStyleSheet("StatusIndicator { background: transparent; }")
        self._color = color
        self._apply_theme()
        ThemeManager.instance().theme_changed.connect(self._apply_theme)

    def _apply_theme(self):
        self._label_widget.setStyleSheet(
            f"color: {_palette().text_muted}; font-size: 12px;"
        )
        self.status_label.setStyleSheet("font-size: 12px;")
        self._update_dot()

    def _update_dot(self):
        self.dot.setStyleSheet(f"color: {self._color}; font-size: 10px;")

    def update_status(self, status: str, color: str):
        """Update status text and color"""
        self._color = color
        self.status_label.setText(status)
        self._update_dot()


class ConfigPanel(QWidget):
    """Configuration Status Panel with toggle and status display

    Displays:
    - System Logs toggle (writes to YAML, does NOT start ingestion)
    - Restart Required warning when config changes
    - Read-only status indicators for system state
    """

    system_logs_toggled = Signal(bool)  # saved; takes effect after a restart

    def __init__(self, bridge=None, project_root: Optional[Path] = None):
        super().__init__()
        self.bridge = bridge

        if project_root is None:
            # Bundled files next to the code; what the app writes in the
            # data folder (core.paths.data_root)
            from soc_copilot.core.paths import data_root
            project_root = Path(__file__).parent.parent.parent.parent.parent
            data_dir = data_root()
        else:
            data_dir = Path(project_root)  # tests: one folder for both
        self.project_root = Path(project_root)

        self.config_manager = ConfigManager(self.project_root, data_dir)
        self.kill_switch = KillSwitch(data_dir)

        self._config_changed = False
        self._init_ui()
        self._refresh_status()

    def _init_ui(self):
        layout = QVBoxLayout()
        layout.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN)
        layout.setSpacing(PAGE_SPACING)

        self.header = PageHeader(
            "Settings", "settings",
            "Changes apply immediately and are saved for next launch.",
        )
        layout.addWidget(self.header)
        tm = ThemeManager.instance()

        # ----- Appearance ----------------------------------------------
        appearance = SettingsCard("Appearance", "How the app looks.", "grid")
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark", "Light"])
        self.theme_combo.setCurrentIndex(0 if tm.theme_name == "dark" else 1)
        self.theme_combo.setMinimumWidth(120)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        appearance.add(setting_row("Theme", "Dark or light interface.", self.theme_combo))

        self.colorblind_check = Switch()
        self.colorblind_check.setAccessibleName("Colour-blind-safe severity colours")
        self.colorblind_check.setChecked(tm.colorblind)
        self.colorblind_check.toggled.connect(self._on_colorblind_toggled)
        appearance.add(setting_row(
            "Colour-blind-safe severities",
            "Use the Okabe-Ito palette for severity colours.",
            self.colorblind_check,
        ))

        self.reduce_motion_check = Switch()
        self.reduce_motion_check.setAccessibleName("Reduce motion")
        self.reduce_motion_check.setToolTip(
            "Turn off page fades, sliding panels and animated counters"
        )
        self.reduce_motion_check.setChecked(tm.reduce_motion)
        self.reduce_motion_check.toggled.connect(
            ThemeManager.instance().set_reduce_motion
        )
        appearance.add(setting_row(
            "Reduce motion",
            "Turn off page fades, sliding panels and animated counters.",
            self.reduce_motion_check,
        ))
        layout.addWidget(appearance)

        # ----- Notifications (UX-8) -------------------------------------
        # Enabled once MainWindow attaches its AlertNotifier.
        self.notifier = None
        notifications = SettingsCard(
            "Notifications", "System-tray alerts for new high-priority detections.", "bell"
        )
        self._notifications_group = notifications
        self.notify_enabled_check = Switch()
        self.notify_enabled_check.setAccessibleName("Desktop notifications for new alerts")
        self.notify_enabled_check.setToolTip(
            "Show a system-tray notification when a new alert arrives "
            "(also available from the tray icon menu)"
        )
        self.notify_enabled_check.toggled.connect(self._on_notify_enabled_toggled)
        notifications.add(setting_row(
            "Desktop notifications",
            "Notify when a new alert arrives. Also available from the tray icon menu.",
            self.notify_enabled_check,
        ))
        priorities = QWidget()
        priorities.setStyleSheet("background: transparent;")
        prio_layout = QHBoxLayout(priorities)
        prio_layout.setContentsMargins(0, 0, 0, 0)
        prio_layout.setSpacing(18)
        self.notify_priority_checks = {}
        for priority in NOTIFY_PRIORITIES:
            check = Switch(priority)
            check.toggled.connect(
                lambda on, p=priority: self._on_notify_priority_toggled(p, on)
            )
            prio_layout.addWidget(check)
            self.notify_priority_checks[priority] = check
        notifications.add(setting_row("Notify for", "", priorities))
        self.notify_tray_note = QLabel("")
        set_role(self.notify_tray_note, "pageSubtitle")
        notifications.add(self.notify_tray_note)
        notifications.setEnabled(False)
        layout.addWidget(notifications)

        # ----- Assistant (Milestone 7) ----------------------------------
        assistant = SettingsCard(
            "Assistant", "How the Assistant answers typed questions.", "message-square"
        )
        self.assistant_ai_check = Switch()
        self.assistant_ai_check.setAccessibleName("Use online AI for typed questions")
        self.assistant_ai_check.setChecked(online_ai_preference())
        self.assistant_ai_check.toggled.connect(set_online_ai_preference)
        assistant.add(setting_row(
            "Use online AI for typed questions",
            "Sends your question, the selected alert and up to 5 related log "
            "lines to the report AI provider. Quick buttons always stay on "
            "this machine.",
            self.assistant_ai_check,
        ))
        self.assistant_ai_note = QLabel("")
        set_role(self.assistant_ai_note, "pageSubtitle")
        self.assistant_ai_note.setWordWrap(True)
        assistant.add(self.assistant_ai_note)
        self._assistant_card = assistant
        self._refresh_assistant_ai()
        layout.addWidget(assistant)

        # ----- Data collection --------------------------------------------
        collection = SettingsCard(
            "Data collection", "Sources SOC Copilot reads from this machine.", "database"
        )
        initial_state = self.config_manager.get_system_logs_enabled()
        self.system_logs_toggle = ToggleSwitch(initial_state, self._on_toggle_changed)
        self.system_logs_toggle.setAccessibleName("Enable system logs")
        collection.add(setting_row(
            "System log ingestion",
            "Read Windows event logs. Needs administrator rights and a restart.",
            self.system_logs_toggle,
        ))

        # Restart notice (hidden until the toggle changes)
        self.restart_warning = QFrame()
        self.restart_warning.setObjectName("restartWarning")
        warning_layout = QHBoxLayout()
        warning_layout.setContentsMargins(12, 8, 12, 8)
        warning_layout.setSpacing(8)
        warning_layout.addWidget(icon_label("alert-triangle", "warning", 16))
        warning_text = QLabel("Restart SOC Copilot for this change to take effect.")
        self._warning_text = warning_text
        warning_layout.addWidget(warning_text)
        warning_layout.addStretch()
        self.restart_warning.setLayout(warning_layout)
        self.restart_warning.setVisible(False)
        collection.add(self.restart_warning)
        layout.addWidget(collection)

        # ----- System status ------------------------------------------------
        status_card = SettingsCard(
            "System status", "Read-only view of the detection engine.", "activity"
        )
        self._status_card = status_card
        status_layout = QGridLayout()
        status_layout.setHorizontalSpacing(32)
        status_layout.setVerticalSpacing(2)
        _p = _palette()
        self.logs_indicator = StatusIndicator("System Logs", "Disabled", _p.text_muted)
        self.os_indicator = StatusIndicator("Operating System", platform.system(), _p.info)
        self.perm_indicator = StatusIndicator("Permissions", "Unknown", _p.text_muted)
        self.kill_indicator = StatusIndicator("Kill Switch", "Inactive", _p.success)
        self.ingestion_indicator = StatusIndicator("Ingestion", "Not Started", _p.text_muted)
        self.integrity_indicator = StatusIndicator("Model Integrity", "Unknown", _p.text_muted)
        self.online_indicator = StatusIndicator("Online Enrichment", "Disabled", _p.success)
        self.noise_indicator = StatusIndicator("Noise Suppression", "0 suppressed", _p.info)
        self.drift_indicator = StatusIndicator("Model Drift", "Unavailable", _p.text_muted)
        for i, indicator in enumerate((
            self.ingestion_indicator, self.kill_indicator,
            self.integrity_indicator, self.online_indicator,
            self.drift_indicator, self.noise_indicator,
            self.logs_indicator, self.perm_indicator,
            self.os_indicator,
        )):
            status_layout.addWidget(indicator, i // 2, i % 2)
        status_card.add(status_layout)
        layout.addWidget(status_card)

        # ----- Providers (Milestone 8) -----------------------------------
        self.providers_card = ProvidersCard(self.bridge)
        self.providers_card.changed.connect(self._on_providers_changed)
        self._providers_group = self.providers_card
        layout.addWidget(self.providers_card)

        layout.addStretch()

        # Readable line length: cap the width of the settings column.
        column = QWidget()
        column.setLayout(layout)
        column.setMaximumWidth(1040)
        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(column)
        content_layout.addStretch()

        # Scroll the settings so their height doesn't set the window's
        # minimum height (the page stack sizes to its tallest page).
        scroll = QScrollArea()
        self._scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        self.setLayout(outer)
        self._apply_styles()
        ThemeManager.instance().theme_changed.connect(self._apply_theme)

    def _apply_styles(self):
        p = _palette()
        self.restart_warning.setStyleSheet(f"""
            QFrame#restartWarning {{
                background-color: {p.warning_bg};
                border: 1px solid {p.warning};
                border-radius: 6px;
            }}
        """)
        self._warning_text.setStyleSheet(f"color: {p.text}; font-size: 12px;")

    def _apply_theme(self):
        """Re-apply palette-derived styles and refresh indicator colours."""
        self._apply_styles()
        # Keep the appearance controls in sync (no signal re-entry)
        tm = ThemeManager.instance()
        self.theme_combo.blockSignals(True)
        self.theme_combo.setCurrentIndex(0 if tm.theme_name == "dark" else 1)
        self.theme_combo.blockSignals(False)
        self.colorblind_check.blockSignals(True)
        self.colorblind_check.setChecked(tm.colorblind)
        self.colorblind_check.blockSignals(False)
        self._refresh_status()

    def _on_theme_changed(self, index: int):
        crossfade_window(self.window())
        ThemeManager.instance().set_theme("dark" if index == 0 else "light")

    def show_section(self, name: str) -> None:
        """Scroll to the setting behind a header status chip (UX-9)."""
        target = {
            "pipeline": self._status_card,
            "ingestion": self._status_card,
            "enrichment": self._providers_group,
            "kill_switch": self.kill_indicator,
            "integrity": self.integrity_indicator,
            "providers": self._providers_group,
            "drift": self.drift_indicator,
            "notifications": self._notifications_group,
        }.get(name)
        if target is not None:
            self._scroll.ensureWidgetVisible(target, 0, 40)

    # ----- notifications (UX-8) -----------------------------------------

    def attach_notifier(self, notifier) -> None:
        """Bind the Notifications controls to MainWindow's AlertNotifier."""
        self.notifier = notifier
        notifier.preferences_changed.connect(self._sync_notification_controls)
        self._notifications_group.setEnabled(True)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.notify_tray_note.setText("System tray not available")
        self._sync_notification_controls()

    def _sync_notification_controls(self) -> None:
        n = self.notifier
        if n is None:
            return
        self.notify_enabled_check.blockSignals(True)
        self.notify_enabled_check.setChecked(not n.muted)
        self.notify_enabled_check.blockSignals(False)
        for priority, check in self.notify_priority_checks.items():
            check.blockSignals(True)
            check.setChecked(n.priority_enabled(priority))
            check.setEnabled(not n.muted)
            check.blockSignals(False)

    def _on_notify_enabled_toggled(self, enabled: bool) -> None:
        if self.notifier is not None:
            self.notifier.set_muted(not enabled)
            self._sync_notification_controls()

    def _on_notify_priority_toggled(self, priority: str, enabled: bool) -> None:
        if self.notifier is not None:
            self.notifier.set_priority_enabled(priority, enabled)

    def _on_colorblind_toggled(self, checked: bool):
        ThemeManager.instance().set_colorblind(checked)

    def _on_toggle_changed(self, new_state: bool):
        """Handle toggle state change"""
        success = self.config_manager.set_system_logs_enabled(new_state)
        if success:
            self._config_changed = True
            self.restart_warning.setVisible(True)
            self._update_logs_indicator(new_state)
            self.system_logs_toggled.emit(new_state)

    def _update_logs_indicator(self, enabled: bool):
        """Update system logs status indicator"""
        if enabled:
            self.logs_indicator.update_status("Enabled", _palette().success)
        else:
            self.logs_indicator.update_status("Disabled", _palette().text_muted)

    def _refresh_assistant_ai(self) -> None:
        """Greyed out while online enrichment (the master switch) is off."""
        enrichment = online_enrichment_enabled()
        self.assistant_ai_check.setEnabled(enrichment)
        self.assistant_ai_note.setText(
            "Off by default. Answers are labelled AI or Template."
            if enrichment else
            "Requires online enrichment (Settings → Providers). Until then "
            "the Assistant uses template answers."
        )

    def _refresh_status(self):
        """Refresh all status indicators"""
        # System Logs
        logs_enabled = self.config_manager.get_system_logs_enabled()
        self._update_logs_indicator(logs_enabled)

        # Permissions (check system log access)
        try:
            from ..ingestion.system_log_reader import SystemLogReader
            reader = SystemLogReader()
            perm_check = reader.validate_system_log_access()
            if perm_check.has_permission:
                self.perm_indicator.update_status("OK", _palette().success)
            elif perm_check.requires_elevation:
                self.perm_indicator.update_status("Elevation Required", _palette().warning)
            else:
                self.perm_indicator.update_status("Limited", _palette().warning)
        except Exception:
            self.perm_indicator.update_status("Unknown", _palette().text_muted)

        # Kill Switch (using centralized governance state for color consistency)
        if self.kill_switch.is_active():
            gov_cfg = GOVERNANCE_STATES[GovernanceState.HALTED]
            self.kill_indicator.update_status("Active", gov_cfg.color)
        else:
            gov_cfg = GOVERNANCE_STATES[GovernanceState.OK]
            self.kill_indicator.update_status("Inactive", gov_cfg.color)

        # Ingestion Status (using centralized ingestion states)
        if self.bridge:
            try:
                stats = self.bridge.get_stats()
                running = stats.get('running', False)
                shutdown = stats.get('shutdown_flag', False)
                sources = stats.get('sources_count', 0)

                ingestion_state = get_ingestion_state(running, sources, shutdown)
                ingestion_cfg = INGESTION_STATES[ingestion_state]
                self.ingestion_indicator.update_status(ingestion_cfg.label, ingestion_cfg.color)

                security = stats.get("security", {})
                integrity = security.get("model_integrity", {})
                strict = security.get("strict_model_integrity", False)
                online = security.get("online_enrichment_enabled", False)
                dedup = stats.get("deduplication", {})

                if integrity.get("is_valid") is False:
                    self.integrity_indicator.update_status("Failed", _palette().danger)
                elif strict:
                    verified = len(integrity.get("verified_files", []))
                    self.integrity_indicator.update_status(f"Strict ({verified} verified)", _palette().success)
                else:
                    self.integrity_indicator.update_status("Dev Mode", _palette().info)

                if online:
                    self.online_indicator.update_status("Enabled", _palette().warning)
                else:
                    self.online_indicator.update_status("Disabled", _palette().success)

                suppressed = dedup.get("suppressed_count", 0)
                self.noise_indicator.update_status(f"{suppressed} suppressed", _palette().info)

                self._update_drift_indicator()
            except Exception:
                self.ingestion_indicator.update_status("Unknown", _palette().text_muted)
                self.integrity_indicator.update_status("Unknown", _palette().text_muted)
                self.online_indicator.update_status("Unknown", _palette().text_muted)
                self.noise_indicator.update_status("Unknown", _palette().text_muted)
                self.drift_indicator.update_status("Unknown", _palette().text_muted)
        else:
            not_started_cfg = INGESTION_STATES["not_started"]
            self.ingestion_indicator.update_status(not_started_cfg.label, not_started_cfg.color)
            self.integrity_indicator.update_status("Unknown", _palette().text_muted)
            self.online_indicator.update_status("Disabled", _palette().success)
            self.noise_indicator.update_status("0 suppressed", _palette().info)
            self.drift_indicator.update_status("Unavailable", _palette().text_muted)

        # Provider cards (keys, tests, enrichment switch)
        self.providers_card.refresh()

    def _update_drift_indicator(self):
        """Update the model-drift indicator from the bridge."""
        try:
            status = self.bridge.get_drift_status()
        except Exception:
            status = None
        if not status or not status.get("available"):
            self.drift_indicator.update_status("Unavailable", _palette().text_muted)
            return
        level = status.get("level")
        if not level:
            self.drift_indicator.update_status("Collecting data", _palette().info)
            return
        p = _palette()
        color = {
            "NONE": p.success,
            "LOW": p.success,
            "MODERATE": p.warning,
            "HIGH": p.danger,
            "CRITICAL": p.danger,
        }.get(str(level).upper(), p.text_muted)
        self.drift_indicator.update_status(str(level).title(), color)

    def _on_providers_changed(self) -> None:
        """A key or provider setting changed: update what depends on it."""
        self._refresh_assistant_ai()
        self._refresh_status()

    def refresh(self):
        """Public method to refresh status (called by timer)"""
        self._refresh_status()
