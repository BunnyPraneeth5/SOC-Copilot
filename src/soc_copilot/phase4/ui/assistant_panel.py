"""Interactive Chat Assistant Panel with user input support.

Milestone 7: typed questions go to the report AI provider (through
``ControllerBridge.ask_assistant``, off the UI thread) when both opt-ins are
on (online enrichment + Settings > Assistant). Otherwise, and whenever the
AI fails, the fixed template answers are used. Every answer is labelled
AI, Template or Out of scope. Quick buttons always use the templates.
"""

import html
import re

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QLabel, QLineEdit, QPushButton, QFrame
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont

from soc_copilot.mcp.assistant_agent import (
    REASON_ENRICHMENT_OFF,
    SOURCE_LLM,
    SOURCE_OFF_TOPIC,
    SOURCE_TEMPLATE,
)
from soc_copilot.mcp.report_agent import report_llm_chain_models
from soc_copilot.security.network import online_enrichment_enabled

from .assistant_prefs import online_ai_active, online_ai_preference
from .theme import ThemeManager, set_role, PAGE_MARGIN, PAGE_SPACING
from .components import PageHeader, text_button
from .icons import icon_label, set_icon
from .motion import motion_enabled

SUBTITLE_OFFLINE = "Explains the selected alert from local analysis. Nothing leaves this machine."
REASON_PREFERENCE_OFF = "Online AI is off (Settings > Assistant)."
REASON_NO_BRIDGE = "Online AI is not available here."
OFF_TOPIC_REPLY = "I can only answer questions about your alerts and logs."
AI_NOTE = "AI-generated from your alert data. Check before acting."
WAITING_PLACEHOLDER = "Waiting for the answer..."
INPUT_PLACEHOLDER = "Ask a question about the selected alert..."

# Typed messages answered locally even when the AI is on (never sent)
_LOCAL_PHRASES = {"hi", "hello", "hey", "hi there", "hello there", "help", "commands"}

_PROVIDER_NAMES = {"nvidia_nim": "NVIDIA", "openrouter": "OpenRouter"}


def _palette():
    return ThemeManager.instance().palette


def _short_model(model: str) -> str:
    """'nvidia/nemotron-3-super-120b-a12b' -> 'nemotron-3-super-120b-a12b'."""
    return (model or "").rsplit("/", 1)[-1]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


