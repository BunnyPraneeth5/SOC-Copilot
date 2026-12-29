"""False alerts on Windows events at night, and attacks missed in JSON logs.

Found by running the executable: from 22:00 to 05:00 every Windows event
raised a P2 "Suspicious" alert, while JSON logs with failed logins, floods
and a large outbound transfer raised none.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from models.text_log_classifier.text_log_classifier import (
    EVENT_TYPE_MAP,
    TextLogClassifier,
    TextLogTrainer,
)
from soc_copilot.phase4.controller.app_controller import (
    FLOOD_WINDOW_SECONDS,
    TEXT_MODEL_EVENT_TYPES,
    AppController,
)
from soc_copilot.phase4.controller.json_events import json_event_fields

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def classifier() -> TextLogClassifier:
    """The text model, trained like scripts/train_text_log_model.py does, so
    the test does not depend on the git-ignored data/models folder."""
    trainer = TextLogTrainer()
    trainer.train(*trainer.generate_training_data(n_samples=4000))
    clf = TextLogClassifier()
    clf.model, clf.scaler = trainer._model, trainer._scaler
    clf.model.n_jobs = 1
    clf.label_encoder, clf._loaded = trainer._label_encoder, True
    return clf


@pytest.fixture
def controller(classifier) -> AppController:
    c = AppController("unused")
    c._pipeline = Mock()
    c._text_log_classifier = classifier
    c._flow_feature_names = set()
    return c


def _alerts(controller, *lines):
    records = [{"raw_line": x if isinstance(x, str) else json.dumps(x)} for x in lines]
    return controller.process_batch(records).alerts


def _windows(event_id: int, hour: int, message: str) -> str:
    return (f"2026-12-29 {hour:02d}:42:43|EventID={event_id}|Level=Information|"
            f"Message={message}")


# --- fix 1: normal Windows activity ----------------------------------------

@pytest.mark.parametrize("event_id,message", [
    (5379, "Credential Manager credentials were read. Subject: Account Name: karup"),
    (4798, "A user's local group membership was enumerated. Process Name: C:\\Windows\\explorer.exe"),
    (4672, "Special privileges assigned to new logon. Account Name: SYSTEM"),
    (19, "Installation Successful: Windows successfully installed the following update"),
    (4624, "An account was successfully logged on. Account Name: SYSTEM "
           "Process Name: C:\\Windows\\System32\\services.exe Source Network Address: -"),
])
def test_normal_windows_events_raise_no_alert_at_any_hour(controller, event_id, message):
    lines = [_windows(event_id, hour, message) for hour in range(24)]
    assert _alerts(controller, *lines) == []


@pytest.mark.parametrize("hour", [3, 12, 23])
def test_normal_ssh_login_raises_no_alert(controller, hour):
    assert _alerts(controller, f"Jan 18 {hour:02d}:56:01 server sshd[1]: Accepted password "
                               "for alice from 10.0.0.5 port 51234 ssh2") == []


def test_model_event_types_match_what_it_was_trained_on():
    assert TEXT_MODEL_EVENT_TYPES == set(EVENT_TYPE_MAP)


@pytest.mark.parametrize("hour", [3, 12, 23])
def test_added_to_administrators_alerts_with_the_model_loaded(controller, hour):
    """The rules used to be skipped whenever the model was loaded."""
    alerts = _alerts(controller, _windows(
        4732, hour, "A member was added to a security-enabled local group. "
        "Member: Account Name: bob Group: Group Name: Administrators."))
    assert [(a.classification, a.priority) for a in alerts] == [
        ("PrivilegeEscalation", "P0-Critical")]


@pytest.mark.parametrize("hour", [3, 12, 23])
@pytest.mark.parametrize("line,expected", [
    ("LoginAttempt user=admin ip=45.67.89.101 success=false attempts=23", "BruteForce"),
    ("DataTransfer source=server-02 destination=185.220.101.45 size=3526MB", "Exfiltration"),
    ("FileExecution host=server-02 file=payload.exe", "Malware"),
])
def test_text_attacks_still_alert(controller, hour, line, expected):
    alerts = _alerts(controller, f"2026-01-18 {hour:02d}:56:01 {line}")
    assert [a.classification for a in alerts] == [expected]


def test_unlabelled_line_naming_a_payload_exe_still_alerts(controller):
    alerts = _alerts(controller, "2026-01-18 12:00:00 started C:\\temp\\payload.exe")
    assert [a.classification for a in alerts] == ["Malware"]


# --- fix 2: JSON logs --------------------------------------------------------

def test_sample_json_file_raises_the_attacks(controller):
    lines = (ROOT / "sample_logs.jsonl").read_text(encoding="utf-8").splitlines()
    alerts = _alerts(controller, *[x for x in lines if x.strip()])
    kinds = [a.classification for a in alerts]
    assert kinds.count("BruteForce") == 3  # one per line, 15-17 attempts each
    assert kinds.count("DDoS") == 1        # three flood lines, one target
    assert len(kinds) == 5
    transfer = next(a for a in alerts if a.classification not in ("BruteForce", "DDoS"))
    assert transfer.destination_ip == "8.8.8.8"
    assert "143MB" in transfer.reasoning


def test_flat_and_nested_json_names():
    flat = json_event_fields(json.dumps({
        "action": "login_attempt", "status": "failed", "username": "admin",
        "src_ip": "45.67.89.101", "attempt_count": "15"}))
    nested = json_event_fields(json.dumps({
        "@timestamp": "2026-01-10T10:30:00Z", "event": {"action": "UserLogin", "outcome": "failure"},
        "source": {"ip": "45.67.89.101"}, "user": {"name": "admin"}}))
    assert (flat["event_type"], flat["login_failed"], flat["login_attempts"]) == ("LoginAttempt", True, 15)
    assert (nested["event_type"], nested["login_attempts"]) == ("LoginAttempt", 1)
    for fields in (flat, nested):
        assert (fields["src_ip"], fields["user"]) == ("45.67.89.101", "admin")


def test_single_json_failures_are_counted_per_address(controller):
    event = {"action": "login", "success": False, "src_ip": "45.67.89.101", "user": "root"}
    assert _alerts(controller, *[event] * 4) == []
    alerts = _alerts(controller, event)
    assert [a.classification for a in alerts] == ["BruteForce"]
    assert alerts[0].source_ip == "45.67.89.101"


@pytest.mark.parametrize("hour", [3, 12, 23])
@pytest.mark.parametrize("event", [
    {"action": "login", "status": "success", "user": "alice", "src_ip": "10.0.0.5"},
    {"action": "web_request", "status": "success", "path": "/login", "dst_ip": "8.8.8.8", "bytes_sent": 900},
    {"action": "connection", "dst_ip": "8.8.8.8", "bytes_sent": 5_000_000},
    {"action": "backup", "dst_ip": "10.0.0.9", "bytes_sent": 900_000_000},
    {"event_type": "process_start", "file": "C:\\Windows\\notepad.exe"},
    {"action": "api_call", "payload": {"tool": "setup.exe"}},
    {"message": "hello"},
])
def test_normal_json_events_raise_no_alert(controller, hour, event):
    assert _alerts(controller, {"timestamp": f"2026-01-10T{hour:02d}:30:00Z", **event}) == []


def test_floods_give_one_alert_per_target_and_window(controller):
    clock = [1000.0]
    controller._clock = lambda: clock[0]
    lines = [{"action": "flood", "status": "blocked", "src_ip": f"203.0.113.{i}",
              "dst_ip": "10.0.0.1", "packets_per_second": 40000 + i} for i in range(1, 9)]
    alerts = _alerts(controller, *lines)
    assert [(a.classification, a.priority, a.destination_ip) for a in alerts] == [
        ("DDoS", "P2-Medium", "10.0.0.1")]
    assert "8 source(s)" in alerts[0].reasoning and "40,008" in alerts[0].reasoning
    assert _alerts(controller, *lines) == []  # same target, still quiet

    # getting through is worse than blocked and is not silenced by it
    through = _alerts(controller, {**lines[0], "status": "allowed"})
    assert [a.priority for a in through] == ["P1-High"]

    clock[0] += FLOOD_WINDOW_SECONDS + 1
    assert len(_alerts(controller, *lines)) == 1


@pytest.mark.parametrize("line", [
    "", "plain text", "{broken", "[1, 2]", '"text"', "{}", '{"a": [1, {"b": 2}]}',
    '{"timestamp": 1e400, "bytes_sent": "lots", "attempts": null}',
    '{"action": "login", "status": "failed", "attempts": NaN}',
    '{"action": ["login"], "status": {"code": 1}}',
])
def test_odd_lines_do_not_break_the_parser(controller, line):
    parsed = controller._parse_raw_log(line)
    assert parsed["raw_log"] == line


def test_epoch_timestamps():
    seconds = json_event_fields('{"time": 1767000000}')["timestamp"]
    assert seconds == json_event_fields('{"time": 1767000000000}')["timestamp"]
    assert seconds.startswith("2025-12-29")
