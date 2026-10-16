"""Redrawing the Investigation page must not leave old widgets behind.

show_alert() runs again on every theme switch. Widgets inside the nested
row layouts (score, IP and ID fields, the status row) used to survive the
clear, stay parented to the page without a layout, and paint over the new
content (seen after the PySide6 switch).
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QComboBox

from soc_copilot.phase4.ui.alert_details import AlertDetailsPanel, DetailField
from tests.qt_helpers import destroy


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


def _panel():
    alert = SimpleNamespace(
        alert_id="A-1", priority="P0-Critical", classification="BruteForce",
        timestamp=datetime(2026, 10, 16, 21, 40), source_ip="203.0.113.7",
        destination_ip="10.0.0.5", confidence=0.9, anomaly_score=0.8,
        risk_score=0.95, reasoning="r", suggested_action="block",
    )
    bridge = Mock()
    bridge.get_alert_by_id.return_value = SimpleNamespace(batch_id="b1", alerts=[alert])
    bridge.get_alert_status.return_value = "New"
    bridge.get_feedback_for_alert.return_value = []
    return AlertDetailsPanel(bridge)


def _flush(app):
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _alive(panel, cls):
    return len(panel.details_widget.findChildren(cls))


def test_redraw_leaves_no_old_widgets(qapp):
    panel = _panel()
    panel.show_alert("b1", alert_id="A-1")
    _flush(qapp)
    fields, combos = _alive(panel, DetailField), _alive(panel, QComboBox)
    assert fields == 7  # 3 scores, 2 IPs, alert ID, batch ID

    for _ in range(3):  # e.g. three theme switches
        panel.show_alert("b1", alert_id="A-1")
        _flush(qapp)

    assert _alive(panel, DetailField) == fields
    assert _alive(panel, QComboBox) == combos
    destroy(panel)


def test_placeholder_after_alert_clears_rows(qapp):
    panel = _panel()
    panel.show_alert("b1", alert_id="A-1")
    panel._show_placeholder()
    _flush(qapp)
    assert _alive(panel, DetailField) == 0
    destroy(panel)
