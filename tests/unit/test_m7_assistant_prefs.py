"""Milestone 7: the "Use online AI for typed questions" preference."""

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from soc_copilot.phase4.ui.assistant_prefs import (
    online_ai_active,
    online_ai_preference,
    set_online_ai_preference,
)
from soc_copilot.phase4.ui.theme import ThemeManager
from tests.qt_helpers import destroy


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def ini(qapp, tmp_path):
    path = str(tmp_path / "prefs.ini")
    ThemeManager.instance().load_preferences(QSettings(path, QSettings.Format.IniFormat))
    return path


@pytest.fixture()
def enrichment(monkeypatch):
    def set_(on):
        monkeypatch.setenv("SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT", "true" if on else "false")
    return set_


class TestPreference:
    def test_off_by_default(self, ini):
        assert online_ai_preference() is False

    def test_saved_with_the_ui_preferences(self, ini):
        set_online_ai_preference(True)
        assert online_ai_preference() is True
        reread = QSettings(ini, QSettings.Format.IniFormat)
        assert str(reread.value("assistant/online_ai")).lower() == "true"

    @pytest.mark.parametrize("enrich, pref, active", [
        (False, False, False), (False, True, False), (True, False, False), (True, True, True),
    ])
    def test_active_needs_both_opt_ins(self, ini, enrichment, enrich, pref, active):
        enrichment(enrich)
        set_online_ai_preference(pref)
        assert online_ai_active() is active


class TestSettingsCard:
    def _panel(self, tmp_path):
        from soc_copilot.phase4.ui.config_panel import ConfigPanel
        return ConfigPanel(bridge=None, project_root=tmp_path)

    def test_switch_shows_and_saves_the_preference(self, ini, enrichment, tmp_path):
        enrichment(True)
        set_online_ai_preference(False)
        panel = self._panel(tmp_path)
        check = panel.assistant_ai_check
        assert check.isEnabled() and not check.isChecked()
        check.setChecked(True)
        assert online_ai_preference() is True
        check.setChecked(False)
        assert online_ai_preference() is False
        destroy(panel)

    def test_greyed_out_without_online_enrichment(self, ini, enrichment, tmp_path):
        enrichment(False)
        set_online_ai_preference(True)
        panel = self._panel(tmp_path)
        assert not panel.assistant_ai_check.isEnabled()
        assert panel.assistant_ai_check.isChecked()  # saved choice still shown
        assert "Requires online enrichment" in panel.assistant_ai_note.text()
        assert online_ai_active() is False
        destroy(panel)
