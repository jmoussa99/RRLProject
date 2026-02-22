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


def is_outside_work_hours(prefs: UserPreferences, start: datetime, end: datetime) -> tuple[bool, str]:
    """Check if [start, end] falls (even partially) outside configured work hours.
    Returns (is_outside, reason). If no work hours configured, returns (False, '')."""
    if not prefs.work_hours_start or not prefs.work_hours_end:
        return False, ""
    slot_start_time = start.time()
    slot_end_time = end.time()
    ws = prefs.work_hours_start
    we = prefs.work_hours_end
    if slot_start_time < ws or slot_end_time > we:
        return True, f"Outside work hours ({ws.strftime('%H:%M')}-{we.strftime('%H:%M')})"
    return False, ""


def overlaps_lunch_break(prefs: UserPreferences, start: datetime, end: datetime) -> tuple[bool, str]:
    """Check if [start, end] overlaps the configured lunch break.
    Returns (overlaps, reason). If no lunch break configured, returns (False, '')."""
    if not prefs.lunch_break_start or not prefs.lunch_break_end:
        return False, ""
    slot_start_time = start.time()
    slot_end_time = end.time()
    ls = prefs.lunch_break_start
    le = prefs.lunch_break_end
    # Overlap exists when slot_start < lunch_end AND slot_end > lunch_start
    if slot_start_time < le and slot_end_time > ls:
        return True, f"Overlaps lunch break ({ls.strftime('%H:%M')}-{le.strftime('%H:%M')})"
    return False, ""
