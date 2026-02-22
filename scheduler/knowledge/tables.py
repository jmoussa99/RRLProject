"""
Tabular view over calendar, preferences, and requests for agent queries.
Enables "what's free Tuesday 2-5pm?" style lookups without touching raw env.
"""
from datetime import datetime, date, time, timedelta
from typing import Optional

from scheduler.env.calendar_store import CalendarStore, Appointment
from scheduler.env.preferences import UserPreferences
from scheduler.env.requests import RequestStore, IncomingRequest, PendingDecision


def appointments_table(store: CalendarStore, from_dt: Optional[datetime] = None, to_dt: Optional[datetime] = None) -> list[dict]:
    """Return appointments as rows (for agent context)."""
    if from_dt is None:
        from_dt = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if to_dt is None:
        to_dt = from_dt + timedelta(days=14)
    appts = store.list_between(from_dt, to_dt)
    return [a.to_short_dict() for a in appts]


def free_slots(
    store: CalendarStore,
    day: date,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    slot_minutes: int = 60,
    prefs: Optional[UserPreferences] = None,
) -> list[dict]:
    """Return free slots on a given day with advisory annotations.
    Slots overlapping lunch break or outside work hours are included
    but annotated so the agent can reason about them contextually."""
    # Use configured work hours if available, otherwise default 9-17
    if start_time is None:
        work_start = prefs.work_hours_start if prefs and prefs.work_hours_start else time(9, 0)
        start_time = datetime.combine(day, work_start)
    if end_time is None:
        work_end = prefs.work_hours_end if prefs and prefs.work_hours_end else time(17, 0)
        end_time = datetime.combine(day, work_end)
    busy = store.list_between(start_time, end_time)

    # Determine lunch break window (if configured)
    lunch_start = None
    lunch_end = None
    if prefs and prefs.lunch_break_start and prefs.lunch_break_end:
        lunch_start = datetime.combine(day, prefs.lunch_break_start)
        lunch_end = datetime.combine(day, prefs.lunch_break_end)

    slots = []
    current = start_time
    while current + timedelta(minutes=slot_minutes) <= end_time:
        end_slot = current + timedelta(minutes=slot_minutes)
        overlap = [a for a in busy if a.start < end_slot and a.end > current]
        if not overlap:
            notes = ""
            # Annotate (don't exclude) lunch overlap
            if lunch_start and lunch_end and current < lunch_end and end_slot > lunch_start:
                ls = prefs.lunch_break_start.strftime("%H:%M") if prefs and prefs.lunch_break_start else ""
                le = prefs.lunch_break_end.strftime("%H:%M") if prefs and prefs.lunch_break_end else ""
                notes = f"overlaps lunch break ({ls}-{le})"
            slots.append({"start": current.isoformat(), "end": end_slot.isoformat(), "notes": notes})
        current = end_slot
    return slots


def preferences_summary(prefs: UserPreferences) -> dict:
    """Summary of user preferences for agent."""
    return prefs.to_dict()


def pending_summary(store: RequestStore) -> list[dict]:
    """Pending decisions for agent/user."""
    return [d.to_dict() for d in store.list_pending_decisions()]
