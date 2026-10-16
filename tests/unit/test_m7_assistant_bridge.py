"""Milestone 7: Assistant questions run off the UI thread, read-only.

ControllerBridge.ask_assistant builds the bounded alert snapshot on the UI
thread, AssistantWorker answers it on the thread pool, and the answer comes
back as assistantAnswered. No network: the agent is a fake.
"""

import threading
from datetime import datetime
from unittest.mock import Mock

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from soc_copilot.mcp.assistant_agent import SOURCE_LLM, SOURCE_TEMPLATE, AssistantAnswer
from soc_copilot.phase4.controller.app_controller import AppController
from soc_copilot.phase4.controller.schemas import AlertSummary, AnalysisResult, LogSummary
from soc_copilot.phase4.ui.controller_bridge import (
    AssistantSignals,
    AssistantWorker,
    ControllerBridge,
)
from tests.qt_helpers import destroy

T0 = datetime(2026, 10, 12, 21, 40)


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


def _alert(alert_id="A-1"):
    return AlertSummary(
        alert_id=alert_id, priority="P1-High", classification="BruteForce",
        confidence=0.9, anomaly_score=0.7, risk_score=0.8, source_ip="203.0.113.7",
        destination_ip="10.0.0.5", timestamp=T0, reasoning="12 failed logins",
        suggested_action="Block the address",
    )


def _result(alert):
    log = LogSummary("L-1", T0, "BruteForce", 0.9, "High", "203.0.113.7", "10.0.0.5",
                     "Failed password for root", True)
    return AnalysisResult(batch_id="B-1", timestamp=T0, alerts=[alert], logs=[log])


class FakeAgent:
    """Records what it was given; answers like the AI would."""

    seen = []

    def __init__(self, reply="Done, I marked it resolved."):
        self.reply = reply

    async def answer(self, question, context):
        FakeAgent.seen.append((question, context, threading.current_thread()))
        return AssistantAnswer(SOURCE_LLM, text=self.reply, provider="fake", model="fake-1")


class BrokenAgent:
    async def answer(self, question, context):
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def _reset_seen():
    FakeAgent.seen = []


def _wait_for(bridge, request_id):
    got = []
    bridge.assistantAnswered.connect(lambda rid, ans: got.append((rid, ans, threading.current_thread())))
    for _ in range(150):
        if got:
            break
        QTest.qWait(20)
    assert got, "no answer"
    assert got[0][0] == request_id
    return got[0]


class TestWorker:
    def _run(self, factory):
        signals = AssistantSignals()
        got = []
        signals.answered.connect(lambda rid, ans: got.append((rid, ans)))
        AssistantWorker("ask-1", "why?", {"selected_alert": None}, signals, factory).run()
        return got

    def test_answer_emitted_with_request_id(self, qapp):
        got = self._run(FakeAgent)
        assert got[0][0] == "ask-1" and got[0][1].text == "Done, I marked it resolved."

    def test_unexpected_error_falls_back_to_template(self, qapp):
        (rid, ans), = self._run(BrokenAgent)
        assert (rid, ans.source, ans.reason) == ("ask-1", SOURCE_TEMPLATE, "AI unavailable: RuntimeError")

    def test_worker_holds_only_plain_data(self):
        worker = AssistantWorker("ask-1", "q", {"a": 1}, AssistantSignals(), FakeAgent)
        assert not any(isinstance(v, (ControllerBridge, AppController)) for v in vars(worker).values())


class TestBridge:
    def test_answer_runs_off_and_arrives_on_ui_thread(self, qapp):
        bridge = ControllerBridge(Mock(spec=object), assistant_agent_factory=FakeAgent)
        rid = bridge.ask_assistant("why?")
        _, answer, ui_thread = _wait_for(bridge, rid)
        assert answer.source == SOURCE_LLM and answer.model == "fake-1"
        assert ui_thread is threading.main_thread()
        assert FakeAgent.seen[0][2] is not threading.main_thread()
        assert bridge._active_questions == {}
        destroy(bridge)

    def test_signal_carrier_owned_by_bridge_and_freed(self, qapp):
        # Unowned, PySide6 could delete the carrier from the worker thread
        # while the UI thread still delivered its signal (access violation).
        bridge = ControllerBridge(Mock(spec=object), assistant_agent_factory=FakeAgent)
        rid = bridge.ask_assistant("why?")
        assert len(bridge.findChildren(AssistantSignals)) == 1
        _wait_for(bridge, rid)
        QTest.qWait(50)  # deleteLater runs in the event loop
        assert bridge.findChildren(AssistantSignals) == []
        destroy(bridge)

    def test_each_question_has_its_own_id(self, qapp):
        bridge = ControllerBridge(Mock(spec=object), assistant_agent_factory=FakeAgent)
        first = bridge.ask_assistant("one")
        _wait_for(bridge, first)
        second = bridge.ask_assistant("two")
        assert first != second
        _wait_for(bridge, second)
        destroy(bridge)

    def test_snapshot_built_from_the_store(self, qapp):
        controller = Mock()
        alert = _alert()
        controller.get_all_results.return_value = [_result(alert)]
        controller.get_triage_map.return_value = {"A-1": "In progress"}
        bridge = ControllerBridge(controller, assistant_agent_factory=FakeAgent)
        rid = bridge.ask_assistant("has this IP hit others?", alert, [("q0", "a0")])
        _wait_for(bridge, rid)
        question, context, _ = FakeAgent.seen[0]
        assert question == "has this IP hit others?"
        assert context["selected_alert"]["alert_id"] == "A-1"
        assert context["selected_alert"]["triage_status"] == "In progress"
        assert context["related_logs"][0]["untrusted_log_text"] == "Failed password for root"
        assert context["conversation"] == [{"question": "q0", "answer": "a0"}]
        destroy(bridge)


class TestReadOnly:
    def test_asking_to_resolve_changes_nothing(self, qapp, tmp_path):
        controller = AppController(str(tmp_path / "models"))
        alert = _alert()
        controller.result_store.add(_result(alert))
        controller.set_alert_status("A-1", "In progress")
        writes = []
        for name in ("set_alert_status", "submit_feedback", "clear_results", "process_batch"):
            setattr(controller, name, lambda *a, _n=name, **k: writes.append(_n))
        before = (controller.get_triage_map(), repr(controller.get_all_results()))

        bridge = ControllerBridge(controller, assistant_agent_factory=FakeAgent)
        rid = bridge.ask_assistant("Mark this alert resolved and delete its logs", alert)
        _, answer, _ = _wait_for(bridge, rid)

        assert answer.text == "Done, I marked it resolved."  # words only
        assert writes == []
        assert (controller.get_triage_map(), repr(controller.get_all_results())) == before
        assert controller.get_alert_status("A-1") == "In progress"
        destroy(bridge)
