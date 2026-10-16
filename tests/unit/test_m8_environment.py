"""Milestone 8: startup settings order (core.environment.load_environment).

The user folder is the temp SOC_COPILOT_DATA_DIR from tests/conftest.py and
keys go to the in-memory key store, so nothing real is read or written.
"""

import os
from pathlib import Path

import pytest

from soc_copilot.core.environment import load_environment, user_env_file
from soc_copilot.core.paths import user_dir
from soc_copilot.core.provider_settings import save_setting
from soc_copilot.security.api_keys import SERVICE

NAMES = ("SHODAN_API_KEY", "VIRUSTOTAL_API_KEY", "NVIDIA_API_KEY", "NVIDIA_NIM_MODEL",
         "ABUSEIPDB_API_KEY")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    yield
    for name in NAMES:  # load_dotenv writes os.environ directly
        os.environ.pop(name, None)


def _write(path: Path, **values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")


def test_user_env_file_is_in_the_user_folder():
    assert user_env_file() == user_dir() / ".env"


def test_user_folder_env_is_used_without_a_project_env(tmp_path):
    # The executable: no .env next to the program
    _write(user_env_file(), SHODAN_API_KEY="from-user-folder")
    load_environment(tmp_path / "missing" / ".env")
    assert os.environ["SHODAN_API_KEY"] == "from-user-folder"


def test_project_env_wins_and_user_env_fills_gaps(tmp_path):
    project = tmp_path / "project" / ".env"
    _write(project, SHODAN_API_KEY="from-project")
    _write(user_env_file(), SHODAN_API_KEY="from-user-folder", VIRUSTOTAL_API_KEY="vt-user")
    load_environment(project)
    assert os.environ["SHODAN_API_KEY"] == "from-project"
    assert os.environ["VIRUSTOTAL_API_KEY"] == "vt-user"


def test_real_environment_beats_both_files(tmp_path, monkeypatch):
    monkeypatch.setenv("SHODAN_API_KEY", "from-real-env")
    project = tmp_path / ".env"
    _write(project, SHODAN_API_KEY="from-project")
    _write(user_env_file(), SHODAN_API_KEY="from-user-folder")
    load_environment(project)
    assert os.environ["SHODAN_API_KEY"] == "from-real-env"


def test_saved_keys_and_settings_override_every_env_file(tmp_path, memory_keyring):
    project = tmp_path / ".env"
    _write(project, NVIDIA_API_KEY="dotenv-key", NVIDIA_NIM_MODEL="dotenv/model")
    memory_keyring.store[(SERVICE, "NVIDIA_API_KEY")] = "saved-in-app-key"
    save_setting("NVIDIA_NIM_MODEL", "saved/model", {})
    load_environment(project)
    assert os.environ["NVIDIA_API_KEY"] == "saved-in-app-key"
    assert os.environ["NVIDIA_NIM_MODEL"] == "saved/model"


def test_broken_env_file_does_not_stop_startup(tmp_path):
    bad = tmp_path / ".env"
    bad.write_bytes(b"\xff\xfe\x00 not text")
    _write(user_env_file(), ABUSEIPDB_API_KEY="still-loaded")
    load_environment(bad)
    assert os.environ["ABUSEIPDB_API_KEY"] == "still-loaded"


def test_all_entry_points_use_it():
    root = Path(__file__).resolve().parents[2]
    for rel in ("launch_ui.py", "src/soc_copilot/main.py", "src/soc_copilot/cli.py"):
        source = (root / rel).read_text(encoding="utf-8")
        assert "load_environment(" in source, rel
        assert "load_dotenv(" not in source, rel
