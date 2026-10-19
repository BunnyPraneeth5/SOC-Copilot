"""Alert reasoning is always text.

Network-flow ML alerts carried the model's reasoning as a list of strings
(and were stored that way); PySide6 refuses a list in a QLabel, so the
Investigation page showed a Qt error instead of the alert (seen with real
data), and other places rendered "['...', '...']".
"""

from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from soc_copilot.phase4.controller.result_store import ResultStore
from soc_copilot.phase4.controller.schemas import AlertSummary, AnalysisResult
from soc_copilot.phase4.ui.alert_details import AlertDetailsPanel
from tests.qt_helpers import destroy

REASONS = ["Classified as Exfiltration with 100.0% confidence",
           "High anomaly score (0.99) indicates unusual behavior"]


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


def _alert(reasoning):
    return AlertSummary(
        alert_id="A-1", priority="P0-Critical", classification="Exfiltration",
        confidence=1.0, anomaly_score=0.99, risk_score=1.0, source_ip="10.20.30.17",
        destination_ip="192.0.2.200", timestamp=datetime(2026, 10, 19, 17, 39),
        reasoning=reasoning, suggested_action="Immediate investigation required",
    )


def test_list_reasoning_becomes_one_reason_per_line():
    assert _alert(REASONS).reasoning == "\n".join(REASONS)
    assert _alert(("only one",)).reasoning == "only one"
    assert _alert("already text").reasoning == "already text"


def test_stored_list_reasoning_is_text_after_loading(tmp_path):
    db = tmp_path / "results.db"
    store = ResultStore(db_path=db)
    alert = _alert("x")
    alert.reasoning = list(REASONS)  # as older versions saved ML alerts
    store.add(AnalysisResult(batch_id="B-1", timestamp=datetime(2026, 10, 19), alerts=[alert]))
    reloaded = ResultStore(db_path=db).get_by_id("B-1").alerts[0]
    assert reloaded.reasoning == "\n".join(REASONS)


def test_investigation_page_shows_list_reasoning(qapp):
    alert = _alert(list(REASONS))
    bridge = SimpleNamespace(
        get_alert_by_id=lambda batch: SimpleNamespace(batch_id=batch, alerts=[alert]),
        get_alert_status=lambda alert_id: "New",
        get_feedback_for_alert=lambda alert_id: [],
    )
    panel = AlertDetailsPanel(bridge)
    panel.show_alert("B-1", alert_id="A-1")
    texts = [label.text() for label in panel.details_widget.findChildren(QLabel)]
    assert "\n".join(REASONS) in texts
    assert not any("called with wrong argument types" in t for t in texts)
    destroy(panel)
