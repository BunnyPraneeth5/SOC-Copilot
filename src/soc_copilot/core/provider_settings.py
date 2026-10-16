"""Provider settings saved in the app (Milestone 8, part A).

Non-secret settings — online enrichment on/off, the AI provider and its
models — are kept in ``provider_settings.json`` in the per-user folder
(``core.paths.user_dir()``), shared by the desktop app and the CLI. API keys
are not stored here; see ``security.api_keys``.

The file uses the same names as ``.env`` and overrides them:
``apply_settings()`` copies the saved values into ``os.environ`` at startup,
and ``save_setting()`` applies a change immediately (the code reads these
variables at call time). Removing a setting (value ``None``) restores the
``.env`` value. A missing or damaged file is treated as empty.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, MutableMapping

from soc_copilot.core.paths import user_dir

SETTINGS_FILE = "provider_settings.json"
ENRICHMENT = "SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT"
AI_PROVIDER = "REPORT_LLM_PROVIDER"
AI_PROVIDERS = ("nvidia_nim", "openrouter")


def _model_name(value) -> str:
    # Fallback models may be "" (disables the fallback)
    if not isinstance(value, str) or len(value) > 200 or any(c in value for c in "\r\n"):
        raise ValueError("Model names are single-line text.")
    return value.strip()


def _provider(value) -> str:
    value = str(value).strip().lower()
    if value not in AI_PROVIDERS:
        raise ValueError(f"AI provider must be one of {', '.join(AI_PROVIDERS)}.")
    return value


def _flag(value) -> str:
    if not isinstance(value, bool):
        raise ValueError("Online enrichment is on or off.")
    return "true" if value else "false"


# Setting (= environment variable) -> converts a saved value to the env text
SETTINGS: dict[str, Callable[[object], str]] = {
    ENRICHMENT: _flag,
    AI_PROVIDER: _provider,
    "NVIDIA_NIM_MODEL": _model_name,
    "NVIDIA_NIM_FALLBACK_MODEL": _model_name,
    "OPENROUTER_MODEL": _model_name,
    "OPENROUTER_FALLBACK_MODEL": _model_name,
}

# Environment values before saved settings replaced them
_env_originals: dict[str, str | None] = {}


def settings_path() -> Path:
    return user_dir() / SETTINGS_FILE


def load_settings(path: Path | None = None) -> dict:
    """Saved settings that are known and valid; {} if the file is missing
    or damaged (never raises)."""
    path = path or settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    valid = {}
    for name, value in data.items():
        if name in SETTINGS:
            try:
                SETTINGS[name](value)
            except ValueError:
                continue
            valid[name] = value
    return valid


def _write(settings: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)  # never leaves a half-written file


def save_setting(name: str, value, environ: MutableMapping[str, str] | None = None,
                 path: Path | None = None) -> None:
    """Save one setting and apply it now; ``None`` removes it (the .env
    value applies again)."""
    if name not in SETTINGS:
        raise ValueError(f"Unknown setting: {name}")
    env = os.environ if environ is None else environ
    path = path or settings_path()
    settings = load_settings(path)
    if value is None:
        if name in settings:
            del settings[name]
            _write(settings, path)
        original = _env_originals.pop(name, env.get(name))
        if original is None:
            env.pop(name, None)
        else:
            env[name] = original
        return
    text = SETTINGS[name](value)
    settings[name] = text if isinstance(value, str) else value  # normalized
    _write(settings, path)
    _env_originals.setdefault(name, env.get(name))
    env[name] = text


def apply_settings(environ: MutableMapping[str, str] | None = None,
                   path: Path | None = None) -> list[str]:
    """Copy saved settings into the environment (once, after .env).
    Returns the names applied."""
    env = os.environ if environ is None else environ
    applied = []
    for name, value in load_settings(path).items():
        _env_originals.setdefault(name, env.get(name))
        env[name] = SETTINGS[name](value)
        applied.append(name)
    return applied


def load_saved_settings() -> list[str]:
    """``apply_settings()`` for program startup: never raises."""
    try:
        return apply_settings()
    except Exception:
        return []
