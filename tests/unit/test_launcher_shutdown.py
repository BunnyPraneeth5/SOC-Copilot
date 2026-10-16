"""Launcher: live system-log analysis stops before Python shuts down.

On close the launcher terminated the exporter processes but left the
collector's daemon threads analysing a batch while the interpreter
finalised: scikit-learn printed hundreds of warnings and Python aborted
("could not acquire lock for <stderr> at interpreter shutdown").
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from launch_ui import stop_background_work  # noqa: E402
from soc_copilot.phase4.ingestion import IngestionController  # noqa: E402


class FakeIntegration:
    def __init__(self, log, fail=False):
        self.log, self.fail = log, fail

    def stop(self):
        self.log.append("integration")
        if self.fail:
            raise RuntimeError("boom")


class FakeProc:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def terminate(self):
        self.log.append(self.name)


def test_stops_analysis_before_exporters():
    log = []
    background = {"integration": FakeIntegration(log),
                  "exporters": [FakeProc(log, "security"), FakeProc(log, "system")]}
    stop_background_work(background)
    assert log == ["integration", "security", "system"]


def test_second_call_does_nothing():
    log = []
    background = {"integration": FakeIntegration(log), "exporters": [FakeProc(log, "p")]}
    stop_background_work(background)  # aboutToQuit
    stop_background_work(background)  # finally block
    assert log == ["integration", "p"]


def test_without_system_logs():
    stop_background_work({"integration": None, "exporters": []})
    stop_background_work({})


def test_errors_do_not_block_the_exporters():
    log = []
    stop_background_work({"integration": FakeIntegration(log, fail=True),
                          "exporters": [FakeProc(log, "p")]})
    assert log == ["integration", "p"]


def test_real_collector_threads_are_stopped():
    """A collector mid-run (slow batch analysis) is really stopped."""
    batches = []

    def slow_analysis(records):
        time.sleep(0.2)
        batches.append(len(records))

    collector = IngestionController(batch_interval=0.1)
    collector.set_batch_callback(slow_analysis)
    assert collector.start()
    collector._on_line("Oct 16 21:40:01 web1 sshd[811]: Failed password for root")
    time.sleep(0.8)  # the flush thread picks the batch up
    assert collector.is_running()

    class Integration:  # what SystemLogIntegration.stop() does
        def stop(self):
            collector.stop()

    stop_background_work({"integration": Integration(), "exporters": []})
    assert not collector.is_running()
    assert batches  # the batch in progress was finished, not cut off
