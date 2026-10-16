"""Milestone 8: "Test key" runs off the UI thread through the bridge.

The checker is a fake (no network); the real calls are in mcp/key_check.py.
"""

import threading
from unittest.mock import Mock

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from soc_copilot.mcp.key_check import ERROR, WORKS, KeyTestResult
from soc_copilot.phase4.ui.controller_bridge import (
    ControllerBridge,
    KeyTestSignals,
    KeyTestWorker,
)
from tests.qt_helpers import destroy

KEY = "nvapi-secret-0123456789"


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


class FakeChecker:
    def __init__(self):
        self.calls = []

    async def __call__(self, provider, key, *, model=None):
        self.calls.append((provider, key, model, threading.current_thread()))
        return KeyTestResult(provider, WORKS, "Key works · 2 models available.", ("a", "b"))


async def _broken(provider, key, *, model=None):
    raise RuntimeError(f"boom at https://api.shodan.io/api-info?key={key}")


def _wait(bridge, request_id):
    got = []
    bridge.keyTestFinished.connect(lambda rid, res: got.append((rid, res, threading.current_thread())))
    for _ in range(150):
        if got:
            break
        QTest.qWait(20)
    assert got and got[0][0] == request_id
    return got[0]


def test_result_arrives_on_the_ui_thread(qapp):
    checker = FakeChecker()
    bridge = ControllerBridge(Mock(spec=object), key_checker=checker)
    rid = bridge.check_provider_key("nvidia_nim", KEY, model="vendor/m")
    _, result, ui_thread = _wait(bridge, rid)
    assert (result.state, result.models) == (WORKS, ("a", "b"))
    provider, key, model, worker_thread = checker.calls[0]
    assert (provider, key, model) == ("nvidia_nim", KEY, "vendor/m")
    assert worker_thread is not threading.main_thread()
    assert ui_thread is threading.main_thread()
    destroy(bridge)


def test_carrier_owned_by_bridge_and_freed(qapp):
    bridge = ControllerBridge(Mock(spec=object), key_checker=FakeChecker())
    rid = bridge.check_provider_key("shodan", KEY)
    assert len(bridge.findChildren(KeyTestSignals)) == 1
    _wait(bridge, rid)
    QTest.qWait(50)  # deleteLater runs in the event loop
    assert bridge.findChildren(KeyTestSignals) == []
    assert bridge._active_key_tests == {}
    destroy(bridge)


def test_each_test_has_its_own_id(qapp):
    bridge = ControllerBridge(Mock(spec=object), key_checker=FakeChecker())
    first = bridge.check_provider_key("shodan", KEY)
    _wait(bridge, first)
    second = bridge.check_provider_key("shodan", KEY)
    assert first != second
    _wait(bridge, second)
    destroy(bridge)


def test_unexpected_error_never_shows_the_key(qapp):
    signals = KeyTestSignals()
    got = []
    signals.finished.connect(lambda rid, res: got.append(res))
    worker = KeyTestWorker("key-1", "shodan", KEY, None, signals, _broken)
    worker.run()
    result = got[0]
    assert result.state == ERROR and result.message == "The test failed unexpectedly."
    assert KEY not in repr(result)
    assert worker._key == ""  # the worker drops the key when done
    destroy(signals)


def test_bridge_keeps_no_copy_of_the_key(qapp):
    bridge = ControllerBridge(Mock(spec=object), key_checker=FakeChecker())
    rid = bridge.check_provider_key("abuseipdb", KEY)
    _wait(bridge, rid)
    assert KEY not in repr(vars(bridge))
    destroy(bridge)
