"""Read-only bridge between UI and AppController"""

import asyncio
import inspect
import uuid
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Callable
from pathlib import Path
from datetime import datetime
import threading
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal
from ..controller import AppController, AnalysisResult
from ..controller.schemas import SOURCE_UPLOAD, StageEvent
from soc_copilot.mcp import AgentLookupError, MCPOrchestrator, ThreatReport
from soc_copilot.mcp.assistant_agent import (
    SOURCE_TEMPLATE,
    AssistantAgent,
    AssistantAnswer,
    build_assistant_context,
)
from soc_copilot.mcp.key_check import ERROR, KeyTestResult, check_key
from soc_copilot.security.input_validator import validate_log_file


@dataclass(frozen=True)
class InvestigationError:
    """Controlled error payload safe to pass back to the UI thread."""

    message: str
    error_type: str


class InvestigationSignals(QObject):
    """Per-task signal carrier owned outside the QRunnable."""

    reportReady = Signal(str, object, object)  # target, ThreatReport | None, InvestigationError | None
    stageUpdated = Signal(str, object)  # target, StageEvent (Milestone 6b)


def _accepts_on_stage(investigate) -> bool:
    try:
        return "on_stage" in inspect.signature(investigate).parameters
    except (TypeError, ValueError):
        return False


class InvestigationWorker(QRunnable):
    """Run one MCP investigation in a worker thread."""

    def __init__(
        self,
        target: str,
        signals: InvestigationSignals,
        orchestrator_factory: Callable[[], MCPOrchestrator] = MCPOrchestrator,
    ) -> None:
        super().__init__()
        self.target = target
        self.signals = signals
        self._orchestrator_factory = orchestrator_factory
        # one id per run, so the investigation graph starts fresh each time
        self.investigation_id = f"inv-{uuid.uuid4().hex[:12]}"

    def _on_stage(self, stage: str, status: str, detail: str = "") -> None:
        """Orchestrator progress (worker thread) -> queued Qt signal."""
        self.signals.stageUpdated.emit(self.target, StageEvent(
            batch_id=self.investigation_id,
            stage=stage,
            status=status,
            detail=detail,
        ))

    def run(self) -> None:
        report: ThreatReport | None = None
        error: InvestigationError | None = None

        try:
            orchestrator = self._orchestrator_factory()
            if _accepts_on_stage(orchestrator.investigate):
                coro = orchestrator.investigate(self.target, on_stage=self._on_stage)
            else:
                coro = orchestrator.investigate(self.target)
            report = asyncio.run(coro)
        except AgentLookupError as exc:
            error = InvestigationError(str(exc), type(exc).__name__)
        except Exception as exc:
            error = InvestigationError(str(exc), type(exc).__name__)

        self.signals.reportReady.emit(self.target, report, error)


class ProviderCheckSignals(QObject):
    """Per-task signal carrier for a connectivity probe."""

    providersChecked = Signal(object)  # list[ProviderStatus] | None


class ProviderCheckWorker(QRunnable):
    """Probe provider connectivity off the UI thread."""

    def __init__(self, signals: ProviderCheckSignals) -> None:
        super().__init__()
        self.signals = signals

    def run(self) -> None:
        try:
            from soc_copilot.mcp.provider_registry import check_connectivity

            result = asyncio.run(check_connectivity())
        except Exception:
            result = None
        self.signals.providersChecked.emit(result)


class AssistantSignals(QObject):
    """Per-question signal carrier (Milestone 7)."""

    answered = Signal(str, object)  # request_id, AssistantAnswer


