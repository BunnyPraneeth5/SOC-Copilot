"""All Logs agrees with Alerts, system logs are opt-in, and the banner's
"Run as Admin" button restarts the app."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from soc_copilot.phase4.controller.app_controller import (  # noqa: E402
    BRUTE_FORCE_WINDOW_SECONDS,
    AppController,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def controller(tmp_path) -> AppController:
    c = AppController(str(tmp_path / "models"))
    c._pipeline = Mock()
    c._text_log_classifier = None  # rules
    c._flow_feature_names = set()
    return c


def _run(controller, *lines):
    return controller.process_batch(
        [{"raw_line": x if isinstance(x, str) else json.dumps(x)} for x in lines])


def _flags(result):
    return [(log.is_alert, log.classification) for log in result.logs]


FAILED = {"action": "login", "status": "failed", "src_ip": "45.67.89.101", "user": "root"}
OK = {"action": "login", "status": "success", "src_ip": "10.0.0.5", "user": "alice"}


# --- fix 3: All Logs ---------------------------------------------------------

def test_line_behind_an_alert_is_flagged(controller):
    result = _run(
        controller, OK,
        "2026-01-18 02:49:12 FileExecution host=server-02 file=payload.exe",
        "2026-01-18 02:58:11 DataTransfer source=server-02 destination=185.220.101.45 size=3526MB",
    )
    assert _flags(result) == [(False, "Benign"), (True, "Malware"), (True, "Exfiltration")]
    log = result.logs[2]
    assert (log.destination_ip, log.risk_level) == ("185.220.101.45", "Critical")
    assert log.confidence == result.alerts[1].confidence


def test_repeated_failed_logins_are_flagged_together(controller):
    clock = [1000.0]
    controller._clock = lambda: clock[0]
    result = _run(controller, OK, *[FAILED] * 5, {**FAILED, "src_ip": "10.0.0.9"})
    assert len(result.alerts) == 1
    assert _flags(result) == [(False, "Benign")] + [(True, "BruteForce")] * 5 + [(False, "Benign")]

    # same attack going on: no second alert, but not "Benign" either
    later = _run(controller, FAILED)
    assert later.alerts == [] and _flags(later) == [(True, "BruteForce")]

    clock[0] += BRUTE_FORCE_WINDOW_SECONDS + 1
    assert _flags(_run(controller, FAILED)) == [(False, "Benign")]


def test_flood_lines_are_flagged_with_their_own_source(controller):
    lines = [{"action": "flood", "src_ip": f"203.0.113.{i}", "dst_ip": "10.0.0.1"} for i in (1, 2)]
    result = _run(controller, *lines, OK)
    assert len(result.alerts) == 1
    assert _flags(result) == [(True, "DDoS"), (True, "DDoS"), (False, "Benign")]
    assert [log.source_ip for log in result.logs[:2]] == ["203.0.113.1", "203.0.113.2"]


def test_flags_survive_storage(controller, tmp_path):
    from soc_copilot.phase4.controller.result_store import ResultStore
    controller.result_store = ResultStore(db_path=tmp_path / "r.db")
    _run(controller, OK, *[FAILED] * 5)
    stored = ResultStore(db_path=tmp_path / "r.db").get_latest(1)[0]
    assert [log.is_alert for log in stored.logs] == [False] + [True] * 5


# --- fix 4: opt-in -----------------------------------------------------------

def test_system_logs_are_off_in_the_shipped_config():
    text = (ROOT / "config/ingestion/system_logs.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(text)["enabled"] is False


# --- fix 5: Run as Admin -----------------------------------------------------

@pytest.fixture
def make_window(qapp, controller, monkeypatch):
    from soc_copilot.phase4.config import ConfigManager
    from soc_copilot.phase4.ui.controller_bridge import ControllerBridge
    from soc_copilot.phase4.ui.main_window import MainWindow
    windows = []

    def make(system_logs, admin=False):
        monkeypatch.setattr(ConfigManager, "get_system_logs_enabled", lambda self: system_logs)
        monkeypatch.setattr(ConfigManager, "set_system_logs_enabled", lambda self, on: True)
        monkeypatch.setattr(
            ControllerBridge, "get_permission_status", lambda self: {"has_permission": admin})
        windows.append(MainWindow(controller))
        return windows[-1]

    yield make
    for w in windows:
        w.status_timer.stop()
        w.close()
        w.deleteLater()
    QApplication.processEvents()


@pytest.mark.parametrize("system_logs,admin,shown", [
    (False, False, False), (True, False, True), (True, True, False)])
def test_banner_only_when_rights_are_needed(make_window, system_logs, admin, shown):
    assert make_window(system_logs, admin).permission_banner.isHidden() is not shown


def test_switching_system_logs_on_shows_the_banner(make_window):
    w = make_window(system_logs=False)
    w.config_panel._on_toggle_changed(True)
    assert not w.permission_banner.isHidden()
    w.config_panel._on_toggle_changed(False)
    assert w.permission_banner.isHidden()


@pytest.mark.parametrize("accepted", [True, False])
def test_run_as_admin_button(make_window, monkeypatch, accepted):
    from soc_copilot.phase4.ui import main_window
    w = make_window(system_logs=True)
    button = w.permission_banner._action_btn
    seen = []

    def fake_start():
        seen.append(button.isEnabled())  # no second prompt while it is open
        return accepted

    quits = []
    monkeypatch.setattr(main_window, "start_elevated_copy", fake_start)
    monkeypatch.setattr(main_window.QApplication, "quit", lambda *a: quits.append(1))
    button.click()
    assert seen == [False] and button.isEnabled()
    assert len(quits) == (1 if accepted else 0)
    assert ("not restarted" in w.permission_banner._msg_label.text()) is not accepted
