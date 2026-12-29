"""SOC Copilot UI Launcher"""

import sys
import os
import ctypes
import subprocess
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent

sys.path.insert(0, str(project_root / "src"))
sys.path.insert(0, str(project_root))


def bundled_models_dir(project_root: Path) -> Path:
    """The trained models shipped with the program (read-only)."""
    return project_root / "data" / "models"


def check_required_permissions(data_dir: Path) -> bool:
    """Check write access to the data folder (core.paths.data_root) before startup"""
    required_dirs = [
        data_dir / "data",
        data_dir / "logs"
    ]
    
    for dir_path in required_dirs:
        try:
            # Create if doesn't exist
            dir_path.mkdir(parents=True, exist_ok=True)
            
            # Test write access
            test_file = dir_path / ".write_test"
            test_file.write_text("test")
            test_file.unlink()
        except (OSError, PermissionError) as e:
            print(f"Error: No write access to {dir_path}")
            print(f"Details: {e}")
            print("\nRemediation:")
            if sys.platform == "win32":
                print("  - Run as Administrator, or")
                print("  - Change directory permissions")
            else:
                print(f"  - Run: chmod -R u+w {dir_path}")
            return False
    
    return True


def check_optional_permissions(project_root: Path) -> dict:
    """Check optional system log permissions"""
    result = {"has_system_log_access": False, "message": None}
    
    try:
        from soc_copilot.phase4.ingestion.system_log_reader import SystemLogReader
        
        reader = SystemLogReader()
        perm_check = reader.validate_system_log_access()
        
        result["has_system_log_access"] = perm_check.has_permission
        
        if not perm_check.has_permission:
            result["message"] = perm_check.error_message
            if perm_check.requires_elevation:
                print("\nNote: System log access limited")
                print(f"Reason: {perm_check.error_message}")
                print("Impact: System log ingestion unavailable (file-based ingestion still works)")
    except Exception:
        pass  # Optional check, don't fail
    
    return result


def stop_background_work(background: dict) -> None:
    """Stop live system-log analysis, then the log exporters (app exit).

    The collector analyses batches on daemon threads. Left running, they
    were still predicting while Python shut down: scikit-learn printed
    hundreds of warnings and the interpreter aborted on a locked stderr.
    ``background`` holds "integration" and "exporters"; entries are
    removed as they are stopped, so a second call does nothing.
    """
    integration = background.pop("integration", None)
    if integration is not None:
        try:
            integration.stop()
        except Exception:
            pass
    for proc in background.pop("exporters", None) or []:
        try:
            proc.terminate()
        except Exception:
            pass


