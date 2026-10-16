"""Provider API keys in the credential store (Milestone 8, part A).

The autouse ``memory_keyring`` fixture (tests/conftest.py) replaces Windows
Credential Manager with an in-memory store for every test.
"""

import ast
from pathlib import Path

import pytest

from soc_copilot.security import api_keys
from soc_copilot.security.api_keys import (
    PROVIDER_KEYS,
    SERVICE,
    SOURCE_ENV,
    SOURCE_SAVED,
    SecretStoreError,
    apply_saved_keys,
    get_saved_key,
    key_source,
    load_saved_keys,
    mask,
    remove_key,
    save_key,
    store_available,
)

KEY = "nvapi-abcdefghijklmnop1234"


def test_saving_stores_in_the_credential_store_and_applies_now(memory_keyring):
    env = {}
    save_key("NVIDIA_API_KEY", f"  {KEY}  ", env)
    assert memory_keyring.store[(SERVICE, "NVIDIA_API_KEY")] == KEY  # trimmed
    assert env["NVIDIA_API_KEY"] == KEY  # used immediately, no restart
    assert get_saved_key("NVIDIA_API_KEY") == KEY
    assert key_source("NVIDIA_API_KEY", env) == SOURCE_SAVED


def test_saved_key_overrides_dotenv_and_removal_restores_it():
    env = {"SHODAN_API_KEY": "from-dotenv"}
    save_key("SHODAN_API_KEY", "saved-in-app-9999", env)
    assert env["SHODAN_API_KEY"] == "saved-in-app-9999"
    assert remove_key("SHODAN_API_KEY", env) is True
    assert env["SHODAN_API_KEY"] == "from-dotenv"
    assert key_source("SHODAN_API_KEY", env) == SOURCE_ENV


def test_removal_without_dotenv_value_clears_the_variable():
    env = {}
    save_key("VIRUSTOTAL_API_KEY", "vt-key-12345678", env)
    remove_key("VIRUSTOTAL_API_KEY", env)
    assert "VIRUSTOTAL_API_KEY" not in env
    assert key_source("VIRUSTOTAL_API_KEY", env) is None


def test_removed_key_is_never_left_in_use(memory_keyring):
    # Saved key in the environment without a recorded .env value
    memory_keyring.store[(SERVICE, "SHODAN_API_KEY")] = "saved-1234"
    env = {"SHODAN_API_KEY": "saved-1234"}
    assert remove_key("SHODAN_API_KEY", env) is True
    assert "SHODAN_API_KEY" not in env


def test_removing_an_unsaved_key_changes_nothing():
    env = {"ABUSEIPDB_API_KEY": "from-dotenv"}
    assert remove_key("ABUSEIPDB_API_KEY", env) is False
    assert env == {"ABUSEIPDB_API_KEY": "from-dotenv"}


def test_startup_applies_saved_keys_over_dotenv(memory_keyring):
    memory_keyring.store[(SERVICE, "NVIDIA_API_KEY")] = KEY
    memory_keyring.store[(SERVICE, "SHODAN_API_KEY")] = "shodan-saved-1"
    env = {"NVIDIA_API_KEY": "old-dotenv-key", "ABUSEIPDB_API_KEY": "abuse-dotenv"}
    assert apply_saved_keys(env) == ["SHODAN_API_KEY", "NVIDIA_API_KEY"]
    assert env == {"NVIDIA_API_KEY": KEY, "SHODAN_API_KEY": "shodan-saved-1",
                   "ABUSEIPDB_API_KEY": "abuse-dotenv"}
    remove_key("NVIDIA_API_KEY", env)
    assert env["NVIDIA_API_KEY"] == "old-dotenv-key"


def test_only_known_provider_keys():
    with pytest.raises(ValueError):
        save_key("PATH", "x", {})
    with pytest.raises(ValueError):
        get_saved_key("SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT")
    assert set(PROVIDER_KEYS) == {"ABUSEIPDB_API_KEY", "VIRUSTOTAL_API_KEY", "SHODAN_API_KEY",
                                  "NVIDIA_API_KEY", "OPENROUTER_API_KEY"}


def test_empty_key_is_refused():
    with pytest.raises(ValueError):
        save_key("NVIDIA_API_KEY", "   ", {})


class _NoStore:
    priority = 0


def test_no_credential_store(monkeypatch):
    import keyring
    monkeypatch.setattr(keyring, "get_keyring", lambda: _NoStore())
    assert store_available() is False
    assert get_saved_key("NVIDIA_API_KEY") is None
    with pytest.raises(SecretStoreError):
        save_key("NVIDIA_API_KEY", KEY, {})


def test_store_errors_never_show_the_key(monkeypatch):
    import keyring
    from keyring.errors import PasswordSetError

    def broken(service, name, value):
        raise PasswordSetError(f"failed for {value}")

    monkeypatch.setattr(keyring, "set_password", broken)
    with pytest.raises(SecretStoreError) as info:
        save_key("NVIDIA_API_KEY", KEY, {})
    assert KEY not in str(info.value) and info.value.__cause__ is None


def test_startup_never_fails(monkeypatch):
    def boom():
        raise RuntimeError("credential store broken")

    monkeypatch.setattr(api_keys, "apply_saved_keys", boom)
    assert load_saved_keys() == []


def test_mask_shows_only_the_last_four():
    assert mask(KEY) == "••••1234"
    assert mask("short") == "••••"
    assert mask("") == "" and mask(None) == ""


def test_entry_points_load_saved_keys_after_dotenv():
    root = Path(__file__).resolve().parents[2]
    for rel in ("launch_ui.py", "src/soc_copilot/main.py", "src/soc_copilot/cli.py"):
        source = (root / rel).read_text(encoding="utf-8")
        dotenv = source.index("load_dotenv(")
        assert source.index("load_saved_keys()", dotenv) > dotenv, rel


def test_module_never_logs_or_imports_qt():
    tree = ast.parse(Path(api_keys.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(n.startswith(("PySide6", "structlog", "logging")) for n in names)
