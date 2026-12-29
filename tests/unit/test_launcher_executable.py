"""Executable build (Milestone 9): launcher behaviour when frozen, the
bundled exporter scripts, the self-test and the build's model check."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import launch_ui  # noqa: E402
from soc_copilot.core import elevation  # noqa: E402
from soc_copilot.security import model_integrity  # noqa: E402

# --- elevation -------------------------------------------------------------


def test_elevation_command_from_source_passes_the_script():
    program, params = elevation.elevation_command(["launch_ui.py", "--flag", "a b"], frozen=False)
    assert program == sys.executable
    assert params == subprocess.list2cmdline([os.path.abspath("launch_ui.py"), "--flag", "a b"])


def test_elevation_command_frozen_passes_only_arguments():
    program, params = elevation.elevation_command(
        [r"C:\Apps\SOC Copilot\SOC Copilot.exe", "--flag"], frozen=True
    )
    assert program == sys.executable
    assert params == "--flag"


def test_elevation_command_frozen_without_arguments_is_empty():
    assert elevation.elevation_command(["SOC Copilot.exe"], frozen=True)[1] == ""


def _system_logs(tmp_path, enabled):
    cfg = tmp_path / "config" / "ingestion"
    cfg.mkdir(parents=True)
    (cfg / "system_logs.yaml").write_text(f"enabled: {str(enabled).lower()}\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "enabled,admin,platform,expected",
    [
        (True, False, "win32", True),
        (False, False, "win32", False),  # system logs off: no UAC prompt
        (True, True, "win32", False),  # already elevated
        (True, False, "linux", False),
    ],
)
def test_should_request_elevation(tmp_path, monkeypatch, enabled, admin, platform, expected):
    project = _system_logs(tmp_path, enabled)
    monkeypatch.setattr(launch_ui, "is_admin", lambda: admin)
    monkeypatch.setattr(launch_ui.sys, "platform", platform)
    assert launch_ui.should_request_elevation(project, project) is expected


class _Shell32:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def ShellExecuteW(self, *args):
        self.calls.append(args)
        return self.result


def _fake_windll(monkeypatch, result):
    shell = _Shell32(result)
    fake_ctypes = type("C", (), {"windll": type("W", (), {"shell32": shell})()})()
    monkeypatch.setattr(elevation, "ctypes", fake_ctypes)
    monkeypatch.setattr(elevation.sys, "platform", "win32")
    return shell


def test_declined_elevation_keeps_running(monkeypatch):
    shell = _fake_windll(monkeypatch, 5)  # SE_ERR_ACCESSDENIED: user said No
    assert launch_ui.request_admin_elevation() is False
    assert shell.calls and shell.calls[0][1] == "runas"


def test_accepted_elevation_exits_this_process(monkeypatch):
    _fake_windll(monkeypatch, 42)
    with pytest.raises(SystemExit) as exc:
        launch_ui.request_admin_elevation()
    assert exc.value.code == 0


# --- output of the windowed exe -------------------------------------------


def test_windowed_output_goes_to_launcher_log(tmp_path, monkeypatch):
    import structlog

    saved = structlog.get_config()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    log_path = launch_ui.redirect_output_when_windowed(tmp_path)
    try:
        print("hello from the launcher")
        sys.stdout.flush()
    finally:
        stream = sys.stdout
        monkeypatch.undo()
        structlog.configure(**saved)
        stream.close()
    assert log_path == tmp_path / "logs" / "launcher.log"
    assert "hello from the launcher" in log_path.read_text(encoding="utf-8")


def test_console_output_is_left_alone(tmp_path):
    assert launch_ui.redirect_output_when_windowed(tmp_path) is None
    assert not (tmp_path / "logs").exists()


# --- bundled files ----------------------------------------------------------


def test_exporter_scripts_exist_in_the_repo():
    for _, path in launch_ui.EXPORTER_SCRIPTS:
        assert (ROOT / path).is_file(), path


def test_spec_bundles_every_exporter_script_where_the_launcher_looks():
    spec = (ROOT / "soc_copilot.spec").read_text(encoding="utf-8")
    for _, path in launch_ui.EXPORTER_SCRIPTS:
        assert path.name in spec
        assert f"'{path.parent.as_posix()}'" in spec


def test_spec_includes_the_credential_manager_backend():
    spec = (ROOT / "soc_copilot.spec").read_text(encoding="utf-8")
    assert "'keyring.backends.Windows'" in spec


# --- model manifest ----------------------------------------------------------


def test_generated_manifest_includes_the_anomaly_calibration(tmp_path):
    for name in model_integrity.REQUIRED_MODEL_FILES + ["anomaly_calibration.json"]:
        (tmp_path / name).write_text(name, encoding="utf-8")
    assert "anomaly_calibration.json" in model_integrity.generate_manifest(tmp_path)


def _load_build_script():
    spec = importlib.util.spec_from_file_location("build_exe", ROOT / "scripts" / "build_exe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _models(tmp_path):
    models = tmp_path / "data" / "models"
    models.mkdir(parents=True)
    for name in model_integrity.REQUIRED_MODEL_FILES:
        (models / name).write_text(name, encoding="utf-8")
    model_integrity.save_manifest(models)
    return models


def test_build_accepts_models_matching_the_manifest(tmp_path):
    _models(tmp_path)
    assert _load_build_script().verify_model_hashes(tmp_path) is True


def test_build_refuses_a_changed_model_and_keeps_the_manifest(tmp_path):
    models = _models(tmp_path)
    manifest = (models / "model_hashes.json").read_text(encoding="utf-8")
    (models / "label_map.json").write_text("tampered", encoding="utf-8")
    assert _load_build_script().verify_model_hashes(tmp_path) is False
    assert (models / "model_hashes.json").read_text(encoding="utf-8") == manifest


# --- self-test ----------------------------------------------------------------


def test_self_test_reports_missing_bundle_files(tmp_path):
    report = tmp_path / "report.json"
    assert launch_ui.run_self_test(tmp_path, report) == 1
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["ok"] is False
    checks = result["checks"]
    assert checks["paths"]["ok"] is True
    assert checks["exporter_scripts"]["ok"] is False
    assert checks["models"]["ok"] is False
    assert checks["main_window"]["ok"] is False


def test_structlog_follows_the_redirected_output(tmp_path, monkeypatch):
    """structlog saved sys.stdout (None in the exe) at import; its loggers
    crashed loading the models until the launcher re-pointed it."""
    import structlog

    saved = structlog.get_config()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    log_path = launch_ui.redirect_output_when_windowed(None, tmp_path / "selftest.log")
    try:
        structlog.get_logger("test").info("frozen_log_line", value=1)
        sys.stdout.flush()
    finally:
        stream = sys.stdout
        monkeypatch.undo()
        structlog.configure(**saved)
        stream.close()
    assert "frozen_log_line" in log_path.read_text(encoding="utf-8")
