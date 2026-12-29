"""System log integration for SOC Copilot

CRITICAL DESIGN PRINCIPLE:
SOC Copilot NEVER reads OS logs directly.
External exporters write to files; SOC Copilot reads files.

This follows industry-standard decoupled architecture:
OS Logs → External Exporter → Files → SOC Copilot
"""

from pathlib import Path
from typing import Optional, Callable
import yaml

from soc_copilot.phase4.ingestion import IngestionController
from soc_copilot.phase4.ingestion.system_log_reader import SystemLogReader, PermissionCheckResult


class SystemLogConfig:
    """System log configuration"""
    
    def __init__(self, config_path: str = "config/ingestion/system_logs.yaml"):
        self.config_path = Path(config_path)
        self._config = self._load_config()
    
    def _load_config(self) -> dict:
        """Load configuration"""
        if not self.config_path.exists():
            return self._default_config()
        
        try:
            # Defaults fill missing keys: a file with only "enabled: true"
            # used to start the analysis with no log files to read
            with open(self.config_path, encoding="utf-8") as f:
                return {**self._default_config(), **(yaml.safe_load(f) or {})}
        except Exception:
            return self._default_config()
    
    def _default_config(self) -> dict:
        """Default configuration"""
        return {
            "enabled": False,
            "export_interval": 5,
            "log_types": ["windows_security", "windows_system"],
            "file_paths": {
                "windows_security": "logs/system/windows_security.log",
                "windows_system": "logs/system/windows_system.log"
            },
            "max_batch_size": 100,
            "batch_interval": 5.0,
            "enforce_killswitch": True
        }
    
    @property
    def enabled(self) -> bool:
        return self._config.get("enabled", False)
    
    @property
    def file_paths(self) -> dict:
        return self._config.get("file_paths", {})
    
    @property
    def batch_interval(self) -> float:
        return self._config.get("batch_interval", 5.0)
    
    @property
    def enforce_killswitch(self) -> bool:
        return self._config.get("enforce_killswitch", True)
    
    def to_dict(self) -> dict:
        return self._config.copy()


class SystemLogIntegration:
    """System log integration controller
    
    Manages ingestion of system logs exported by external tools.
    DOES NOT access OS logs directly.
    """
    
    def __init__(self, config_path: str = "config/ingestion/system_logs.yaml",
                 killswitch_check: Optional[Callable[[], bool]] = None,
                 base_dir: Optional[Path] = None):
        self.config = SystemLogConfig(config_path)
        # Relative file_paths resolve against this folder (the data folder);
        # None keeps them relative to the working directory (CLI)
        self.base_dir = base_dir
        self.killswitch_check = killswitch_check
        self._controller: Optional[IngestionController] = None
        self._log_reader = SystemLogReader()
        self._permission_check: Optional[PermissionCheckResult] = None
    
    def initialize(self, batch_callback: Callable):
        """Initialize ingestion controller"""
        if not self.config.enabled:
            return
        
        # Check system log permissions explicitly
        self._permission_check = self._log_reader.validate_system_log_access()
        
        # Create controller with killswitch enforcement
        self._controller = IngestionController(
            batch_interval=self.config.batch_interval,
            killswitch_check=self._get_killswitch_check()
        )
        
        # Register file sources
        for log_type, filepath in self.config.file_paths.items():
            file_path = Path(filepath)
            if self.base_dir is not None and not file_path.is_absolute():
                file_path = Path(self.base_dir) / file_path  # data folder
            if file_path.exists():
                self._controller.add_file_source(str(file_path))
        
        # Set batch callback
        self._controller.set_batch_callback(batch_callback)
    
    def start(self):
        """Start system log ingestion"""
        if not self.config.enabled:
            raise RuntimeError("System log ingestion is disabled in config")
        
        if not self._controller:
            raise RuntimeError("Controller not initialized. Call initialize() first.")
        
        # Check killswitch before starting
        if self._check_killswitch():
            raise RuntimeError("Cannot start: governance kill switch is enabled")
        
        self._controller.start()
    
    def stop(self):
        """Stop system log ingestion"""
        if self._controller:
            self._controller.stop()
    
    def is_running(self) -> bool:
        """Check if ingestion is running"""
        if not self._controller:
            return False
        return self._controller.is_running()
    
    def get_status(self) -> dict:
        """Get system log ingestion status"""
        status = {
            "enabled": self.config.enabled,
            "running": self.is_running(),
            "killswitch_active": self._check_killswitch(),
            "registered_sources": list(self.config.file_paths.keys()),
            "os_type": self._log_reader.os_type,
            "permission_check": None
        }
        
        # Add permission check results
        if self._permission_check:
            status["permission_check"] = {
                "has_permission": self._permission_check.has_permission,
                "error_message": self._permission_check.error_message,
                "requires_elevation": self._permission_check.requires_elevation
            }
        
        if self._controller:
            status.update(self._controller.get_stats())
        
        return status
    
    def _get_killswitch_check(self) -> Optional[Callable[[], bool]]:
        """Get killswitch check function"""
        if not self.config.enforce_killswitch:
            return None
        return self.killswitch_check
    
    def _check_killswitch(self) -> bool:
        """Check if killswitch is active"""
        if self.killswitch_check:
            return self.killswitch_check()
        return False
