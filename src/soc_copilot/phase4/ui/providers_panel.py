"""Settings → Providers (Milestone 8): API keys, Test key, AI provider.

One card per provider with its state; Edit / Add key opens ``KeyDialog``.
Keys go to Windows Credential Manager (``security.api_keys``); the online
enrichment switch, AI provider and models go to the user's
``provider_settings.json`` (``core.provider_settings``). Both apply at once,
no restart. "Test key" runs through ``ControllerBridge.check_provider_key``
off the UI thread.

Keys are never shown in full: cards and the dialog use ``mask()``; a typed
key lives only in the dialog's password field and is cleared on close.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QVBoxLayout, QWidget,
)

from soc_copilot.core.provider_settings import AI_PROVIDER, ENRICHMENT, save_setting
from soc_copilot.mcp.key_check import (
    NO_ANSWER, OPENROUTER_DEFAULT_MODEL, RATE_LIMITED, REJECTED, WORKS, KeyTestResult,
)
from soc_copilot.mcp.report_agent import DEFAULT_NVIDIA_FALLBACK_MODEL, DEFAULT_NVIDIA_MODEL
from soc_copilot.security.api_keys import (
    SOURCE_ENV, SOURCE_SAVED, SecretStoreError, key_source, mask, remove_key, save_key,
    store_available,
)
from soc_copilot.security.network import online_enrichment_enabled

from .components import SettingsCard, Switch, icon_button, setting_row, text_button
from .icons import icon_label, set_icon
from .theme import ThemeManager, set_role


def _palette():
    return ThemeManager.instance().palette


@dataclass(frozen=True)
class ProviderInfo:
    key: str                     # mcp.key_check provider id
    name: str
    purpose: str
    icon: str
    env: str | None = None       # API key variable (None: no key needed)
    signup: str = ""
    model_env: str | None = None
    backup_env: str | None = None
    default_model: str = ""
    default_backup: str = ""

    @property
    def ai(self) -> bool:
        return self.model_env is not None


THREAT_INTEL = (
    ProviderInfo("abuseipdb", "AbuseIPDB", "IP abuse reports", "shield",
                 "ABUSEIPDB_API_KEY", "abuseipdb.com/account/api"),
    ProviderInfo("virustotal", "VirusTotal", "Malware verdicts for addresses", "alert-octagon",
                 "VIRUSTOTAL_API_KEY", "virustotal.com/gui/my-apikey"),
    ProviderInfo("shodan", "Shodan", "Open ports and services", "search",
                 "SHODAN_API_KEY", "account.shodan.io"),
    ProviderInfo("whois_geoip", "WHOIS and GeoIP", "Owner and location of an address", "map-pin"),
)
AI_PROVIDERS = (
    ProviderInfo("nvidia_nim", "NVIDIA NIM", "AI reports and Assistant answers", "cpu",
                 "NVIDIA_API_KEY", "build.nvidia.com", "NVIDIA_NIM_MODEL",
                 "NVIDIA_NIM_FALLBACK_MODEL", DEFAULT_NVIDIA_MODEL, DEFAULT_NVIDIA_FALLBACK_MODEL),
    ProviderInfo("openrouter", "OpenRouter", "Alternative AI provider", "globe",
                 "OPENROUTER_API_KEY", "openrouter.ai/keys", "OPENROUTER_MODEL",
                 "OPENROUTER_FALLBACK_MODEL", OPENROUTER_DEFAULT_MODEL, ""),
)

_TONES = {WORKS: "success", REJECTED: "danger", RATE_LIMITED: "warning", NO_ANSWER: "warning"}


def current_ai_provider() -> str:
    return (os.environ.get(AI_PROVIDER) or "nvidia_nim").strip().lower()


def current_model(info: ProviderInfo, backup: bool = False) -> str:
    env = info.backup_env if backup else info.model_env
    default = info.default_backup if backup else info.default_model
    value = os.environ.get(env)
    return default if value is None else value


def _style_frame(frame: QFrame, name: str, accent: bool = False) -> None:
    p = _palette()
    border = p.accent if accent else p.border
    frame.setStyleSheet(f"""
        QFrame#{name} {{
            background-color: {p.bg};
            border: 1px solid {border};
            border-radius: 8px;
        }}
    """)


class ProviderCard(QFrame):
    """One provider: name, purpose, state and the Edit / Add key button."""

    edit_requested = Signal(str)  # provider key

    def __init__(self, info: ProviderInfo, parent=None):
        super().__init__(parent)
        self.info = info
        self.setObjectName("providerCard")
        self.status_text = ""
        self.status_tone = "text_muted"
        self.in_use = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(icon_label(info.icon, "text_muted", 16))
        self.name_label = QLabel(info.name)
        set_role(self.name_label, "body")
        head.addWidget(self.name_label)
        self.badge = QLabel("In use")
        self.badge.setVisible(False)
        head.addWidget(self.badge)
        head.addStretch()
        layout.addLayout(head)

        self.purpose_label = QLabel(info.purpose)
        set_role(self.purpose_label, "pageSubtitle")
        self.purpose_label.setWordWrap(True)
        layout.addWidget(self.purpose_label)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.button = None
        if info.env:
            self.button = text_button("Edit", "key", "secondary")
            self.button.clicked.connect(lambda: self.edit_requested.emit(self.info.key))
            row = QHBoxLayout()
            row.addWidget(self.button)
            row.addStretch()
            layout.addLayout(row)
        self._apply_theme()
        ThemeManager.instance().theme_changed.connect(self._apply_theme)

    def set_status(self, text: str, tone: str, button_text: str = "Edit",
                   in_use: bool = False, detail: str = "") -> None:
        self.status_text, self.status_tone, self.in_use = text, tone, in_use
        self.status_label.setText(text)
        self.badge.setVisible(in_use)
        if detail:
            self.purpose_label.setText(f"{self.info.purpose} · {detail}")
        if self.button is not None:
            self.button.setText(f" {button_text}")
        self._apply_theme()

    def _apply_theme(self, *_):
        p = _palette()
        _style_frame(self, "providerCard", accent=self.in_use)
        self.status_label.setStyleSheet(
            f"color: {getattr(p, self.status_tone, p.text_muted)}; font-size: 12px; "
            "background: transparent; border: none;")
        self.badge.setStyleSheet(
            f"color: {p.accent}; font-size: 11px; font-weight: 600; "
            "background: transparent; border: none;")


class ProvidersCard(SettingsCard):
    """Settings card: online enrichment switch + provider cards."""

    changed = Signal()  # a key or provider setting was saved

    def __init__(self, bridge=None):
        super().__init__(
            "Providers",
            "Online lookups and AI. Keys are saved in Windows Credential Manager, "
            "encrypted for your Windows account, and never leave this machine "
            "except to their own provider.",
            "globe",
        )
        self.bridge = bridge
        # provider -> (masked key the result is for, KeyTestResult)
        self._last_tests: dict[str, tuple[str, KeyTestResult]] = {}

        self.enrichment_switch = Switch()
        self.enrichment_switch.setAccessibleName("Online enrichment")
        self.enrichment_switch.setChecked(online_enrichment_enabled())
        self.enrichment_switch.toggled.connect(self._on_enrichment_toggled)
        self.add(setting_row(
            "Online enrichment",
            "Lets investigations look up addresses and ask the AI. Off: everything "
            "stays on this machine.",
            self.enrichment_switch,
        ))

        self.cards: dict[str, ProviderCard] = {}
        for title, group in (("Threat intelligence", THREAT_INTEL),
                             ("AI (reports and Assistant)", AI_PROVIDERS)):
            caption = QLabel(title)
            set_role(caption, "pageSubtitle")
            self.add(caption)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(10)
            for i, info in enumerate(group):
                card = ProviderCard(info)
                card.edit_requested.connect(self.open_editor)
                grid.addWidget(card, i // 2, i % 2)
                self.cards[info.key] = card
            self.add(grid)

        self.store_note = QLabel("")
        set_role(self.store_note, "pageSubtitle")
        self.store_note.setWordWrap(True)
        self.add(self.store_note)
        self.refresh()

    # ----- state -----------------------------------------------------------

    def refresh(self) -> None:
        """Re-read keys and settings and update every card."""
        enrichment = online_enrichment_enabled()
        self.enrichment_switch.blockSignals(True)
        self.enrichment_switch.setChecked(enrichment)
        self.enrichment_switch.blockSignals(False)
        ai = current_ai_provider()
        for key, card in self.cards.items():
            info = card.info
            if not info.env:
                card.set_status("No key needed", "success")
                continue
            source = key_source(info.env)
            masked = mask(os.environ.get(info.env))
            detail = current_model(info) if info.ai else ""
            in_use = info.ai and info.key == ai
            if source is None:
                card.set_status("No key", "warning", "Add key", in_use, detail)
                continue
            tested = self._last_tests.get(key)
            if tested and tested[0] == masked:
                result = tested[1]
                card.set_status(f"{result.message} {masked}", _TONES.get(result.state, "danger"),
                                in_use=in_use, detail=detail)
            elif source == SOURCE_SAVED:
                card.set_status(f"Saved · not tested · {masked}", "text_muted",
                                in_use=in_use, detail=detail)
            else:
                card.set_status(f"From .env · not tested · {masked}", "text_muted",
                                in_use=in_use, detail=detail)
        self.store_note.setText(
            "" if store_available() else
            "No secure credential store was found, so keys cannot be saved here; "
            "use the .env file instead.")

    def _on_enrichment_toggled(self, on: bool) -> None:
        save_setting(ENRICHMENT, bool(on))
        self.refresh()
        self.changed.emit()

    # ----- editing -----------------------------------------------------------

    def open_editor(self, provider: str) -> None:
        card = self.cards[provider]
        dialog = KeyDialog(card.info, self.bridge, self)
        self._dialog = dialog  # tests reach it while it is open
        dialog.exec()
        self._after_dialog(dialog)
        dialog.deleteLater()
        self._dialog = None

    def _after_dialog(self, dialog: "KeyDialog") -> None:
        info = dialog.info
        if dialog.tested is not None:
            tested_mask, result = dialog.tested
            if tested_mask == mask(os.environ.get(info.env)):
                self._last_tests[info.key] = (tested_mask, result)
        if dialog.saved:
            self.changed.emit()
        self.refresh()


class KeyDialog(QDialog):
    """Add, test, save or remove one provider's key (and its AI models)."""

    def __init__(self, info: ProviderInfo, bridge=None, parent=None):
        super().__init__(parent)
        self.info = info
        self.bridge = bridge
        self.saved = False
        self.tested: tuple[str, KeyTestResult] | None = None  # (masked key, result)
        self._pending_id: str | None = None
        self._pending_mask = ""
        self._confirm_remove = False
        self.setWindowTitle(f"{info.name} key")
        self.setModal(True)
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel(info.name)
        set_role(title, "sectionTitle")
        layout.addWidget(title)
        hint = QLabel(f"{info.purpose}. Get a free key at {info.signup}.")
        set_role(hint, "pageSubtitle")
        hint.setWordWrap(True)
        hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(hint)

        caption = QLabel("API key")
        set_role(caption, "pageSubtitle")
        layout.addWidget(caption)
        key_row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setAccessibleName(f"{info.name} API key")
        source = key_source(info.env)
        current = mask(os.environ.get(info.env))
        if source == SOURCE_SAVED:
            self.key_edit.setPlaceholderText(f"Saved key {current}. Type a new key to replace it")
        elif source == SOURCE_ENV:
            self.key_edit.setPlaceholderText(f"Using the key from .env {current}. Type a key to save one here")
        else:
            self.key_edit.setPlaceholderText("Paste your key")
        key_row.addWidget(self.key_edit, 1)
        self.eye_button = icon_button("eye", "Show key")
        self.eye_button.clicked.connect(self._toggle_visible)
        key_row.addWidget(self.eye_button)
        layout.addLayout(key_row)

        self.main_combo = self.backup_combo = self.use_switch = None
        if info.ai:
            models = QGridLayout()
            models.setHorizontalSpacing(10)
            for col, (label, backup) in enumerate((("Main model", False), ("Backup model", True))):
                cap = QLabel(label)
                set_role(cap, "pageSubtitle")
                combo = QComboBox()
                combo.setEditable(True)
                combo.setMinimumWidth(200)
                combo.setCurrentText(current_model(info, backup))
                combo.setAccessibleName(label)
                models.addWidget(cap, 0, col)
                models.addWidget(combo, 1, col)
                if backup:
                    combo.setToolTip("Tried when the main model fails or is slow; leave empty for none")
                    self.backup_combo = combo
                else:
                    self.main_combo = combo
            layout.addLayout(models)
            self.use_switch = Switch("Use for AI reports and the Assistant")
            self.use_switch.setChecked(current_ai_provider() == info.key)
            layout.addWidget(self.use_switch)

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)

        buttons = QHBoxLayout()
        self.remove_button = text_button("Remove key", "trash", "dangerOutline", "danger")
        self.remove_button.setVisible(source == SOURCE_SAVED)
        self.remove_button.clicked.connect(self._on_remove)
        buttons.addWidget(self.remove_button)
        buttons.addStretch()
        self.test_button = text_button("Test key", "zap", "secondary")
        self.test_button.clicked.connect(self._on_test)
        if bridge is None or not hasattr(bridge, "check_provider_key"):
            self.test_button.setEnabled(False)
            self.test_button.setToolTip("Testing is not available here")
        buttons.addWidget(self.test_button)
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.save_button = text_button("Save", "check", "primary", "text_inverse")
        self.save_button.clicked.connect(self._on_save)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

        if bridge is not None and hasattr(bridge, "keyTestFinished"):
            bridge.keyTestFinished.connect(self._on_test_finished)

    # ----- helpers -------------------------------------------------------------

    def _show(self, text: str, tone: str) -> None:
        p = _palette()
        self.result_label.setText(text)
        self.result_label.setStyleSheet(f"color: {getattr(p, tone, p.text_muted)};")
        self.result_text, self.result_tone = text, tone

    def _key_to_use(self) -> str:
        """The typed key, else the key currently in use."""
        return self.key_edit.text().strip() or os.environ.get(self.info.env, "")

    def _toggle_visible(self) -> None:
        hidden = self.key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
        set_icon(self.eye_button, "eye-off" if hidden else "eye")
        self.eye_button.setToolTip("Hide key" if hidden else "Show key")

    # ----- test --------------------------------------------------------------

    def _on_test(self) -> None:
        key = self._key_to_use()
        if not key:
            self._show("Enter a key first.", "warning")
            return
        model = self.main_combo.currentText().strip() if self.main_combo else None
        self._pending_mask = mask(key)
        self._pending_id = self.bridge.check_provider_key(self.info.key, key, model)
        self.test_button.setEnabled(False)
        self._show("Testing…", "text_muted")

    def _on_test_finished(self, request_id: str, result: KeyTestResult) -> None:
        if request_id != self._pending_id:
            return
        self._pending_id = None
        self.test_button.setEnabled(True)
        self.tested = (self._pending_mask, result)
        self._show(result.message, _TONES.get(result.state, "danger"))
        if result.models and self.main_combo is not None:
            for combo in (self.main_combo, self.backup_combo):
                text = combo.currentText()
                combo.clear()
                combo.addItems(result.models)
                combo.setCurrentText(text)

    # ----- save / remove -----------------------------------------------------

    def _on_save(self) -> None:
        typed = self.key_edit.text().strip()
        try:
            if typed:
                save_key(self.info.env, typed)
            if self.info.ai:
                for combo, env, backup in ((self.main_combo, self.info.model_env, False),
                                           (self.backup_combo, self.info.backup_env, True)):
                    value = combo.currentText().strip()
                    if not backup and not value:
                        self._show("Choose a main model.", "warning")
                        return
                    if value != current_model(self.info, backup):
                        save_setting(env, value)
                if self.use_switch.isChecked() and current_ai_provider() != self.info.key:
                    save_setting(AI_PROVIDER, self.info.key)
        except (SecretStoreError, ValueError) as exc:
            self._show(str(exc), "danger")
            return
        self.saved = True
        self.accept()

    def _on_remove(self) -> None:
        if not self._confirm_remove:
            self._confirm_remove = True
            self.remove_button.setText(" Click again to remove")
            return
        try:
            remove_key(self.info.env)
        except SecretStoreError as exc:
            self._show(str(exc), "danger")
            return
        self.saved = True
        self.accept()

    def done(self, result: int) -> None:
        self.key_edit.clear()  # do not keep a typed key around
        if self.bridge is not None and hasattr(self.bridge, "keyTestFinished"):
            try:
                self.bridge.keyTestFinished.disconnect(self._on_test_finished)
            except (RuntimeError, TypeError):
                pass
        super().done(result)
