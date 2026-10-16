"""Milestone 8: Settings → Providers (cards, key dialog, enrichment switch).

Keys go to the in-memory key store from tests/conftest.py and settings to a
temp user folder; the bridge is a fake, so no test makes a network call.
"""

import os

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication, QLineEdit

from soc_copilot.core.provider_settings import AI_PROVIDER, ENRICHMENT, load_settings
from soc_copilot.mcp.key_check import REJECTED, WORKS, KeyTestResult
from soc_copilot.phase4.ui.providers_panel import KeyDialog, ProvidersCard, ProviderInfo
from soc_copilot.phase4.ui.theme import ThemeManager
from soc_copilot.security.api_keys import SERVICE
from tests.qt_helpers import destroy

PROVIDER_ENV = ("ABUSEIPDB_API_KEY", "VIRUSTOTAL_API_KEY", "SHODAN_API_KEY", "NVIDIA_API_KEY",
                "OPENROUTER_API_KEY", AI_PROVIDER, "NVIDIA_NIM_MODEL", "NVIDIA_NIM_FALLBACK_MODEL",
                "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODEL")
NV_KEY = "nvapi-typed-secret-9876"


@pytest.fixture()
def qapp(tmp_path):
    app = QApplication.instance() or QApplication([])
    ThemeManager.instance().load_preferences(
        QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat))
    return app


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)


class FakeBridge(QObject):
    keyTestFinished = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.calls = []

    def check_provider_key(self, provider, key, model=None):
        self.calls.append((provider, key, model))
        return f"key-{len(self.calls)}"

    def finish(self, result, request_id=None):
        self.keyTestFinished.emit(request_id or f"key-{len(self.calls)}", result)


def _card_panel(bridge=None):
    return ProvidersCard(bridge)


def _info(panel, key):
    return panel.cards[key].info


class TestCards:
    def test_states(self, qapp, monkeypatch, memory_keyring):
        monkeypatch.setenv("SHODAN_API_KEY", "shodan-from-dotenv-1111")
        memory_keyring.store[(SERVICE, "ABUSEIPDB_API_KEY")] = "abuse-saved-2222"
        monkeypatch.setenv("ABUSEIPDB_API_KEY", "abuse-saved-2222")
        panel = _card_panel()
        cards = panel.cards
        assert cards["whois_geoip"].status_text == "No key needed"
        assert cards["whois_geoip"].button is None
        assert cards["virustotal"].status_text == "No key"
        assert cards["virustotal"].button.text().strip() == "Add key"
        assert cards["shodan"].status_text == "From .env · not tested · ••••1111"
        assert cards["abuseipdb"].status_text == "Saved · not tested · ••••2222"
        assert cards["abuseipdb"].button.text().strip() == "Edit"
        destroy(panel)

    def test_ai_card_shows_model_and_in_use(self, qapp):
        panel = _card_panel()
        nvidia, openrouter = panel.cards["nvidia_nim"], panel.cards["openrouter"]
        assert nvidia.in_use and not openrouter.in_use
        assert "nvidia/nemotron-3-super-120b-a12b" in nvidia.purpose_label.text()
        destroy(panel)

    def test_cards_never_show_a_full_key(self, qapp, monkeypatch):
        monkeypatch.setenv("NVIDIA_API_KEY", NV_KEY)
        panel = _card_panel()
        assert NV_KEY not in panel.cards["nvidia_nim"].status_text
        destroy(panel)

    def test_no_credential_store_note(self, qapp, monkeypatch):
        import keyring

        class NoStore:
            priority = 0

        monkeypatch.setattr(keyring, "get_keyring", lambda: NoStore())
        panel = _card_panel()
        assert "No secure credential store" in panel.store_note.text()
        destroy(panel)


class TestEnrichmentSwitch:
    def test_reflects_and_saves(self, qapp, monkeypatch):
        monkeypatch.setenv(ENRICHMENT, "false")
        panel = _card_panel()
        changed = []
        panel.changed.connect(lambda: changed.append(1))
        assert not panel.enrichment_switch.isChecked()
        panel.enrichment_switch.setChecked(True)
        assert os.environ[ENRICHMENT] == "true"
        assert load_settings()[ENRICHMENT] is True
        assert changed == [1]
        destroy(panel)