class AssistantPanel(QWidget):
    """Interactive chat assistant with Q&A input"""

    THINKING_INTERVAL_MS = 400

    def __init__(self, bridge=None):
        super().__init__()
        self.bridge = bridge
        self.current_alert = None
        self._pending_id: str | None = None
        self._pending_question = ""
        self._history: list[tuple[str, str]] = []
        self._dots = 0
        # Every message, so a theme switch can redraw them in the new colours
        self._messages: list[tuple[str, str, dict]] = []
        # Last answer, for tests and screenshots (label text depends on fonts)
        self.last_answer_source = ""
        self.last_answer_model = ""
        self.last_answer_reason = ""
        self._init_ui()
        ThemeManager.instance().theme_changed.connect(self._apply_theme)
        if bridge is not None and hasattr(bridge, "assistantAnswered"):
            bridge.assistantAnswered.connect(self._on_answer)

    def _apply_theme(self):
        """Re-apply palette-derived styles after a theme switch."""
        p = _palette()
        self.chat_display.setStyleSheet(f"""
            QTextEdit {{
                background-color: {p.surface};
                color: {p.text};
                border: 1px solid {p.surface_alt};
                border-radius: 8px;
                padding: 14px;
                font-size: 13px;
            }}
        """)
        self._input_frame.setStyleSheet(f"""
            QFrame#chatInputFrame {{
                background-color: {p.surface};
                border: 1px solid {p.surface_alt};
                border-radius: 8px;
            }}
        """)
        self.input_field.setStyleSheet(f"""
            QLineEdit {{
                background-color: transparent;
                border: none;
                color: {p.text};
                font-size: 13px;
                padding: 4px;
            }}
        """)
        self._redraw_messages()

    def _init_ui(self):
        layout = QVBoxLayout()
        layout.setSpacing(PAGE_SPACING)
        layout.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN)

        self.header = PageHeader("Assistant", "message-square", SUBTITLE_OFFLINE)
        self._header = self.header.title_label
        layout.addWidget(self.header)

        self.chat_display = QTextEdit()
        self.chat_display.setReadOnly(True)
        layout.addWidget(self.chat_display, 1)

        # "Thinking..." while the AI answers (hidden otherwise)
        self.thinking_label = QLabel("")
        set_role(self.thinking_label, "pageSubtitle")
        self.thinking_label.setVisible(False)
        layout.addWidget(self.thinking_label)
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(self.THINKING_INTERVAL_MS)
        self._thinking_timer.timeout.connect(self._tick_thinking)

        # Quick questions (always local templates)
        actions_layout = QHBoxLayout()
        actions_layout.setSpacing(8)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        self.quick_buttons = []
        quick_actions = [
            ("Why was this raised?", "why", "help-circle"),
            ("Explain", "explain", "book-open"),
            ("Recommended action", "action", "shield"),
            ("Risk", "risk", "bar-chart"),
        ]
        for text, cmd, icon in quick_actions:
            btn = text_button(text, icon)
            btn.clicked.connect(lambda checked, c=cmd: self._handle_quick_action(c))
            actions_layout.addWidget(btn)
            self.quick_buttons.append(btn)
        actions_layout.addStretch()
        layout.addLayout(actions_layout)

        # Input area
        input_frame = QFrame()
        input_frame.setObjectName("chatInputFrame")
        self._input_frame = input_frame
        input_layout = QHBoxLayout()
        input_layout.setContentsMargins(12, 6, 6, 6)

        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText(INPUT_PLACEHOLDER)
        self.input_field.returnPressed.connect(self._handle_user_input)
        input_layout.addWidget(self.input_field)

        self.send_btn = text_button("Send", "send", "primary", "text_inverse")
        self.send_btn.clicked.connect(self._handle_user_input)
        input_layout.addWidget(self.send_btn)

        input_frame.setLayout(input_layout)
        layout.addWidget(input_frame)

        # Mode line: where typed questions are answered
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(2, 0, 0, 0)
        mode_row.setSpacing(6)
        mode_row.addWidget(icon_label("cpu", "text_muted", 14))
        self.mode_label = QLabel("")
        set_role(self.mode_label, "pageSubtitle")
        mode_row.addWidget(self.mode_label, 1)
        layout.addLayout(mode_row)

        self.setLayout(layout)
        self._apply_theme()
        self._refresh_mode()
        self._show_welcome()

    # ----- mode ------------------------------------------------------------

    def _ai_available(self) -> bool:
        return self.bridge is not None and hasattr(self.bridge, "ask_assistant") \
            and online_ai_active()

    def _off_reason(self) -> str:
        """Why typed questions use templates ('' when the AI is available)."""
        if self.bridge is None or not hasattr(self.bridge, "ask_assistant"):
            return REASON_NO_BRIDGE
        if not online_enrichment_enabled():
            return REASON_ENRICHMENT_OFF
        if not online_ai_preference():
            return REASON_PREFERENCE_OFF
        return ""

    def _primary_model(self) -> tuple[str, str]:
        try:
            provider, model = report_llm_chain_models()[0]
        except Exception:
            return "", ""
        return _PROVIDER_NAMES.get(provider, provider), model

    def _refresh_mode(self) -> None:
        """Update the mode line and page subtitle (re-read before each use;
        the Settings switch emits no signal)."""
        provider, model = self._primary_model() if self._ai_available() else ("", "")
        if provider:
            self.mode_text = f"AI: {provider} · {_short_model(model)}"
            self.header.set_subtitle(
                f"Typed questions are sent with alert data to {provider}. "
                "Quick buttons stay on this machine."
            )
        else:
            reason = self._off_reason() or "AI provider is not configured."
            self.mode_text = f"AI off: template answers only. {reason}"
            self.header.set_subtitle(SUBTITLE_OFFLINE)
        self.mode_label.setText(self.mode_text)
        self.mode_label.setToolTip(self.mode_text)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_mode()

    # ----- conversation ------------------------------------------------------

    def _clear_chat(self) -> None:
        self.chat_display.clear()
        self._messages = []

    def _show_welcome(self):
        """Show welcome message"""
        self._clear_chat()
        self._add_message("system", "Assistant ready.")
        self._add_message("system", "Select an alert from the table to analyze, or ask a general question.")
        self._add_message("system", "Quick commands: why, explain, action, risk")

    def explain_alert(self, alert):
        """Display alert explanation (a new conversation)."""
        self.current_alert = alert
        self._history = []
        self._set_waiting(False)  # a late answer to the old alert is dropped
        self._clear_chat()

        self._add_message("system", f"Analyzing: {alert.classification}")

        # Auto-generate initial explanation (local template)
        self._add_message("user", "What is this alert about?")
        self._add_template_answer(self._generate_explanation(alert))

        # Enable quick buttons
        for btn in self.quick_buttons:
            btn.setEnabled(True)

    @property
    def is_waiting(self) -> bool:
        return self._pending_id is not None

    def _handle_user_input(self):
        """Process user input"""
        if self.is_waiting:
            return
        question = self.input_field.text().strip()
        if not question:
            return

        self.input_field.clear()
        self._add_message("user", question)
        self._refresh_mode()

        if " ".join(_words(question)) in _LOCAL_PHRASES:
            self._add_template_answer(self._answer_general(question.lower()))
            return
        if not self._ai_available():
            self._answer_with_template(question, self._off_reason())
            return

        self._pending_question = question
        self._pending_id = self.bridge.ask_assistant(
            question, self.current_alert, list(self._history)
        )
        self._set_waiting(True)

    def _on_answer(self, request_id: str, answer) -> None:
        """Answer from the bridge (UI thread). Late answers are dropped."""
        if request_id != self._pending_id:
            return
        question = self._pending_question
        self._set_waiting(False)

        if answer.source == SOURCE_LLM:
            self._add_message(
                "assistant", answer.text,
                label=f"ASSISTANT · AI · {_short_model(answer.model)}",
                tone="accent", note=AI_NOTE,
            )
            self._remember(question, answer.text, SOURCE_LLM, answer.model)
        elif answer.source == SOURCE_OFF_TOPIC:
            self._add_message(
                "assistant", OFF_TOPIC_REPLY,
                label="ASSISTANT · OUT OF SCOPE", tone="warning",
            )
            self._remember(question, OFF_TOPIC_REPLY, SOURCE_OFF_TOPIC, answer.model)
        else:
            self._answer_with_template(question, answer.reason)

    def _answer_with_template(self, question: str, reason: str) -> None:
        text = self._generate_response(question.lower())
        self._add_template_answer(text, reason)
        self._remember(question, text, SOURCE_TEMPLATE, reason=reason)

    def _add_template_answer(self, text: str, reason: str = "") -> None:
        self._add_message("assistant", text, label="ASSISTANT · TEMPLATE",
                          tone="text_muted", reason=reason)
        self.last_answer_source = SOURCE_TEMPLATE
        self.last_answer_model = ""
        self.last_answer_reason = reason

    def _remember(self, question, text, source, model="", reason=""):
        self._history = (self._history + [(question, text)])[-3:]
        self.last_answer_source = source
        self.last_answer_model = model
        self.last_answer_reason = reason

    def _set_waiting(self, waiting: bool) -> None:
        if not waiting:
            self._pending_id = None
            self._pending_question = ""
        self.input_field.setEnabled(not waiting)
        self.send_btn.setEnabled(not waiting)
        for btn in self.quick_buttons:
            btn.setEnabled(not waiting)
        self.input_field.setPlaceholderText(WAITING_PLACEHOLDER if waiting else INPUT_PLACEHOLDER)
        self.thinking_label.setVisible(waiting)
        self._dots = 0
        if waiting:
            self.thinking_label.setText("Thinking…")
            if motion_enabled(self):
                self._thinking_timer.start()
        else:
            self._thinking_timer.stop()
            self.input_field.setFocus()

    def _tick_thinking(self) -> None:
        if not self.is_waiting or not motion_enabled(self):
            self.thinking_label.setText("Thinking…")
            self._thinking_timer.stop()
            return
        self._dots = (self._dots + 1) % 4
        self.thinking_label.setText("Thinking" + "." * self._dots)

    def _handle_quick_action(self, action: str):
        """Handle quick action button click (local templates only)."""
        if not self.current_alert:
            self._add_template_answer("Please select an alert first.")
            return

        self._add_message("user", action.capitalize())

        if action == "why":
            response = self._generate_why(self.current_alert)
        elif action == "explain":
            response = self._generate_explanation(self.current_alert)
        elif action == "action":
            response = self._generate_action(self.current_alert)
        elif action == "risk":
            response = self._generate_risk(self.current_alert)
        else:
            response = "Unknown action"

        self._add_template_answer(response)

    # ----- templates ---------------------------------------------------------

    def _generate_response(self, question: str) -> str:
        """Generate response based on question"""
        if not self.current_alert:
            return self._answer_general(question)

        alert = self.current_alert

        if "why" in question or "reason" in question:
            return self._generate_why(alert)
        elif "action" in question or "do" in question or "fix" in question:
            return self._generate_action(alert)
        elif "risk" in question or "score" in question or "severity" in question:
            return self._generate_risk(alert)
        elif "explain" in question or "what" in question or "mean" in question:
            return self._generate_explanation(alert)
        elif "source" in question or "ip" in question or "from" in question:
            return f"Source IP: {alert.source_ip or 'Unknown'}\nDestination: {alert.destination_ip or 'Unknown'}"
        else:
            return self._answer_general(question)

    def _answer_general(self, question: str) -> str:
        """Answer general questions (whole words, so 'this' is not 'hi')."""
        general_answers = {
            "help": "I can help you understand alerts. Select an alert and ask:\n• Why was this generated?\n• What should I do?\n• What's the risk level?",
            "hi": "Hello! I'm your SOC assistant. Select an alert to analyze.",
            "hello": "Hi there! Ready to help you investigate security alerts.",
            "commands": "Available commands:\n• why - Get reason for alert\n• explain - Full explanation\n• action - Recommended actions\n• risk - Risk assessment",
        }

        words = set(_words(question))
        for key, answer in general_answers.items():
            if key in words:
                return answer

        return "I can help analyze security alerts. Select an alert from the table, then ask me questions about it."

    def _generate_why(self, alert) -> str:
        """Generate why explanation"""
        return f"""This alert was generated because:

• **Classification**: {alert.classification} (conf: {alert.confidence:.0%})
• **Anomaly Score**: {alert.anomaly_score:.3f}
• **Risk Score**: {alert.risk_score:.3f}
• **Priority**: {alert.priority}

{alert.reasoning}"""

    def _generate_explanation(self, alert) -> str:
        """Generate detailed explanation"""
        templates = {
            "BruteForce": "A brute force attack involves repeated login attempts to guess credentials. Multiple failed authentication attempts from the same source indicate credential stuffing or password guessing.",
            "PortScan": "Port scanning is reconnaissance activity where an attacker probes network ports to identify running services and potential vulnerabilities.",
            "DDoS": "Distributed Denial of Service attack floods your systems with traffic to make services unavailable. High volume traffic from multiple sources is a key indicator.",
            "DataExfiltration": "Data exfiltration involves unauthorized transfer of data outside the network. Large outbound transfers to unusual destinations indicate possible data theft.",
            "SQLInjection": "SQL injection exploits vulnerabilities in database queries to access or manipulate data through malicious input.",
            "XSS": "Cross-Site Scripting injects malicious scripts into web pages to steal data or hijack user sessions.",
            "Benign": "This activity appears to be normal network behavior with no indicators of malicious intent.",
        }

        base = templates.get(alert.classification,
            f"This {alert.classification} pattern indicates potentially malicious activity requiring investigation.")

        return f"**{alert.classification}**\n\n{base}"

    def _generate_action(self, alert) -> str:
        """Generate recommended action"""
        return f"""**Recommended Actions:**

{alert.suggested_action}

**Investigation Steps:**
1. Review source IP reputation: {alert.source_ip or 'N/A'}
2. Check historical activity for this pattern
3. Correlate with other security events
4. Document findings in incident report"""

    def _generate_risk(self, alert) -> str:
        """Generate risk assessment"""
        risk_level = "LOW" if alert.risk_score < 0.3 else "MEDIUM" if alert.risk_score < 0.7 else "HIGH"

        return f"""**Risk Assessment**

• Level: **{risk_level}**
• Score: {alert.risk_score:.2f}/1.00
• Priority: {alert.priority}
• Confidence: {alert.confidence:.0%}

{'Requires immediate attention.' if risk_level == 'HIGH' else 'Monitor and review as needed.' if risk_level == 'LOW' else 'Investigate when possible.'}"""

    # ----- rendering ---------------------------------------------------------

    @staticmethod
    def _format(text: str) -> str:
        """Escape first (HTML in user text or alert data is shown
        literally), then render only ``**bold**``, ``*italic*`` and line
        breaks. Italic needs the asterisks against the words, so "* item"
        bullets and "2 * 3" stay as typed."""
        text = html.escape(text, quote=False)
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
        text = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![*\w])", r"<i>\1</i>", text)
        return text.replace("\n", "<br>")

    def _add_message(self, role: str, text: str, *, label: str = "",
                     tone: str = "accent", reason: str = "", note: str = ""):
        """Add styled message to chat.

        ``label`` overrides the speaker label (e.g. "ASSISTANT · AI · model"),
        ``tone`` is its palette colour, ``reason`` a muted line above the text
        and ``note`` a muted line below it.
        """
        options = {"label": label, "tone": tone, "reason": reason, "note": note}
        self._messages.append((role, text, options))
        self.chat_display.append(self._block(role, text, **options))

    def _redraw_messages(self) -> None:
        """Re-render the conversation with the current palette (colours are
        part of each message's HTML, so a theme switch needs a redraw)."""
        if not self._messages:
            return
        self.chat_display.clear()
        for role, text, options in self._messages:
            self.chat_display.append(self._block(role, text, **options))
        bar = self.chat_display.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _block(self, role: str, text: str, *, label: str = "",
               tone: str = "accent", reason: str = "", note: str = "") -> str:
        """HTML of one message in the current palette."""
        text = self._format(text)

        p = _palette()
        if role == "user":
            block = (
                f'<div style="margin: 8px 0;"><span style="color: {p.text_muted}; '
                f'font-size: 11px; font-weight: 600;">YOU</span><br>'
                f'<span style="color: {p.text};">{text}</span></div>'
            )
        elif role == "assistant":
            color = getattr(p, tone, p.accent)
            muted = p.text_muted
            extra_top = (f'<span style="color: {muted}; font-size: 11px;">'
                         f'{self._format(reason)}</span><br>') if reason else ""
            extra_bottom = (f'<br><span style="color: {muted}; font-size: 11px;">'
                            f'{self._format(note)}</span>') if note else ""
            block = (
                f'<div style="margin: 8px 0;"><span style="color: {color}; '
                f'font-size: 11px; font-weight: 600;">{self._format(label or "ASSISTANT")}</span><br>'
                f'{extra_top}<span style="color: {p.text};">{text}</span>{extra_bottom}</div>'
            )
        else:
            block = f'<div style="color: {p.text_muted}; margin: 4px 0;">{text}</div>'
        return block
