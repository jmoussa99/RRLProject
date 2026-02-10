"""
Constraint checking: conflicts, blackouts, buffers (PDF: constraint satisfaction).
"""
from datetime import datetime, timedelta

from scheduler.env.calendar_store import CalendarStore
from scheduler.env.preferences import UserPreferences


def has_conflict(
    calendar: CalendarStore,
    start: datetime,
    end: datetime,
    exclude_appointment_id: str | None = None,
) -> bool:
    """True if [start, end] overlaps any existing appointment."""
    return len(calendar.overlaps(start, end, exclude_id=exclude_appointment_id)) > 0


def conflicting_appointments(
    calendar: CalendarStore,
    start: datetime,
    end: datetime,
    exclude_appointment_id: str | None = None,
) -> list[dict]:
    """Return list of appointments that overlap [start, end]."""
    return [a.to_short_dict() for a in calendar.overlaps(start, end, exclude_id=exclude_appointment_id)]


def respects_blackout(prefs: UserPreferences, d: datetime, hard_only: bool = False) -> tuple[bool, str]:
    """Returns (ok, message). ok=False if date is blacked out."""
    ok, reason = prefs.is_blacked_out(d.date(), hard_only=hard_only)
    if ok:
        return False, f"Blackout: {reason}"
    return True, ""


def with_buffer(
    start: datetime,
    end: datetime,
    buffer_minutes: int,
) -> tuple[datetime, datetime]:
    """Return (start - buffer, end + buffer) for travel/buffer checks."""
    return start - timedelta(minutes=buffer_minutes), end + timedelta(minutes=buffer_minutes)


def meets_buffer_requirement(
    calendar: CalendarStore,
    start: datetime,
    end: datetime,
    buffer_minutes: int,
) -> bool:
    """True if no appointment within buffer of [start, end]."""
    buf_start, buf_end = with_buffer(start, end, buffer_minutes)
    return not has_conflict(calendar, buf_start, buf_end)