class TestKeyDialog:
    def _dialog(self, panel, key, bridge):
        return KeyDialog(_info(panel, key), bridge)

    def test_save_typed_key(self, qapp, memory_keyring):
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "shodan", bridge)
        dialog.key_edit.setText("  shodan-new-key-4444 ")
        dialog._on_save()
        assert dialog.saved
        assert memory_keyring.store[(SERVICE, "SHODAN_API_KEY")] == "shodan-new-key-4444"
        assert os.environ["SHODAN_API_KEY"] == "shodan-new-key-4444"
        assert dialog.key_edit.text() == ""  # cleared on close
        panel._after_dialog(dialog)
        assert panel.cards["shodan"].status_text == "Saved · not tested · ••••4444"
        destroy(dialog, panel)

    def test_test_key_then_save_shows_key_works(self, qapp):
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "nvidia_nim", bridge)
        dialog.key_edit.setText(NV_KEY)
        dialog._on_test()
        assert bridge.calls == [("nvidia_nim", NV_KEY, "nvidia/nemotron-3-super-120b-a12b")]
        assert not dialog.test_button.isEnabled() and dialog.result_text == "Testing…"
        bridge.finish(KeyTestResult("nvidia_nim", WORKS, "Key works · 2 models available.",
                                    ("a/model", "nvidia/nemotron-3-super-120b-a12b")))
        assert dialog.result_tone == "success" and dialog.test_button.isEnabled()
        assert dialog.main_combo.count() == 2
        assert dialog.main_combo.currentText() == "nvidia/nemotron-3-super-120b-a12b"
        dialog._on_save()
        panel._after_dialog(dialog)
        card = panel.cards["nvidia_nim"]
        assert card.status_text == "Key works · 2 models available. ••••9876"
        assert card.status_tone == "success"
        destroy(dialog, panel)

    def test_test_without_typing_uses_the_current_key(self, qapp, monkeypatch):
        monkeypatch.setenv("VIRUSTOTAL_API_KEY", "vt-from-dotenv-5555")
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "virustotal", bridge)
        dialog._on_test()
        assert bridge.calls == [("virustotal", "vt-from-dotenv-5555", None)]
        bridge.finish(KeyTestResult("virustotal", REJECTED, "Key rejected (HTTP 401)."))
        dialog.reject()
        panel._after_dialog(dialog)  # the test was for the key in use
        card = panel.cards["virustotal"]
        assert card.status_tone == "danger" and "Key rejected" in card.status_text
        destroy(dialog, panel)

    def test_result_for_an_unsaved_key_is_not_shown_on_the_card(self, qapp, monkeypatch):
        monkeypatch.setenv("SHODAN_API_KEY", "shodan-env-7777")
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "shodan", bridge)
        dialog.key_edit.setText("some-other-key-0000")
        dialog._on_test()
        bridge.finish(KeyTestResult("shodan", WORKS, "Key works (plan: dev)."))
        dialog.reject()  # not saved: the card keeps describing the .env key
        panel._after_dialog(dialog)
        assert panel.cards["shodan"].status_text == "From .env · not tested · ••••7777"
        destroy(dialog, panel)

    def test_other_requests_are_ignored(self, qapp):
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "shodan", bridge)
        dialog.key_edit.setText("k-1234567890")
        dialog._on_test()
        bridge.finish(KeyTestResult("shodan", WORKS, "stray"), "key-99")
        assert dialog.result_text == "Testing…" and dialog.tested is None
        destroy(dialog, panel)

    def test_empty_key_is_not_tested(self, qapp):
        bridge = FakeBridge()
        panel = _card_panel(bridge)
        dialog = self._dialog(panel, "abuseipdb", bridge)
        dialog._on_test()
        assert bridge.calls == [] and dialog.result_text == "Enter a key first."
        destroy(dialog, panel)

    def test_no_bridge_no_testing(self, qapp):
        panel = _card_panel()
        dialog = self._dialog(panel, "abuseipdb", None)
        assert not dialog.test_button.isEnabled()
        destroy(dialog, panel)

    def test_eye_shows_and_hides_the_key(self, qapp):
        panel = _card_panel()
        dialog = self._dialog(panel, "abuseipdb", None)
        assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
        dialog._toggle_visible()
        assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Normal
        dialog._toggle_visible()
        assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
        destroy(dialog, panel)

    def test_remove_needs_a_second_click(self, qapp, monkeypatch, memory_keyring):
        memory_keyring.store[(SERVICE, "SHODAN_API_KEY")] = "shodan-saved-3333"
        monkeypatch.setenv("SHODAN_API_KEY", "shodan-saved-3333")
        panel = _card_panel()
        dialog = self._dialog(panel, "shodan", None)
        assert dialog.remove_button.isVisibleTo(dialog)
        dialog._on_remove()
        assert (SERVICE, "SHODAN_API_KEY") in memory_keyring.store  # not yet
        assert "Click again" in dialog.remove_button.text()
        dialog._on_remove()
        assert (SERVICE, "SHODAN_API_KEY") not in memory_keyring.store
        assert dialog.saved
        panel._after_dialog(dialog)
        assert panel.cards["shodan"].status_text == "No key"
        destroy(dialog, panel)

    def test_remove_hidden_without_a_saved_key(self, qapp):
        panel = _card_panel()
        dialog = self._dialog(panel, "shodan", None)
        assert not dialog.remove_button.isVisibleTo(dialog)
        destroy(dialog, panel)


