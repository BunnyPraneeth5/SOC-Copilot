"""Per-user folder for SOC Copilot settings (and, later, data).

``user_dir()`` is ``%LOCALAPPDATA%\\SOC Copilot`` on Windows,
``~/Library/Application Support/SOC Copilot`` on macOS and
``$XDG_DATA_HOME/soc-copilot`` (default ``~/.local/share/soc-copilot``)
elsewhere. ``SOC_COPILOT_DATA_DIR`` overrides it (tests, portable setups).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

DATA_DIR_ENV = "SOC_COPILOT_DATA_DIR"


def user_dir(create: bool = True) -> Path:
    """The current user's SOC Copilot folder."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        path = Path(override).expanduser()
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / "SOC Copilot"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "SOC Copilot"
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / "soc-copilot"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path