def main():
    """Launch SOC Copilot UI with robust error handling and graceful degradation"""
    # Background work stopped on exit: live analysis + exporter processes
    exporter_processes = []
    background = {"integration": None, "exporters": exporter_processes}
    
    try:
        # Check if we're in the right directory (the executable bundles the
        # package instead of a src/ folder)
        project_root = Path(__file__).parent
        from soc_copilot.core.paths import data_root, is_frozen
        if not is_frozen() and not (project_root / "src" / "soc_copilot").exists():
            print("Error: SOC Copilot source code not found.")
            print(f"Expected: {project_root / 'src' / 'soc_copilot'}")
            print("Please run from the SOC Copilot project directory.")
            sys.exit(1)
        
        # Everything the app writes: the project folder from source, the
        # user's folder (%LOCALAPPDATA%\SOC Copilot) for the executable
        data_dir = data_root()

        # Check kill switch
        from soc_copilot.phase4.kill_switch import KillSwitch
        kill_switch = KillSwitch(data_dir)
        if kill_switch.is_active():
            print("Kill switch is active. Application disabled.")
            print(f"Remove {kill_switch.kill_file} to re-enable.")
            sys.exit(1)
        
        # Check required permissions
        if not check_required_permissions(data_dir):
            print("\nCannot start: Required permissions missing.")
            print("Run 'python setup_project.py' to fix permissions.")
            sys.exit(1)
        
        # Check optional permissions (non-blocking)
        optional_perms = check_optional_permissions(project_root)
        
        # If running as admin and enabled in config, start system log
        # exporters (nothing reads their output when ingestion is off)
        system_logs_on = system_log_ingestion_enabled(project_root, data_dir)
        if optional_perms.get("has_system_log_access"):
            if system_logs_on:
                exporter_processes = start_system_log_exporters(project_root, data_dir)
                background["exporters"] = exporter_processes
                if exporter_processes:
                    print(f"Started {len(exporter_processes)} system log exporter(s).")
            else:
                print("System log ingestion disabled in config: exporters not started.")
        
        # Import PySide6 with helpful error message
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
        except ImportError as e:
            print("Error: PySide6 not installed or not working.")
            print(f"Details: {e}")
            print("\nInstallation steps:")
            print("1. pip install PySide6-Essentials")
            print("2. Or run: python setup_project.py")
            sys.exit(1)
        
        # Import SOC Copilot modules
        try:
            from soc_copilot.phase4.controller import AppController
            from soc_copilot.phase4.ui import MainWindow
            from soc_copilot.phase4.ui.splash_screen import create_splash
        except ImportError as e:
            print("Error: SOC Copilot modules not found.")
            print(f"Details: {e}")
            print("\nTry:")
            print("1. python setup_project.py")
            print("2. pip install -e .")
            sys.exit(1)
        
        # Check and prepare models directory
        models_dir = bundled_models_dir(project_root)
        models_available = False
        
        if not models_dir.exists():
            print(f"Warning: Models directory not found: {models_dir}")
            models_dir.mkdir(parents=True, exist_ok=True)
            print("Created models directory.")
        else:
            # Check for required model files
            required_models = [
                "isolation_forest_v1.joblib",
                "random_forest_v1.joblib",
                "feature_order.json",
                "label_map.json"
            ]
            
            missing_models = []
            for model_file in required_models:
                if not (models_dir / model_file).exists():
                    missing_models.append(model_file)
            
            if missing_models:
                print("Warning: Missing trained models:")
                for model in missing_models:
                    print(f"  - {model}")
                print("\nTo train models: python scripts/train_models.py")
                print("UI will launch but analysis will be limited.")
            else:
                models_available = True
                print("All required models found.")
        
        # Phase-2/3 subsystems (drift, feedback, audit) — each optional;
        # a failure must not prevent the app from launching.
        drift_monitor = None
        try:
            from soc_copilot.phase2.drift.monitor import DriftMonitor
            drift_monitor = DriftMonitor(data_dir / "data" / "drift" / "drift.db")
            drift_monitor.initialize()
        except Exception as e:
            print(f"Warning: Drift monitor unavailable: {e}")

        feedback_store = None
        try:
            from soc_copilot.phase2.feedback.store import FeedbackStore
            feedback_store = FeedbackStore(data_dir / "data" / "feedback" / "feedback.db")
            feedback_store.initialize()
        except Exception as e:
            print(f"Warning: Feedback store unavailable: {e}")

        audit_logger = None
        try:
            from soc_copilot.phase3.governance import AuditLogger
            gov_dir = data_dir / "data" / "governance"
            gov_dir.mkdir(parents=True, exist_ok=True)
            audit_logger = AuditLogger(str(gov_dir / "governance.db"))
        except Exception as e:
            print(f"Warning: Audit logger unavailable: {e}")

        # Initialize controller with error handling
        controller = AppController(
            str(models_dir),
            killswitch_check=kill_switch.is_active,
            results_db=data_dir / "data" / "alerts" / "results.db",
            drift_monitor=drift_monitor,
            feedback_store=feedback_store,
            audit_logger=audit_logger,
        )
        
        try:
            controller.initialize()
            print("Pipeline initialized successfully.")
        except Exception as e:
            print(f"Warning: Could not initialize pipeline: {e}")
            if models_available:
                print("This is unexpected. Check logs for details.")
            else:
                print("This is expected without trained models.")
            print("UI will launch but analysis will not be available.")
        
        # Start system log ingestion if running as admin
        system_log_integration = None
        if optional_perms.get("has_system_log_access"):
            if system_logs_on:
                system_log_integration = start_system_log_ingestion(
                    controller, kill_switch, project_root, data_dir
                )
                background["integration"] = system_log_integration
            else:
                print("  System log ingestion: off (config/ingestion/system_logs.yaml)")
        
        # Create and configure QApplication. Unhandled callback errors are
        # logged instead of letting PyQt abort the process.
        from soc_copilot.main import install_excepthook
        from soc_copilot.core.logging import get_logger
        install_excepthook(get_logger("soc_copilot.ui"))
        app = QApplication(sys.argv)
        # Stop live analysis while Python is still fully running
        app.aboutToQuit.connect(lambda: stop_background_work(background))

        # Apply central theme (persisted preference, dark default)
        from soc_copilot.phase4.ui.theme import ThemeManager
        ThemeManager.instance().load_preferences()
        ThemeManager.instance().apply(app)

        # Set application properties
        app.setApplicationName("SOC Copilot")
        from soc_copilot import __version__
        app.setApplicationVersion(__version__)
        app.setOrganizationName("SOC Copilot Team")
        
        # Handle high DPI displays
        try:
            app.setAttribute(app.ApplicationAttribute.AA_EnableHighDpiScaling, True)
            app.setAttribute(app.ApplicationAttribute.AA_UseHighDpiPixmaps, True)
        except AttributeError:
            pass  # Older Qt versions
        
        # Show splash screen
        splash = create_splash()
        splash.show_message("Loading models...")
        
        # Create main window
        try:
            splash.show_message("Initializing UI...")
            window = MainWindow(controller)
            window.show()
            
            # Close splash screen
            splash.finish(window)
            
            # Show status message
            if models_available:
                print("SOC Copilot UI launched successfully with full functionality.")
            else:
                print("SOC Copilot UI launched with limited functionality.")
                print("Train models to enable threat detection.")
            
            # Start event loop
            sys.exit(app.exec())
            
        except Exception as e:
            print(f"Error creating main window: {e}")
            # Show error dialog if possible
            try:
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Icon.Critical)
                msg.setWindowTitle("SOC Copilot Error")
                msg.setText(f"Failed to create main window:\n{str(e)}")
                msg.setInformativeText("Check console output for details.")
                msg.exec()
            except Exception:
                pass
            sys.exit(1)
        
    except KeyboardInterrupt:
        print("\nShutdown requested by user.")
    except Exception as e:
        print(f"Unexpected error launching SOC Copilot: {e}")
        print("\nTroubleshooting steps:")
        print("1. Check installation: python check_requirements.py")
        print("2. Reinstall: python setup_project.py")
        print("3. Check logs in logs/ directory")
        sys.exit(1)
    finally:
        # Cleanup if the app ended before aboutToQuit (no-op otherwise)
        stop_background_work(background)


