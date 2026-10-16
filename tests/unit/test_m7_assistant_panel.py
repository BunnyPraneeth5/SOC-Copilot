"""Milestone 7: the Assistant panel asks the AI, labels every answer.

The bridge is a fake (no thread pool, no network): it records questions
and the tests deliver answers through its assistantAnswered signal.
"""

from datetime import datetime

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication

from soc_copilot.mcp.assistant_agent import (
    REASON_ENRICHMENT_OFF,
    REASON_TIMEOUT,
    SOURCE_LLM,
    SOURCE_OFF_TOPIC,
    SOURCE_TEMPLATE,
    AssistantAnswer,
)
from soc_copilot.phase4.controller.schemas import AlertSummary
from soc_copilot.phase4.ui import assistant_panel as ap
from soc_copilot.phase4.ui.assistant_panel import AssistantPanel
from soc_copilot.phase4.ui.assistant_prefs import set_online_ai_preference
from soc_copilot.phase4.ui.theme import ThemeManager
from tests.qt_helpers import destroy

MODEL = "nvidia/nemotron-3-super-120b-a12b"


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def prefs(qapp, tmp_path, monkeypatch):
    ThemeManager.instance().load_preferences(
        QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat))
    for var in ("REPORT_LLM_PROVIDER", "NVIDIA_NIM_MODEL", "NVIDIA_NIM_FALLBACK_MODEL"):
        monkeypatch.delenv(var, raising=False)

    def set_(enrichment, preference):
        monkeypatch.setenv("SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT", "true" if enrichment else "false")
        set_online_ai_preference(preference)
    return set_


class FakeBridge(QObject):
    """Only what the panel may use: ask_assistant + assistantAnswered."""

    assistantAnswered = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.asked = []

    def ask_assistant(self, question, alert=None, history=()):
        self.asked.append((question, alert, list(history)))
        return f"ask-{len(self.asked)}"

    def answer(self, answer, request_id=None):
        self.assistantAnswered.emit(request_id or f"ask-{len(self.asked)}", answer)


def _alert(alert_id="A-1"):
    return AlertSummary(
        alert_id=alert_id, priority="P1-High", classification="BruteForce",
        confidence=0.9, anomaly_score=0.7, risk_score=0.8, source_ip="203.0.113.7",
        destination_ip="10.0.0.5", timestamp=datetime(2026, 10, 12, 21, 40),
        reasoning="12 failed logins", suggested_action="Block the address",
    )


def _type(panel, text):
    panel.input_field.setText(text)
    panel._handle_user_input()


def _chat(panel):
    return panel.chat_display.toPlainText()


@pytest.fixture()
def ai_panel(prefs):
    prefs(True, True)
    bridge = FakeBridge()
    panel = AssistantPanel(bridge)
    panel.explain_alert(_alert())
    yield panel, bridge
    destroy(panel)
    destroy(bridge)


class TestTypedTextBugs:
    """Old panel: typed text was lowercased and 'this' matched 'hi'."""

    def test_typed_text_keeps_its_case(self, qapp):
        panel = AssistantPanel()
        _type(panel, "Is THIS Bad?")
        assert "Is THIS Bad?" in _chat(panel)
        destroy(panel)

    def test_words_containing_hi_are_not_a_greeting(self, qapp):
        panel = AssistantPanel()
        _type(panel, "is this normal")
        assert "Hello!" not in _chat(panel)
        destroy(panel)


class TestTemplateMode:
    def test_without_bridge(self, prefs):
        prefs(True, True)
        panel = AssistantPanel()
        _type(panel, "what happened?")
        assert panel.last_answer_source == SOURCE_TEMPLATE
        assert panel.last_answer_reason == ap.REASON_NO_BRIDGE
        assert panel.mode_text.startswith("AI off")
        destroy(panel)

    @pytest.mark.parametrize("enrichment, preference, reason", [
        (False, True, REASON_ENRICHMENT_OFF),
        (False, False, REASON_ENRICHMENT_OFF),
        (True, False, ap.REASON_PREFERENCE_OFF),
    ])
    def test_ai_off_uses_template_and_sends_nothing(self, prefs, enrichment, preference, reason):
        prefs(enrichment, preference)
        bridge = FakeBridge()
        panel = AssistantPanel(bridge)
        panel.explain_alert(_alert())
        _type(panel, "why was this raised?")
        assert bridge.asked == []
        assert (panel.last_answer_source, panel.last_answer_reason) == (SOURCE_TEMPLATE, reason)
        assert reason in _chat(panel) and "ASSISTANT · TEMPLATE" in _chat(panel)
        assert panel.mode_text == f"AI off: template answers only. {reason}"
        assert panel.header.subtitle_label.text() == ap.SUBTITLE_OFFLINE
        destroy(panel)
        destroy(bridge)


