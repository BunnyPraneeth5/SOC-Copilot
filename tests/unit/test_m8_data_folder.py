"""Milestone 8 part D: everything the app writes goes to data_root().

tests/conftest.py points SOC_COPILOT_DATA_DIR at a temp folder for every
test, so nothing here writes into the project or the real user folder.
"""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from soc_copilot.core import paths
from soc_copilot.core.paths import data_root, is_frozen, user_dir

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import launch_ui  # noqa: E402


class TestDataRoot:
    def test_override_wins(self, tmp_path):
        assert data_root() == tmp_path / "soc-copilot-user"

    def test_source_checkout_keeps_the_project_folder(self, monkeypatch):
        monkeypatch.delenv(paths.DATA_DIR_ENV)
        assert not is_frozen()
        assert data_root(create=False) == ROOT

    def test_executable_uses_the_user_folder(self, monkeypatch, tmp_path):
        monkeypatch.delenv(paths.DATA_DIR_ENV)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(paths.sys, "platform", "win32")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
        assert is_frozen()
        assert data_root(create=False) == tmp_path / "Local" / "SOC Copilot"
        assert data_root(create=False) == user_dir(create=False)


def test_kill_switch_default_is_in_the_data_folder():
    from soc_copilot.phase4.kill_switch import KillSwitch
    ks = KillSwitch()
    assert ks.kill_file == data_root() / ".kill"
    ks.activate()
    assert ks.is_active() and (data_root() / ".kill").exists()
    ks.deactivate()


def test_investigation_cache_is_in_the_data_folder():
    from soc_copilot.mcp.orchestrator import MCPOrchestrator
    orchestrator = MCPOrchestrator()
    assert Path(orchestrator._cache_dir) == data_root() / ".cache" / "mcp"


class TestSystemLogSetting:
    def _program(self, tmp_path, enabled):
        program = tmp_path / "program"
        cfg = program / "config" / "ingestion"
        cfg.mkdir(parents=True)
        (cfg / "system_logs.yaml").write_text(
            yaml.safe_dump({"enabled": enabled}), encoding="utf-8")
        return program

    def test_saving_writes_to_the_data_folder_not_the_program(self, tmp_path):
        from soc_copilot.phase4.config import ConfigManager
        program, data = self._program(tmp_path, False), tmp_path / "data"
        manager = ConfigManager(program, data)
        assert manager.get_system_logs_enabled() is False  # bundled default
        assert manager.effective_config_path == program / "config/ingestion/system_logs.yaml"
        assert manager.set_system_logs_enabled(True)
        saved = data / "config" / "ingestion" / "system_logs.yaml"
        assert manager.effective_config_path == saved
        assert manager.get_system_logs_enabled() is True
        default = yaml.safe_load((program / "config/ingestion/system_logs.yaml").read_text())
        assert default == {"enabled": False}  # program folder untouched

    def test_launcher_reads_the_saved_choice(self, tmp_path):
        from soc_copilot.phase4.config import ConfigManager
        program, data = self._program(tmp_path, True), tmp_path / "data"
        assert launch_ui.system_log_ingestion_enabled(program, data) is True
        ConfigManager(program, data).set_system_logs_enabled(False)
        assert launch_ui.system_log_ingestion_enabled(program, data) is False

    def test_switching_on_in_the_executable_keeps_the_log_files(self, tmp_path, monkeypatch):
        """The bundle has no src folder, so Settings looked for the default
        one folder too high and saved only "enabled: true": live analysis
        then started with no log files to read."""
        from soc_copilot.phase4.config import ConfigManager
        from soc_copilot.phase4.ingestion.system_logs import SystemLogConfig
        bundle = tmp_path / "app" / "_internal"
        cfg = bundle / "config" / "ingestion"
        cfg.mkdir(parents=True)
        shipped = (ROOT / "config/ingestion/system_logs.yaml").read_text(encoding="utf-8")
        (cfg / "system_logs.yaml").write_text(shipped, encoding="utf-8")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)

        manager = ConfigManager(data_dir=tmp_path / "data")
        assert manager.project_root == bundle
        assert manager.set_system_logs_enabled(True)
        saved = yaml.safe_load(manager.ingestion_config_path.read_text(encoding="utf-8"))
        assert saved == {**yaml.safe_load(shipped), "enabled": True}
        assert set(SystemLogConfig(str(manager.effective_config_path)).file_paths) == {
            "windows_security", "windows_system"}

    def test_incomplete_saved_file_gets_the_defaults(self, tmp_path):
        """Such a file may already be on a user's disk."""
        from soc_copilot.phase4.ingestion.system_logs import SystemLogConfig
        path = tmp_path / "system_logs.yaml"
        path.write_text("enabled: true\n", encoding="utf-8")
        config = SystemLogConfig(str(path))
        assert config.enabled is True
        assert set(config.file_paths) == {"windows_security", "windows_system"}

    def test_without_data_dir_it_is_one_file(self, tmp_path):
        from soc_copilot.phase4.config import ConfigManager
        program = self._program(tmp_path, False)
        manager = ConfigManager(program)
        manager.set_system_logs_enabled(True)
        assert manager.effective_config_path == program / "config/ingestion/system_logs.yaml"


def test_system_log_files_resolve_against_the_data_folder(tmp_path, monkeypatch):
    from soc_copilot.phase4.ingestion.system_logs import SystemLogIntegration
    data = tmp_path / "data"
    (data / "logs" / "system").mkdir(parents=True)
    for name in ("windows_security.log", "windows_system.log"):
        (data / "logs" / "system" / name).write_text("", encoding="utf-8")
    config = tmp_path / "system_logs.yaml"
    config.write_text(yaml.safe_dump({
        "enabled": True,
        "file_paths": {"windows_security": "logs/system/windows_security.log",
                       "windows_system": "logs/system/windows_system.log"},
    }), encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # relative paths would miss from here
    integration = SystemLogIntegration(str(config), base_dir=data)
    integration.initialize(lambda records: None)
    assert len(integration._controller._sources) == 2


def test_exporters_write_into_the_data_folder(tmp_path, monkeypatch):
    program, data = tmp_path / "program", tmp_path / "data"
    scripts = program / "scripts" / "exporters"
    scripts.mkdir(parents=True)
    for name in ("export_windows_security.ps1", "export_windows_system.ps1"):
        (scripts / name).write_text("# test", encoding="utf-8")
    launched = []

    class FakePopen:
        pid = 1

        def __init__(self, args, **kwargs):
            launched.append(args)

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    procs = launch_ui.start_system_log_exporters(program, data)
    assert len(procs) == 2
    outputs = [Path(args[args.index("-OutputFile") + 1]) for args in launched]
    assert outputs == [data / "logs/system/windows_security.log",
                       data / "logs/system/windows_system.log"]
    assert all(p.exists() for p in outputs)
    assert not (program / "logs").exists()


def test_launcher_writes_nothing_next_to_the_program():
    source = (ROOT / "launch_ui.py").read_text(encoding="utf-8")
    # Only the bundled, read-only models are read from the program folder
    assert source.count('project_root / "data"') == 1
    assert 'project_root / "data" / "models"' in source
    assert 'project_root / "logs"' not in source
    for name in ("results.db", "drift.db", "feedback.db", '"governance"'):
        line = next(l for l in source.splitlines() if name in l)
        assert "data_dir" in line, line


def test_executable_skips_the_source_folder_check():
    source = (ROOT / "launch_ui.py").read_text(encoding="utf-8")
    assert 'if not is_frozen() and not (project_root / "src" / "soc_copilot").exists():' in source
