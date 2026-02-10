"""
Build natural-language explanations for scheduling decisions (PDF: transparency, NLG).
"""
from datetime import datetime

from scheduler.env.calendar_store import CalendarStore
from scheduler.reasoning.constraints import conflicting_appointments, respects_blackout
from scheduler.env.preferences import UserPreferences


def explain_why_slot(
    calendar: CalendarStore,
    prefs: UserPreferences,
    start: datetime,
    end: datetime,
    activity_type: str = "meeting",
) -> str:
    """Produce a short explanation for why this slot was chosen or is valid."""
    parts = []
    conflicts = conflicting_appointments(calendar, start, end)
    if conflicts:
        parts.append(f"Conflict with existing: {[c['title'] for c in conflicts]}.")
    else:
        parts.append("No conflict with existing appointments.")
    ok, msg = respects_blackout(prefs, start)
    if not ok:
        parts.append(msg)
    if prefs.prefer_afternoon and start.hour < 12:
        parts.append("Note: you prefer afternoon; this is morning.")
    elif prefs.prefer_afternoon:
        parts.append("Matches your preference for afternoon.")
    return " ".join(parts)
