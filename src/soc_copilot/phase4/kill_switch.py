"""Kill switch for emergency shutdown"""

from pathlib import Path
from typing import Optional


class KillSwitch:
    """Emergency kill switch for SOC Copilot"""
    
    def __init__(self, project_root: Optional[Path] = None):
        if project_root is None:
            # Same place for the app and the CLI (core.paths.data_root)
            from soc_copilot.core.paths import data_root
            project_root = data_root()
        self.kill_file = Path(project_root) / ".kill"
    
    def is_active(self) -> bool:
        """Check if kill switch is active"""
        return self.kill_file.exists()
    
    def activate(self) -> None:
        """Activate kill switch"""
        self.kill_file.touch()
    
    def deactivate(self) -> None:
        """Deactivate kill switch"""
        if self.kill_file.exists():
            self.kill_file.unlink()