def is_admin() -> bool:
    """Check if running with administrator privileges."""
    if sys.platform != "win32":
        return os.geteuid() == 0
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def elevation_command(argv: list[str] | None = None, frozen: bool | None = None) -> tuple[str, str]:
    """Program and parameter string that re-run this app elevated.

    From source: ``python.exe "launch_ui.py" args``. The executable is
    the program itself, so only the arguments are passed (passing its own
    path as the first argument was a bug inherited from the source run).
    """
    from soc_copilot.core.paths import is_frozen

    argv = list(sys.argv if argv is None else argv)
    frozen = is_frozen() if frozen is None else frozen
    args = argv[1:]
    if not frozen:
        args = [os.path.abspath(argv[0]), *args]
    return sys.executable, subprocess.list2cmdline(args)


def should_request_elevation(project_root: Path, data_dir: Path | None = None) -> bool:
    """Ask for admin rights only when they are needed: on Windows, not
    already elevated, and system-log ingestion switched on. Before, every
    start showed a UAC prompt even with system logs off."""
    if sys.platform != "win32" or is_admin():
        return False
    return system_log_ingestion_enabled(project_root, data_dir)


def request_admin_elevation() -> bool:
    """Re-launch the app with UAC elevation (Windows).

    If the user accepts, the elevated copy starts and this process exits.
    Returns False when elevation was declined or failed, so the caller can
    carry on without system log access. ``ShellExecuteW`` reports a
    declined prompt through its return value (<= 32), not an exception;
    this process used to exit regardless, closing the app.
    """
    if sys.platform != "win32":
        print("On Linux/macOS, re-run with: sudo python launch_ui.py")
        return False

    print("\nRequesting administrator privileges for system log access...")
    try:
        program, params = elevation_command()
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", program, params, None, 1)
    except Exception as e:
        print(f"Elevation failed: {e}")
        return False
    if result <= 32:
        print(f"Elevation declined or failed (code {result}).")
        return False
    sys.exit(0)  # The elevated copy runs the app


