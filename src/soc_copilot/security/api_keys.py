"""Provider API keys in the operating system's credential store.

On Windows this is Credential Manager (encrypted per Windows user), via the
``keyring`` package. Keys saved here override the same variables from
``.env``: ``apply_saved_keys()`` copies them into ``os.environ`` at startup,
and the agents read ``os.environ`` at call time, so a saved or removed key
takes effect without a restart.

Key values are never logged or included in exception messages; show them
with ``mask()``.
"""

from __future__ import annotations

import os
from typing import MutableMapping

import keyring
from keyring.errors import KeyringError

SERVICE = "SOC Copilot"

# Every key the providers read (see mcp/reputation_agent.py, shodan_agent.py,
# report_agent.py). Only these names can be stored.
PROVIDER_KEYS = (
    "ABUSEIPDB_API_KEY",
    "VIRUSTOTAL_API_KEY",
    "SHODAN_API_KEY",
    "NVIDIA_API_KEY",
    "OPENROUTER_API_KEY",
)

SOURCE_SAVED = "saved"  # in the credential store
SOURCE_ENV = "env"      # only from .env / the environment

# Values the environment had before saved keys replaced them, so removing a
# saved key falls back to the .env value instead of to nothing.
_env_originals: dict[str, str | None] = {}


class SecretStoreError(RuntimeError):
    """The credential store is missing or refused the operation."""


def _check_name(name: str) -> None:
    if name not in PROVIDER_KEYS:
        raise ValueError(f"Unknown provider key: {name}")


def store_available() -> bool:
    """True when a usable credential store exists (Credential Manager)."""
    try:
        return keyring.get_keyring().priority > 0
    except Exception:
        return False


def get_saved_key(name: str) -> str | None:
    """The saved key, or None when nothing is saved or the store is unusable."""
    _check_name(name)
    if not store_available():
        return None
    try:
        return keyring.get_password(SERVICE, name) or None
    except KeyringError:
        return None


def save_key(name: str, value: str,
             environ: MutableMapping[str, str] | None = None) -> None:
    """Store a key and use it immediately (no restart)."""
    _check_name(name)
    value = (value or "").strip()
    if not value:
        raise ValueError("The key is empty.")
    if not store_available():
        raise SecretStoreError("No secure credential store is available on this system.")
    env = os.environ if environ is None else environ
    try:
        keyring.set_password(SERVICE, name, value)
    except KeyringError as exc:
        raise SecretStoreError(
            f"Could not save {name} in the credential store ({type(exc).__name__})."
        ) from None
    _env_originals.setdefault(name, env.get(name))
    env[name] = value


def remove_key(name: str, environ: MutableMapping[str, str] | None = None) -> bool:
    """Delete a saved key; the .env value (if any) applies again.

    Returns False when nothing was saved.
    """
    _check_name(name)
    saved = get_saved_key(name)
    if saved is None:
        return False
    env = os.environ if environ is None else environ
    try:
        keyring.delete_password(SERVICE, name)
    except KeyringError as exc:
        raise SecretStoreError(
            f"Could not remove {name} from the credential store ({type(exc).__name__})."
        ) from None
    if name in _env_originals:
        original = _env_originals.pop(name)
    else:
        # Not recorded: keep a different value (e.g. from .env), but never
        # the key that was just removed
        current = env.get(name)
        original = None if current == saved else current
    if original:
        env[name] = original
    else:
        env.pop(name, None)
    return True


def apply_saved_keys(environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Copy saved keys into the environment (call once, after loading .env).

    Returns the names applied (never the values).
    """
    env = os.environ if environ is None else environ
    applied = []
    for name in PROVIDER_KEYS:
        value = get_saved_key(name)
        if value:
            _env_originals.setdefault(name, env.get(name))
            env[name] = value
            applied.append(name)
    return applied


def load_saved_keys() -> list[str]:
    """``apply_saved_keys()`` for program startup: never raises, so a broken
    credential store cannot stop the app (the .env keys still apply)."""
    try:
        return apply_saved_keys()
    except Exception:
        return []


def key_source(name: str, environ: MutableMapping[str, str] | None = None) -> str | None:
    """Where the key in use comes from: SOURCE_SAVED, SOURCE_ENV or None."""
    _check_name(name)
    if get_saved_key(name):
        return SOURCE_SAVED
    env = os.environ if environ is None else environ
    return SOURCE_ENV if env.get(name) else None


def mask(value: str | None) -> str:
    """Show only the last 4 characters: '••••a1b2'."""
    value = (value or "").strip()
    if not value:
        return ""
    return "••••" + (value[-4:] if len(value) > 8 else "")
