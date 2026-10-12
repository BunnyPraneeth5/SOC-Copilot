"""Assistant preference (Milestone 7): use online AI for typed questions.

Off by default. Online enrichment is the master switch for going online;
this second opt-in covers sending log snippets to the report AI provider.
Saved with the other UI preferences (``ThemeManager.settings()``, a temp
INI in tests). The Assistant re-reads it before each question.
"""

from soc_copilot.security.network import online_enrichment_enabled

from .theme import ThemeManager

_KEY_ONLINE_AI = "assistant/online_ai"


def online_ai_preference() -> bool:
    """The saved switch, regardless of online enrichment."""
    value = ThemeManager.instance().settings().value(_KEY_ONLINE_AI, False)
    return str(value).lower() in ("true", "1", "yes", "on")


def set_online_ai_preference(enabled: bool) -> None:
    ThemeManager.instance().settings().setValue(_KEY_ONLINE_AI, bool(enabled))


def online_ai_active() -> bool:
    """True when typed questions may go to the AI: both opt-ins are on."""
    return online_enrichment_enabled() and online_ai_preference()