class TestAiSettings:
    def test_models_and_provider_choice_are_saved(self, qapp):
        panel = _card_panel()
        dialog = KeyDialog(_info(panel, "openrouter"), None)
        dialog.main_combo.setCurrentText("vendor/main-model")
        dialog.backup_combo.setCurrentText("")
        dialog.use_switch.setChecked(True)
        dialog._on_save()
        assert dialog.saved
        assert load_settings() == {"OPENROUTER_MODEL": "vendor/main-model", AI_PROVIDER: "openrouter"}
        assert os.environ[AI_PROVIDER] == "openrouter"
        panel._after_dialog(dialog)
        assert panel.cards["openrouter"].in_use and not panel.cards["nvidia_nim"].in_use
        destroy(dialog, panel)

    def test_unchanged_models_are_not_written(self, qapp):
        panel = _card_panel()
        dialog = KeyDialog(_info(panel, "nvidia_nim"), None)
        dialog._on_save()
        assert load_settings() == {}
        destroy(dialog, panel)

    def test_main_model_is_required(self, qapp):
        panel = _card_panel()
        dialog = KeyDialog(_info(panel, "nvidia_nim"), None)
        dialog.main_combo.setCurrentText("  ")
        dialog._on_save()
        assert not dialog.saved and dialog.result_text == "Choose a main model."
        destroy(dialog, panel)

    def test_threat_intel_dialog_has_no_model_settings(self, qapp):
        panel = _card_panel()
        dialog = KeyDialog(_info(panel, "virustotal"), None)
        assert dialog.main_combo is None and dialog.use_switch is None
        destroy(dialog, panel)


def test_settings_page_reacts_to_the_enrichment_switch(qapp, tmp_path, monkeypatch):
    from unittest.mock import Mock
    from soc_copilot.phase4.ui.config_panel import ConfigPanel
    monkeypatch.setenv(ENRICHMENT, "false")
    bridge = Mock()
    bridge.get_stats.return_value = {}
    panel = ConfigPanel(bridge=bridge, project_root=tmp_path)
    assert not panel.assistant_ai_check.isEnabled()
    panel.providers_card.enrichment_switch.setChecked(True)
    assert panel.assistant_ai_check.isEnabled()  # the Assistant switch follows
    assert "Settings → Providers" not in panel.assistant_ai_note.text()
    panel.providers_card.enrichment_switch.setChecked(False)
    assert "Requires online enrichment (Settings → Providers)" in panel.assistant_ai_note.text()
    destroy(panel)
