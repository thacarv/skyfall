"""Privacy guardrails for screen capture and cloud routing."""

from __future__ import annotations

from dataclasses import dataclass


class PrivacyBlockedError(RuntimeError):
    """Raised when the active window matches a privacy blocklist rule."""


@dataclass(frozen=True)
class PrivacyCheckResult:
    """Outcome of checking the foreground window against the privacy blocklist."""

    allowed: bool
    matched_rule: str | None
    active_window: str
    process_name: str


def check_window_privacy(
    active_window: str,
    process_name: str,
    blocklist: list[str],
) -> PrivacyCheckResult:
    """Return whether capturing the current foreground window is permitted."""
    haystack_title = active_window.casefold()
    haystack_proc = process_name.casefold()
    for rule in blocklist:
        normalized = rule.strip().casefold()
        if not normalized:
            continue
        if normalized in haystack_title or normalized in haystack_proc:
            return PrivacyCheckResult(
                allowed=False,
                matched_rule=rule,
                active_window=active_window,
                process_name=process_name,
            )
    return PrivacyCheckResult(
        allowed=True,
        matched_rule=None,
        active_window=active_window,
        process_name=process_name,
    )
