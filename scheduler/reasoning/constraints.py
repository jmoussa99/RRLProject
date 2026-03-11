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


def is_outside_user_meeting_window(prefs: UserPreferences, start: datetime, end: datetime) -> tuple[bool, str]:
    """Check if [start, end] violates user-defined min/max meeting times (custom constraints).
    Returns (is_outside, reason). If not set, returns (False, '')."""
    min_start = getattr(prefs, "min_meeting_start_time", None)
    max_end = getattr(prefs, "max_meeting_end_time", None)
    if not min_start and not max_end:
        return False, ""
    slot_start = start.time()
    slot_end = end.time()
    if min_start and slot_start < min_start:
        return True, f"Meeting starts before allowed time ({min_start.strftime('%H:%M')})"
    if max_end and slot_end > max_end:
        return True, f"Meeting ends after allowed time ({max_end.strftime('%H:%M')})"
    return False, ""


def is_outside_contact_availability(contact: "Any", start: datetime, end: datetime) -> tuple[bool, str]:
    """Check if [start, end] falls outside the contact's availability window.
    Returns (is_outside, reason). If contact is None or has no availability set, returns (False, '')."""
    if not contact:
        return False, ""
    av_start = getattr(contact, "availability_start", None)
    av_end = getattr(contact, "availability_end", None)
    if not av_start and not av_end:
        return False, ""
    slot_start = start.time()
    slot_end = end.time()
    name = getattr(contact, "name", "Contact")
    if av_start and slot_start < av_start:
        return True, f"{name} is only available from {av_start.strftime('%H:%M')}"
    if av_end and slot_end > av_end:
        return True, f"{name} is only available until {av_end.strftime('%H:%M')}"
    return False, ""
