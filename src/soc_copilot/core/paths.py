"""Where SOC Copilot keeps its settings and the data it writes.

``user_dir()`` is the current user's folder: ``%LOCALAPPDATA%\\SOC Copilot``
on Windows, ``~/Library/Application Support/SOC Copilot`` on macOS and
``$XDG_DATA_HOME/soc-copilot`` (default ``~/.local/share/soc-copilot``)
elsewhere. Provider settings always live there.

``data_root()`` is where the app writes alerts, logs, feedback, drift,
governance, the investigation cache, the ``.kill`` file and the system-log
on/off choice (same sub-folders as a source checkout: ``data/``, ``logs/``,
``.cache/``, ``config/ingestion/``):

- the executable: ``user_dir()`` (the program folder may be read-only);
- a source checkout: the project folder, as before;
- ``SOC_COPILOT_DATA_DIR`` overrides both (tests, portable setups).

Read-only files (trained models, default config, exporter scripts) stay
with the program.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

DATA_DIR_ENV = "SOC_COPILOT_DATA_DIR"


def is_frozen() -> bool:
    """True when running as the PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


def _source_checkout() -> Path | None:
    repo = Path(__file__).resolve().parents[3]  # core -> soc_copilot -> src -> repo
    return repo if (repo / "pyproject.toml").is_file() and (repo / "src").is_dir() else None


def program_root() -> Path:
    """Folder of the read-only files shipped with the app (config, models,
    exporter scripts): the unpacked bundle for the executable, else the
    project folder. The bundle has no ``src`` folder, so counting parent
    folders from a module gives the wrong place there."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[3]


def data_root(create: bool = True) -> Path:
    """Folder for everything the app writes (see the module docstring)."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        path = Path(override).expanduser()
    elif is_frozen() or _source_checkout() is None:
        path = user_dir(create=False)
    else:
        path = _source_checkout()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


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