def redirect_output_when_windowed(data_dir: Path | None, log_path: Path | None = None) -> Path | None:
    """The executable has no console (sys.stdout is None): write the
    launcher's messages to ``log_path`` (default logs/launcher.log in the
    data folder) so a failed start leaves a trace. Returns the log path, or
    None when there is a console.

    structlog keeps the ``sys.stdout`` it saw when it was imported, which
    is None in the executable; its loggers then crashed while loading the
    models ("cannot create weak reference to 'NoneType' object"). It is
    pointed at the new stream here.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return None
    log_path = Path(log_path) if log_path else Path(data_dir) / "logs" / "launcher.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(log_path, "w", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
        log_path = None
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    try:
        import structlog
        structlog.configure(logger_factory=structlog.PrintLoggerFactory(file=sys.stdout))
    except Exception:
        pass
    return log_path


EXPORTER_SCRIPTS = (
    ("Security", Path("scripts") / "exporters" / "export_windows_security.ps1"),
    ("System", Path("scripts") / "exporters" / "export_windows_system.ps1"),
)


def run_self_test(project_root: Path, report_path: Path) -> int:
    """Check a build without showing the UI (``--self-test REPORT.json``).

    Runs the parts that break when files or hidden imports are missing from
    the executable: bundled files, model hashes, the credential store, the
    pipeline with the real models and the main window (offscreen). Writes a
    JSON report and returns 0 when every check passed. Uses a temporary
    folder for the alert database; nothing is written to the user's data.
    """
    import json
    import tempfile
    import traceback

    checks: dict[str, dict] = {}

    def check(name, fn):
        try:
            detail = fn()
            checks[name] = {"ok": True, "detail": "" if detail is None else str(detail)}
        except Exception as e:
            checks[name] = {
                "ok": False,
                "detail": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc(limit=5),
            }

    def paths():
        from soc_copilot.core.paths import data_root, is_frozen

        return f"frozen={is_frozen()} data_root={data_root(create=False)}"

    def exporters():
        missing = [str(p) for _, p in EXPORTER_SCRIPTS if not (project_root / p).is_file()]
        if missing:
            raise FileNotFoundError(", ".join(missing))

    def config():
        path = system_log_config_path(project_root)
        if not Path(path).is_file():
            raise FileNotFoundError(path)
        return path

    models_dir = bundled_models_dir(project_root)

    def models():
        from soc_copilot.security.model_integrity import verify_models

        result = verify_models(models_dir, strict=True)
        if not result.is_valid:
            raise RuntimeError(
                result.error or f"failed={result.failed_files} missing={result.missing_files}"
            )
        return f"{len(result.verified_files)} files verified"

    def credential_store():
        import keyring

        from soc_copilot.security.api_keys import store_available

        backend = type(keyring.get_keyring()).__module__
        if not store_available():
            raise RuntimeError(f"no usable credential store ({backend})")
        return backend

    state: dict = {}
    tmp = tempfile.TemporaryDirectory(prefix="soc_copilot_selftest_")

    def pipeline():
        from soc_copilot.phase4.controller import AppController

        controller = AppController(str(models_dir), results_db=Path(tmp.name) / "results.db")
        controller.initialize()
        state["controller"] = controller

    def ui():
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        from soc_copilot.phase4.ui import MainWindow
        from soc_copilot.phase4.ui.theme import ThemeManager

        app = QApplication.instance() or QApplication(sys.argv[:1])
        ThemeManager.instance().apply(app)
        if "controller" not in state:
            raise RuntimeError("skipped: pipeline check failed")
        window = MainWindow(state["controller"])
        window.show()
        app.processEvents()
        window.close()
        app.processEvents()

    for name, fn in [
        ("paths", paths),
        ("exporter_scripts", exporters),
        ("system_log_config", config),
        ("models", models),
        ("credential_store", credential_store),
        ("pipeline", pipeline),
        ("main_window", ui),
    ]:
        check(name, fn)

    ok = all(c["ok"] for c in checks.values())
    report = {"ok": ok, "checks": checks}
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    try:
        tmp.cleanup()
    except OSError:
        pass  # SQLite may still hold the file on Windows; it is a temp folder
    return 0 if ok else 1


def start_system_log_exporters(project_root: Path, data_dir: Path | None = None) -> list:
    """Start PowerShell exporter scripts as hidden background processes.
    
    These export Windows Security and System event logs to files
    that SOC Copilot can then ingest.
    
    Returns:
        List of subprocess.Popen objects for cleanup
    """
    processes = []
    exporters = [(name, project_root / path) for name, path in EXPORTER_SCRIPTS]
    
    # Ensure output directory exists (in the data folder; the scripts are
    # given the full path because their default is relative to the cwd)
    log_dir = Path(data_dir or project_root) / "logs" / "system"
    log_dir.mkdir(parents=True, exist_ok=True)
    
    for name, script_path in exporters:
        if not script_path.exists():
            print(f"Warning: Exporter script not found: {script_path}")
            continue
        
        try:
            # Create empty log file so the tailer can start watching it
            if name == "Security":
                log_file = log_dir / "windows_security.log"
            else:
                log_file = log_dir / "windows_system.log"
            log_file.touch(exist_ok=True)
            
            # Launch PowerShell exporter as a hidden background process
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-ExecutionPolicy", "Bypass",
                    "-WindowStyle", "Hidden",
                    "-File", str(script_path),
                    "-OutputFile", str(log_file),
                ],
                cwd=str(project_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            processes.append(proc)
            print(f"  ▶ Windows {name} log exporter started (PID {proc.pid})")
        except Exception as e:
            print(f"  ✗ Failed to start {name} exporter: {e}")
    
    return processes


def system_log_config_path(project_root: Path, data_dir: Path | None = None) -> Path:
    """config/ingestion/system_logs.yaml in use: the user's saved copy in
    the data folder if any, else the bundled default."""
    from soc_copilot.phase4.config import ConfigManager
    return ConfigManager(project_root, data_dir).effective_config_path


def system_log_ingestion_enabled(project_root: Path, data_dir: Path | None = None) -> bool:
    """Whether config/ingestion/system_logs.yaml enables system log ingestion.

    Uses the same config reader as SystemLogIntegration; a missing or
    unreadable file means disabled.
    """
    try:
        from soc_copilot.phase4.ingestion.system_logs import SystemLogConfig
        config_path = system_log_config_path(project_root, data_dir)
        return bool(SystemLogConfig(str(config_path)).enabled)
    except Exception:
        return False


def start_system_log_ingestion(controller, kill_switch, project_root: Path,
                               data_dir: Path | None = None):
    """Wire SystemLogIntegration to the controller for live system log analysis.
    
    Args:
        controller: AppController instance
        kill_switch: KillSwitch instance
        project_root: Project root path
        
    Returns:
        SystemLogIntegration instance (or None if failed)
    """
    try:
        from soc_copilot.phase4.ingestion.system_logs import SystemLogIntegration
        
        config_path = str(system_log_config_path(project_root, data_dir))
        integration = SystemLogIntegration(
            config_path=config_path,
            killswitch_check=kill_switch.is_active,
            base_dir=data_dir or project_root,
        )
        from soc_copilot.phase4.controller.schemas import SOURCE_SYSTEM_LOGS

        def process_system_batch(records):
            return controller.process_batch(records, source=SOURCE_SYSTEM_LOGS,
                                            source_label="Windows event logs")

        integration.initialize(process_system_batch)
        integration.start()
        
        print("  ▶ System log ingestion started — analyzing live Windows events")
        return integration
    except Exception as e:
        print(f"  ✗ System log ingestion failed: {e}")
        return None


if __name__ == "__main__":
    # Load environment variables from .env (startup only, not on import);
    # keys and provider settings saved in the app override .env
    # (.env here, then the user folder's .env; see core.environment)
    from soc_copilot.core.environment import load_environment
    from soc_copilot.core.paths import data_root

    # Build check: python scripts/build_exe.py runs the exe with this flag
    if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
        redirect_output_when_windowed(None, Path(sys.argv[2]).with_suffix(".log"))
        load_environment(project_root / ".env")
        sys.exit(run_self_test(project_root, Path(sys.argv[2])))

    # The executable has no console: keep the launcher's messages in a log
    redirect_output_when_windowed(data_root())
    load_environment(project_root / ".env")

    # Windows Event Logs need admin rights: ask only when system-log
    # ingestion is on (Settings toggle, takes effect after a restart)
    if should_request_elevation(project_root, data_root()):
        print("SOC Copilot needs administrator rights to read Windows Event Logs.")
        request_admin_elevation()
        # Still here: elevation was declined — continue without system logs
        print("Continuing without system log access (file-based analysis still works).\n")
    main()
