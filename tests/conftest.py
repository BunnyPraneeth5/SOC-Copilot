"""Pytest configuration for Qt tests"""

import os
import sys
import traceback

import pytest


@pytest.fixture(autouse=True)
def _isolate_soc_copilot_env(monkeypatch, tmp_path):
    """Keep a developer's local SOC_COPILOT_* settings from leaking into tests,
    and give each test an empty per-user folder (saved provider settings)."""
    for name in list(os.environ):
        if name.startswith("SOC_COPILOT_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SOC_COPILOT_DATA_DIR", str(tmp_path / "soc-copilot-user"))
    from soc_copilot.core import provider_settings
    monkeypatch.setattr(provider_settings, "_env_originals", {})


class MemoryKeyring:
    """In-memory credential store; tests never touch Windows Credential Manager."""

    priority = 1

    def __init__(self):
        self.store = {}

    def get_password(self, service, name):
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self.store[(service, name)] = value

    def delete_password(self, service, name):
        from keyring.errors import PasswordDeleteError
        if (service, name) not in self.store:
            raise PasswordDeleteError(name)
        del self.store[(service, name)]


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch):
    """Every test gets an empty in-memory key store (saved API keys of the
    developer running the suite must not leak in or be overwritten)."""
    import keyring
    store = MemoryKeyring()
    monkeypatch.setattr(keyring, "get_keyring", lambda: store)
    monkeypatch.setattr(keyring, "get_password", store.get_password)
    monkeypatch.setattr(keyring, "set_password", store.set_password)
    monkeypatch.setattr(keyring, "delete_password", store.delete_password)
    from soc_copilot.security import api_keys
    monkeypatch.setattr(api_keys, "_env_originals", {})
    return store


@pytest.fixture(scope="session")
def qapp():
    """Create QApplication for tests"""
    from PySide6.QtWidgets import QApplication
    
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    
    yield app
    
    # Cleanup
    app.quit()


@pytest.fixture
def qtbot(qapp):
    """Provide qtbot for widget testing"""
    try:
        from pytestqt.qtbot import QtBot
        return QtBot(qapp)
    except ImportError:
        # Fallback if pytest-qt not available
        from tests.qt_helpers import destroy

        class SimpleQtBot:
            def __init__(self):
                self._widgets = []

            def addWidget(self, widget):
                # Tests assert isVisible(), so show like before — but
                # track every widget and delete them all at teardown so
                # they don't accumulate for the whole session.
                self._widgets.append(widget)
                widget.show()
                return widget

        bot = SimpleQtBot()
        yield bot
        destroy(*bot._widgets)


# Unhandled exceptions in Qt callbacks (slots, timers): PySide6 passes them
# to sys.excepthook and keeps running, so a broken callback would otherwise
# go unnoticed (under PyQt6 it aborted the whole run with exit 127 /
# 0xC0000409). Record them and fail the test during which they surfaced.
_qt_callback_errors = []


def _record_unhandled(exc_type, exc, tb):
    _qt_callback_errors.append(
        "".join(traceback.format_exception(exc_type, exc, tb))
    )


sys.excepthook = _record_unhandled


@pytest.fixture(autouse=True)
def _fail_on_unhandled_qt_exceptions():
    _qt_callback_errors.clear()
    yield
    if _qt_callback_errors:
        errors = "\n".join(_qt_callback_errors)
        _qt_callback_errors.clear()
        pytest.fail(
            "Unhandled exception in a Qt callback (the real app only logs it "
            "and the action silently fails; may come from an earlier test's "
            "timer):\n" + errors
        )
