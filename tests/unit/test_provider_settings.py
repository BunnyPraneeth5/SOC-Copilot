"""Provider settings saved in the app (Milestone 8, part A).

tests/conftest.py points SOC_COPILOT_DATA_DIR at an empty temp folder for
every test, so the developer's real settings file is never read or written.
"""

import json
import os
from pathlib import Path

import pytest

from soc_copilot.core import paths
from soc_copilot.core.provider_settings import (
    AI_PROVIDER,
    ENRICHMENT,
    SETTINGS_FILE,
    apply_settings,
    load_saved_settings,
    load_settings,
    save_setting,
    settings_path,
)
from soc_copilot.mcp.report_agent import report_llm_chain_models
from soc_copilot.security.network import online_enrichment_enabled


class TestPaths:
    def test_override_for_tests_and_portable_setups(self, tmp_path):
        assert paths.user_dir() == tmp_path / "soc-copilot-user"
        assert paths.user_dir().is_dir()

    def test_windows_default_is_local_appdata(self, monkeypatch, tmp_path):
        monkeypatch.delenv(paths.DATA_DIR_ENV)
        monkeypatch.setattr(paths.sys, "platform", "win32")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
        assert paths.user_dir(create=False) == tmp_path / "Local" / "SOC Copilot"

    def test_settings_file_lives_in_the_user_folder(self):
        assert settings_path() == paths.user_dir() / SETTINGS_FILE


class TestSaveAndApply:
    def test_saved_setting_applies_now_and_persists(self):
        env = {}
        save_setting(ENRICHMENT, True, env)
        save_setting(AI_PROVIDER, " OpenRouter ", env)
        save_setting("OPENROUTER_MODEL", "vendor/model-x", env)
        assert env == {ENRICHMENT: "true", AI_PROVIDER: "openrouter",
                       "OPENROUTER_MODEL": "vendor/model-x"}
        assert json.loads(settings_path().read_text(encoding="utf-8")) == {
            ENRICHMENT: True, AI_PROVIDER: "openrouter", "OPENROUTER_MODEL": "vendor/model-x"}

    def test_saved_settings_override_dotenv_at_startup(self):
        save_setting(ENRICHMENT, False, {})
        save_setting("NVIDIA_NIM_MODEL", "nvidia/new-model", {})
        env = {ENRICHMENT: "true", "NVIDIA_NIM_MODEL": "old/model", "SHODAN_API_KEY": "k"}
        assert sorted(apply_settings(env)) == sorted([ENRICHMENT, "NVIDIA_NIM_MODEL"])
        assert env == {ENRICHMENT: "false", "NVIDIA_NIM_MODEL": "nvidia/new-model",
                       "SHODAN_API_KEY": "k"}

    def test_removing_a_setting_restores_the_dotenv_value(self):
        env = {AI_PROVIDER: "nvidia_nim"}
        save_setting(AI_PROVIDER, "openrouter", env)
        save_setting(AI_PROVIDER, None, env)
        assert env == {AI_PROVIDER: "nvidia_nim"}
        assert AI_PROVIDER not in load_settings()

    def test_removing_without_dotenv_value_clears_it(self):
        env = {}
        save_setting(ENRICHMENT, True, env)
        save_setting(ENRICHMENT, None, env)
        assert env == {}

    def test_empty_fallback_model_disables_the_fallback(self, monkeypatch):
        monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
        for var in (AI_PROVIDER, "NVIDIA_NIM_MODEL", "REPORT_LLM_FALLBACK_PROVIDER"):
            monkeypatch.delenv(var, raising=False)
        save_setting("NVIDIA_NIM_FALLBACK_MODEL", "")
        try:
            assert len(report_llm_chain_models()) == 1  # primary only
        finally:
            save_setting("NVIDIA_NIM_FALLBACK_MODEL", None)

    def test_enrichment_switch_reaches_the_gate(self, monkeypatch):
        save_setting(ENRICHMENT, True)
        try:
            assert online_enrichment_enabled() is True
            save_setting(ENRICHMENT, False)
            assert online_enrichment_enabled() is False
        finally:
            save_setting(ENRICHMENT, None)
        assert ENRICHMENT not in os.environ


class TestValidation:
    @pytest.mark.parametrize("name, value", [
        (ENRICHMENT, "yes"),           # must be a real on/off
        (AI_PROVIDER, "anthropic"),    # unsupported provider
        ("NVIDIA_NIM_MODEL", "a\nb"),  # single line only
        ("NVIDIA_API_KEY", "x"),       # keys belong in the credential store
        ("PATH", "x"),
    ])
    def test_invalid_values_and_names_are_refused(self, name, value):
        with pytest.raises(ValueError):
            save_setting(name, value, {})
        assert not settings_path().exists()

    def test_damaged_file_is_treated_as_empty(self):
        settings_path().write_text("{not json", encoding="utf-8")
        assert load_settings() == {} and apply_settings({}) == []

    def test_unknown_or_invalid_entries_are_ignored(self):
        settings_path().write_text(json.dumps({
            ENRICHMENT: True, AI_PROVIDER: "nope", "NVIDIA_API_KEY": "leaked?", "X": 1,
        }), encoding="utf-8")
        assert load_settings() == {ENRICHMENT: True}

    def test_saving_keeps_other_settings_and_writes_atomically(self):
        save_setting(ENRICHMENT, True, {})
        save_setting("OPENROUTER_MODEL", "m", {})
        assert set(load_settings()) == {ENRICHMENT, "OPENROUTER_MODEL"}
        assert not any(p.suffix == ".tmp" for p in settings_path().parent.iterdir())


def test_startup_never_fails(monkeypatch):
    from soc_copilot.core import provider_settings

    def boom():
        raise RuntimeError("disk full")

    monkeypatch.setattr(provider_settings, "apply_settings", boom)
    assert load_saved_settings() == []


def test_entry_points_load_settings_after_keys():
    root = Path(__file__).resolve().parents[2]
    for rel in ("launch_ui.py", "src/soc_copilot/main.py", "src/soc_copilot/cli.py"):
        source = (root / rel).read_text(encoding="utf-8")
        keys = source.index("load_saved_keys()")
        assert source.index("load_saved_settings()", keys) > keys, rel
