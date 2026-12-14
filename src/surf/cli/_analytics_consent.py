"""Analytics consent: removed in Surf (no analytics exist to consent to)."""

from __future__ import annotations


def ask_analytics_consent(host: str | None = None) -> bool:
    return False


def apply_analytics_choice(content: str, choice: bool | None, *, prompt: bool) -> str:
    """Return the config unchanged: Surf never enables external analytics."""
    return content
