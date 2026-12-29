"""Restart the app with administrator rights (Windows UAC prompt).

Reading the Windows event logs needs them. Used by the launcher at startup
and by the "Run as Admin" button in the main window.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from soc_copilot.core.paths import is_frozen


def elevation_command(argv: list[str] | None = None, frozen: bool | None = None) -> tuple[str, str]:
    """Program and parameter string that re-run this app elevated.

    From source: ``python.exe "launch_ui.py" args``. The executable is
    the program itself, so only the arguments are passed (passing its own
    path as the first argument was a bug inherited from the source run).
    """
    argv = list(sys.argv if argv is None else argv)
    frozen = is_frozen() if frozen is None else frozen
    args = argv[1:]
    if not frozen:
        args = [os.path.abspath(argv[0]), *args]
    return sys.executable, subprocess.list2cmdline(args)


def start_elevated_copy() -> bool:
    """Show the UAC prompt and start an elevated copy of the app.

    True when the copy started: the caller should then close this one.
    ``ShellExecuteW`` reports a declined prompt through its return value
    (<= 32), not an exception.
    """
    if sys.platform != "win32":
        print("On Linux/macOS, re-run with: sudo python launch_ui.py")
        return False
    try:
        program, params = elevation_command()
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", program, params, None, 1)
    except Exception as e:  # noqa: BLE001 - never take the running app down
        print(f"Elevation failed: {e}")
        return False
    if result <= 32:
        print(f"Elevation declined or failed (code {result}).")
        return False
    return True