class TestAiMode:
    def test_mode_line_and_subtitle(self, ai_panel):
        panel, _ = ai_panel
        assert panel.mode_text == "AI: NVIDIA · nemotron-3-super-120b-a12b"
        assert "sent with alert data to NVIDIA" in panel.header.subtitle_label.text()

    def test_question_sent_with_alert_and_waiting_state(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "Has this IP hit other hosts?")
        question, alert, history = bridge.asked[0]
        assert question == "Has this IP hit other hosts?"
        assert alert.alert_id == "A-1" and history == []
        assert panel.is_waiting
        assert not panel.input_field.isEnabled() and not panel.send_btn.isEnabled()
        assert not any(b.isEnabled() for b in panel.quick_buttons)
        assert not panel.thinking_label.isHidden()
        assert panel.input_field.placeholderText() == ap.WAITING_PLACEHOLDER

    def test_ai_answer_is_labelled(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "Has this IP hit other hosts?")
        bridge.answer(AssistantAnswer(SOURCE_LLM, text="Yes, **3** alerts.", model=MODEL))
        assert (panel.last_answer_source, panel.last_answer_model) == (SOURCE_LLM, MODEL)
        chat = _chat(panel)
        assert "ASSISTANT · AI · nemotron-3-super-120b-a12b" in chat
        assert "Yes, 3 alerts." in chat and ap.AI_NOTE in chat
        assert not panel.is_waiting and panel.input_field.isEnabled()
        assert panel.thinking_label.isHidden()

    def test_ai_text_is_shown_literally(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "q")
        bridge.answer(AssistantAnswer(SOURCE_LLM, text='<img src="x"> <a href="y">z</a>', model=MODEL))
        assert '<img src="x"> <a href="y">z</a>' in _chat(panel)

    def test_off_topic_refusal(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "write me a poem")
        bridge.answer(AssistantAnswer(SOURCE_OFF_TOPIC, model=MODEL))
        assert panel.last_answer_source == SOURCE_OFF_TOPIC
        assert "ASSISTANT · OUT OF SCOPE" in _chat(panel) and ap.OFF_TOPIC_REPLY in _chat(panel)

    def test_failure_falls_back_to_template_with_reason(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "what should I do?")
        bridge.answer(AssistantAnswer(SOURCE_TEMPLATE, reason=REASON_TIMEOUT))
        assert (panel.last_answer_source, panel.last_answer_reason) == (SOURCE_TEMPLATE, REASON_TIMEOUT)
        chat = _chat(panel)
        assert REASON_TIMEOUT in chat and "Recommended Actions:" in chat

    def test_one_question_at_a_time(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "first")
        panel.input_field.setEnabled(True)  # even if forced, a second send is ignored
        _type(panel, "second")
        assert [q for q, _, _ in bridge.asked] == ["first"]

    def test_late_answer_after_switching_alert_is_dropped(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "about A-1")
        panel.explain_alert(_alert("A-2"))
        assert not panel.is_waiting and panel.input_field.isEnabled()
        bridge.answer(AssistantAnswer(SOURCE_LLM, text="old answer", model=MODEL), "ask-1")
        assert "old answer" not in _chat(panel)

    def test_unknown_request_id_ignored(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "q")
        bridge.answer(AssistantAnswer(SOURCE_LLM, text="stray", model=MODEL), "ask-99")
        assert panel.is_waiting and "stray" not in _chat(panel)

    def test_history_holds_the_last_three_exchanges(self, ai_panel):
        panel, bridge = ai_panel
        for i in range(4):
            _type(panel, f"q{i}")
            bridge.answer(AssistantAnswer(SOURCE_LLM, text=f"a{i}", model=MODEL))
        _type(panel, "q4")
        assert bridge.asked[-1][2] == [("q1", "a1"), ("q2", "a2"), ("q3", "a3")]

    def test_new_alert_starts_a_new_conversation(self, ai_panel):
        panel, bridge = ai_panel
        _type(panel, "q0")
        bridge.answer(AssistantAnswer(SOURCE_LLM, text="a0", model=MODEL))
        panel.explain_alert(_alert("A-2"))
        _type(panel, "q1")
        assert bridge.asked[-1][2] == []

    def test_greetings_and_help_stay_local(self, ai_panel):
        panel, bridge = ai_panel
        for text in ("hi", "Hello!", "help", "commands"):
            _type(panel, text)
        assert bridge.asked == []
        assert panel.last_answer_source == SOURCE_TEMPLATE

    def test_quick_buttons_never_go_online(self, ai_panel):
        panel, bridge = ai_panel
        for btn in panel.quick_buttons:
            btn.click()
        assert bridge.asked == []
        assert panel.last_answer_source == SOURCE_TEMPLATE and panel.last_answer_reason == ""

    def test_thinking_dots_follow_reduce_motion(self, ai_panel, monkeypatch):
        panel, _ = ai_panel
        monkeypatch.setattr(ap, "motion_enabled", lambda widget=None: True)
        _type(panel, "q")
        assert panel._thinking_timer.isActive()
        panel._tick_thinking()
        assert panel.thinking_label.text() == "Thinking."
        monkeypatch.setattr(ap, "motion_enabled", lambda widget=None: False)
        panel._tick_thinking()
        assert panel.thinking_label.text() == "Thinking…"
        assert not panel._thinking_timer.isActive()

    def test_no_dots_animation_offscreen(self, ai_panel):
        panel, _ = ai_panel
        _type(panel, "q")
        assert not panel._thinking_timer.isActive()  # motion is off offscreen
        assert panel.thinking_label.text() == "Thinking…"


def test_main_window_gives_the_panel_the_bridge(qapp, tmp_path):
    from unittest.mock import Mock
    from soc_copilot.phase4.controller.app_controller import AppController
    from soc_copilot.phase4.ui.main_window import MainWindow
    controller = AppController(str(tmp_path / "models"))
    controller._pipeline = Mock()
    window = MainWindow(controller)
    assert window.assistant_panel.bridge is window.bridge
    destroy(window)


def test_messages_follow_a_theme_switch(prefs):
    """Chat colours are baked into each message's HTML; a theme switch
    used to leave old messages in the previous theme (white on white)."""
    tm = ThemeManager.instance()
    tm.set_theme("dark")
    panel = AssistantPanel()
    panel.explain_alert(_alert())
    tm.set_theme("light")
    try:
        doc = panel.chat_display.document()
        color = doc.find("A brute force attack").charFormat().foreground().color().name()
        assert color == tm.palette.text.lower()
        assert "What is this alert about?" in _chat(panel)  # content kept
    finally:
        tm.set_theme("dark")
        destroy(panel)
