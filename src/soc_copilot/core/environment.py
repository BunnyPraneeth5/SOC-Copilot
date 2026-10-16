"""Load SOC Copilot's settings into the environment at program start.

Order (later steps override earlier ones):

1. ``.env`` next to the program / in the working folder (``primary``);
2. ``.env`` in the user folder (``core.paths.user_dir()``, e.g.
   ``%LOCALAPPDATA%\\SOC Copilot\\.env``), for the executable, which has no
   project folder. It only fills values the first file and the real
   environment do not set;
3. API keys saved in the app (Windows Credential Manager);
4. provider settings saved in the app (``provider_settings.json``).

Never raises: a missing or broken file or credential store is skipped.
"""

from __future__ import annotations

from pathlib import Path

from soc_copilot.core.paths import user_dir


def user_env_file() -> Path:
    return user_dir(create=False) / ".env"


def load_environment(primary: Path | None = None) -> None:
    """Apply the four sources above (call once, at startup)."""
    from dotenv import load_dotenv

    for env_file in (primary, user_env_file()):
        if env_file is None:
            continue
        try:
            load_dotenv(env_file)  # never overrides a value already set
        except Exception:
            pass

    from soc_copilot.core.provider_settings import load_saved_settings
    from soc_copilot.security.api_keys import load_saved_keys

    load_saved_keys()
    load_saved_settings()