class AssistantWorker(QRunnable):
    """Answer one Assistant question in a worker thread.

    It gets a prepared plain-data context, never the controller, so it can
    read alert data but not change triage, feedback or logs.
    """

    def __init__(
        self,
        request_id: str,
        question: str,
        context: dict,
        signals: AssistantSignals,
        agent_factory: Callable[[], AssistantAgent] = AssistantAgent,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.question = question
        self.context = context
        self.signals = signals
        self._agent_factory = agent_factory

    def run(self) -> None:
        try:
            agent = self._agent_factory()
            answer = asyncio.run(agent.answer(self.question, self.context))
        except Exception as exc:
            answer = AssistantAnswer(
                SOURCE_TEMPLATE, reason=f"AI unavailable: {type(exc).__name__}"
            )
        self.signals.answered.emit(self.request_id, answer)


class KeyTestSignals(QObject):
    """Per-test signal carrier (Milestone 8)."""

    finished = Signal(str, object)  # request_id, KeyTestResult


class KeyTestWorker(QRunnable):
    """Run one provider "Test key" call in a worker thread."""

    def __init__(self, request_id: str, provider: str, key: str, model: str | None,
                 signals: KeyTestSignals, checker: Callable = check_key) -> None:
        super().__init__()
        self.request_id = request_id
        self.provider = provider
        self._key = key
        self.model = model
        self.signals = signals
        self._checker = checker

    def run(self) -> None:
        try:
            result = asyncio.run(self._checker(self.provider, self._key, model=self.model))
        except Exception:
            # Never str(exc): it can contain the request URL and so the key
            result = KeyTestResult(self.provider, ERROR, "The test failed unexpectedly.")
        self._key = ""
        self.signals.finished.emit(self.request_id, result)


class ControllerBridge(QObject):
    """Adapter for UI to access AppController with file upload support and status reporting"""

    reportReady = Signal(str, object, object)  # target, ThreatReport | None, InvestigationError | None
    providersChecked = Signal(object)  # list[ProviderStatus] | None
    investigationStageUpdated = Signal(str, object)  # target, StageEvent (6b)
    resultsUpdated = Signal()  # results store changed (debounced)
    _resultArrived = Signal()  # internal: raw listener callback relay
    pipelineStageUpdated = Signal(object)  # StageEvent (Milestone 6a)
    assistantAnswered = Signal(str, object)  # request_id, AssistantAnswer (M7)
    keyTestFinished = Signal(str, object)  # request_id, KeyTestResult (M8)

    def __init__(
        self,
        controller: AppController,
        orchestrator_factory: Optional[Callable[[], MCPOrchestrator]] = None,
        assistant_agent_factory: Optional[Callable[[], AssistantAgent]] = None,
        key_checker: Optional[Callable] = None,
    ):
        super().__init__()
        self._controller = controller
        # None -> MCPOrchestrator, looked up per investigation
        self._orchestrator_factory = orchestrator_factory
        # None -> AssistantAgent, looked up per question
        self._assistant_agent_factory = assistant_agent_factory
        self._active_questions: dict[str, tuple] = {}
        # None -> mcp.key_check.check_key (tests pass a fake)
        self._key_checker = key_checker
        self._active_key_tests: dict[str, dict] = {}
        self._permission_status = None
        self._sources_added = 0
        self._process_lock = threading.Lock()  # Serialize pipeline access
        self._in_flight_targets: set[str] = set()
        self._active_investigations: dict[str, dict[str, object]] = {}

        # Event-driven refresh: the controller notifies us on a worker
        # thread; emit _resultArrived (queued to the UI thread) and
        # coalesce bursts into one resultsUpdated after 250 ms of quiet.
        self._result_timer = QTimer(self)
        self._result_timer.setSingleShot(True)
        self._result_timer.setInterval(250)
        self._result_timer.timeout.connect(self.resultsUpdated.emit)
        self._resultArrived.connect(self._schedule_results_updated)
        add_listener = getattr(controller, "add_result_listener", None)
        if callable(add_listener):
            add_listener(lambda _result: self._resultArrived.emit())

        # Live pipeline graph: relay every stage event. Emitted on the
        # worker thread; Qt queues delivery to slots on the UI thread. Not
        # debounced — a batch produces only ~20 events.
        add_stage_listener = getattr(controller, "add_stage_listener", None)
        remove_stage_listener = getattr(controller, "remove_stage_listener", None)
        if callable(add_stage_listener):
            relay = self._on_stage_event
            add_stage_listener(relay)
            if callable(remove_stage_listener):
                # closure, not a bound method: must not touch the dying bridge
                self.destroyed.connect(lambda *_: remove_stage_listener(relay))

        self._check_permissions()

    def _on_stage_event(self, event) -> None:
        self.pipelineStageUpdated.emit(event)

    def _schedule_results_updated(self) -> None:
        """Throttle: start the timer on the first arrival only, so a steady
        stream of results still refreshes the UI every 250 ms."""
        if not self._result_timer.isActive():
            self._result_timer.start()

    def request_refresh(self) -> None:
        """Emit resultsUpdated immediately (manual refresh, upload done)."""
        self.resultsUpdated.emit()

    def is_investigation_in_flight(self, target: str) -> bool:
        """Return whether target is queued or running."""
        return self._normalize_investigation_target(target) in self._in_flight_targets

    def investigate_target(self, target: str) -> bool:
        """Submit target investigation unless it is already queued or running."""
        normalized = self._normalize_investigation_target(target)
        if not normalized or normalized in self._in_flight_targets:
            return False

        signals = InvestigationSignals(self)  # owned by the bridge, see _release
        worker = InvestigationWorker(
            normalized, signals, self._orchestrator_factory or MCPOrchestrator
        )
        signals.stageUpdated.connect(self.investigationStageUpdated)
        signals.reportReady.connect(self._on_investigation_ready)

        self._in_flight_targets.add(normalized)
        self._active_investigations[normalized] = {
            "signals": signals,
            "worker": worker,
        }

        try:
            QThreadPool.globalInstance().start(worker)
        except Exception:
            self._in_flight_targets.discard(normalized)
            self._active_investigations.pop(normalized, None)
            raise

        return True

    @staticmethod
    def _normalize_investigation_target(target: str) -> str:
        """Return the canonical bridge key for an investigation target."""
        return target.strip().lower()

    def _on_investigation_ready(
        self,
        target: str,
        report: ThreatReport | None,
        error: InvestigationError | None,
    ) -> None:
        """Clear target state before notifying UI listeners."""
        normalized = self._normalize_investigation_target(target)
        self._in_flight_targets.discard(normalized)
        self._release(self._active_investigations.pop(normalized, None))
        self.reportReady.emit(target, report, error)
    
    def ask_assistant(self, question: str, alert=None, history=()) -> str:
        """Answer an Assistant question off the UI thread (Milestone 7).

        The bounded alert/log snapshot is built here, on the UI thread, from
        the read-only getters; the worker only gets that copy. Returns the
        request id that ``assistantAnswered`` carries with the answer.
        """
        context = build_assistant_context(
            alert, self.get_all_results(), self.get_triage_map(), history
        )
        request_id = f"ask-{uuid.uuid4().hex[:12]}"
        signals = AssistantSignals(self)  # owned by the bridge, see _release
        worker = AssistantWorker(
            request_id, question, context, signals,
            self._assistant_agent_factory or AssistantAgent,
        )
        signals.answered.connect(self._on_assistant_answered)
        self._active_questions[request_id] = {"signals": signals, "worker": worker}
        try:
            QThreadPool.globalInstance().start(worker)
        except Exception:
            self._active_questions.pop(request_id, None)
            raise
        return request_id

    def _on_assistant_answered(self, request_id: str, answer: AssistantAnswer) -> None:
        self._release(self._active_questions.pop(request_id, None))
        self.assistantAnswered.emit(request_id, answer)

    def check_provider_key(self, provider: str, key: str, model: str | None = None) -> str:
        """Test a provider key off the UI thread (Settings, Milestone 8).

        Makes one real call (see ``mcp.key_check``) only because the user
        asked; the result arrives as ``keyTestFinished(request_id, result)``.
        The key is not stored by the bridge.
        """
        request_id = f"key-{uuid.uuid4().hex[:12]}"
        signals = KeyTestSignals(self)  # owned by the bridge, see _release
        worker = KeyTestWorker(request_id, provider, key, model, signals,
                               self._key_checker or check_key)
        signals.finished.connect(self._on_key_tested)
        self._active_key_tests[request_id] = {"signals": signals, "worker": worker}
        try:
            QThreadPool.globalInstance().start(worker)
        except Exception:
            self._active_key_tests.pop(request_id, None)
            raise
        return request_id

    def _on_key_tested(self, request_id: str, result: KeyTestResult) -> None:
        self._release(self._active_key_tests.pop(request_id, None))
        self.keyTestFinished.emit(request_id, result)

    @staticmethod
    def _release(job) -> None:
        """Free a finished job's signal carrier on the UI thread.

        The carrier is parented to the bridge, so dropping Python
        references (on the UI or the worker thread) never deletes it;
        deleteLater() runs after its last queued signal was delivered.
        Under PySide6 an unparented carrier could be deleted from the
        worker thread while the UI thread still used it (access violation).
        """
        if job:
            job["signals"].deleteLater()

    def _check_permissions(self):
        """Check system permissions on init"""
        import ctypes
        import sys
        
        self._permission_status = {
            "has_permission": False,
            "elevation_required": True,
            "reason": "Administrator rights required",
            "checked_at": datetime.now().isoformat()
        }
        
        # Check if running as admin on Windows
        if sys.platform == 'win32':
            try:
                self._permission_status["has_permission"] = ctypes.windll.shell32.IsUserAnAdmin()
                if self._permission_status["has_permission"]:
                    self._permission_status["reason"] = "Full access"
                    self._permission_status["elevation_required"] = False
            except Exception:
                pass
    
    def get_latest_alerts(self, limit: int = 50) -> List[AnalysisResult]:
        """Get latest analysis results (read-only)"""
        return self._controller.get_results(limit=limit)

    def get_all_results(self) -> List[AnalysisResult]:
        """All stored results (read-only) — for UX-6 pagination/export."""
        getter = getattr(self._controller, "get_all_results", None)
        if callable(getter):
            return getter()
        getter = getattr(self._controller, "get_results", None)
        return getter(limit=1_000_000) if callable(getter) else []
    
    def get_alert_by_id(self, batch_id: str) -> Optional[AnalysisResult]:
        """Get specific result by ID (read-only)"""
        return self._controller.get_result_by_id(batch_id)
    
    def get_stats(self) -> Dict[str, Any]:
        """Get comprehensive controller statistics (read-only)"""
        base_stats = self._controller.get_stats()
        
        # Enhance with additional status info
        enhanced_stats = {
            **base_stats,
            "permission_check": self._permission_status,
            "shutdown_flag": base_stats.get("shutdown_flag", False),
        }
        
        # Check kill switch if available
        killswitch_check = getattr(self._controller, "__dict__", {}).get("killswitch_check")
        if callable(killswitch_check):
            try:
                enhanced_stats["shutdown_flag"] = bool(killswitch_check())
            except Exception:
                pass
        
        return enhanced_stats
    
    def get_kill_switch_status(self) -> Dict[str, Any]:
        """Get kill switch state (read-only)"""
        is_active = False
        reason = "Normal operation"
        
        killswitch_check = getattr(self._controller, "__dict__", {}).get("killswitch_check")
        if callable(killswitch_check):
            try:
                is_active = bool(killswitch_check())
                if is_active:
                    reason = "Kill switch engaged - processing halted"
            except Exception as e:
                reason = f"Check failed: {str(e)}"
        
        return {
            "active": is_active,
            "reason": reason,
            "checked_at": datetime.now().isoformat()
        }
    
    def get_permission_status(self) -> Dict[str, Any]:
        """Get permission check results (read-only)"""
        return self._permission_status

    def submit_feedback(
        self,
        alert_id: str,
        action: str,
        label: Optional[str] = None,
        comment: Optional[str] = None,
    ):
        """Record analyst feedback via the controller (if configured)."""
        handler = getattr(self._controller, "submit_feedback", None)
        if handler is None:
            raise RuntimeError("Feedback store not configured")
        return handler(alert_id, action, label=label, comment=comment)

    def get_feedback_for_alert(self, alert_id: str) -> List[dict]:
        """Get feedback records for an alert ([] when unavailable)."""
        handler = getattr(self._controller, "get_feedback_for_alert", None)
        if handler is None:
            return []
        return handler(alert_id)

    def set_alert_status(
        self,
        alert_id: str,
        status: str,
        actor: str = "analyst-ui",
        note: Optional[str] = None,
    ) -> None:
        """Set triage status on an alert via the controller."""
        handler = getattr(self._controller, "set_alert_status", None)
        if handler is None:
            raise RuntimeError("Triage not available")
        handler(alert_id, status, actor=actor, note=note)

    def get_alert_status(self, alert_id: str) -> str:
        """Triage status for an alert ('New' default)."""
        handler = getattr(self._controller, "get_alert_status", None)
        return handler(alert_id) if handler else "New"

    def get_triage_map(self) -> Dict[str, str]:
        """alert_id -> status for all triaged alerts."""
        handler = getattr(self._controller, "get_triage_map", None)
        return handler() if handler else {}

    def get_drift_status(self) -> Dict[str, Any]:
        """Get drift monitoring status (read-only)."""
        handler = getattr(self._controller, "get_drift_status", None)
        if handler is None:
            return {
                "available": False,
                "level": None,
                "timestamp": None,
                "summary": None,
            }
        return handler()

    def get_provider_statuses(self) -> list:
        """Get local threat-intel provider statuses (no network)."""
        from soc_copilot.mcp.provider_registry import get_provider_statuses
        return get_provider_statuses()

    def check_provider_connectivity(self) -> None:
        """Probe provider connectivity off the UI thread.

        Emits ``providersChecked`` with the resulting status list (or None
        on failure).
        """
        signals = ProviderCheckSignals(self)  # owned by the bridge, see _release
        worker = ProviderCheckWorker(signals)
        signals.providersChecked.connect(self._on_providers_checked)
        # Keep the signal carrier alive until the worker finishes.
        self._provider_check = {"signals": signals, "worker": worker}
        QThreadPool.globalInstance().start(worker)

    def _on_providers_checked(self, result) -> None:
        """Relay the probe result and release the worker."""
        self._release(self._provider_check)
        self._provider_check = None
        self.providersChecked.emit(result)
    
    def clear_logs(self, *, confirmed: bool = False) -> dict:
        """Permanently delete all analysed logs and the alerts in them.

        The one destructive action the UI may take, so it is deliberately
        narrow: the caller must pass ``confirmed=True`` after the analyst
        confirmed, and the controller writes an audit record. Returns
        ``{"logs": n, "alerts": m}`` removed.
        """
        if not confirmed:
            raise PermissionError("clear_logs requires explicit confirmation")
        return self._controller.clear_results(actor="analyst-ui")

    def get_total_alert_count(self) -> int:
        """Get total stored alert count"""
        return self._controller.result_store.count()
    
    def add_file_source(self, filepath: str) -> bool:
        """Add a file for analysis. Process immediately (thread-safe)."""
        try:
            validation = validate_log_file(filepath, must_exist=True)
            if not validation.is_valid:
                return False
            path = validation.sanitized_path or Path(filepath)
            
            # Read and parse file content
            records = self._parse_file(path)
            if records:
                with self._process_lock:
                    self._controller.process_batch(
                        records, source=SOURCE_UPLOAD, source_label=path.name
                    )
                    self._sources_added += 1
                    self._controller.set_sources_count(self._sources_added)
            return True
        except Exception:
            return False
    
    def _parse_file(self, path: Path) -> List[dict]:
        """Parse log file and return records"""
        records = []
        suffix = path.suffix.lower()
        
        if suffix in ('.csv', '.tsv'):
            records = self._parse_csv(path, delimiter="\t" if suffix == ".tsv" else ",")
        elif suffix == '.json':
            records = self._parse_json(path)
        elif suffix == '.jsonl':
            records = self._parse_jsonl(path)
        elif suffix == '.evtx':
            records = self._parse_evtx(path)
        else:
            # Plain text - treat each line as a log
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        records.append({"raw_line": line})
        
        return records
    
    def _parse_csv(self, path: Path, delimiter: str = ",") -> List[dict]:
        """Parse CSV file"""
        import csv
        records = []
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            reader = csv.DictReader(f, delimiter=delimiter)
            for row in reader:
                # Create raw_line from the CSV row
                raw_line = ','.join(f"{k}={v}" for k, v in row.items())
                records.append({"raw_line": raw_line, **row})
        return records

    def _parse_jsonl(self, path: Path) -> List[dict]:
        """Parse JSON Lines file"""
        import json
        records = []
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    raw_line = json.dumps(item)
                    records.append({"raw_line": raw_line, **item})
        return records
    
    def _parse_json(self, path: Path) -> List[dict]:
        """Parse JSON file"""
        import json
        records = []
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            data = json.load(f)
            if isinstance(data, list):
                for item in data:
                    raw_line = json.dumps(item)
                    records.append({"raw_line": raw_line, **item})
            elif isinstance(data, dict):
                raw_line = json.dumps(data)
                records.append({"raw_line": raw_line, **data})
        return records
    
    def _parse_evtx(self, path: Path) -> List[dict]:
        """Parse Windows Event Log (EVTX) file"""
        try:
            from Evtx.Evtx import Evtx
            records = []
            with Evtx(str(path)) as log:
                for record in log.records():
                    xml = record.xml()
                    records.append({"raw_line": xml})
            return records
        except Exception:
            return []
    
    def start_ingestion(self):
        """Placeholder for ingestion start (files are processed immediately)"""
        pass

