"""
Test the three scenario fixes:
  Scenario 1: Proactive rescheduling when a slot frees up
  Scenario 4: Reschedule semantics (update_appointment tool)
  Scenario 6: Buffer time awareness (fast path falls through)
"""
import os
import sys
from datetime import datetime, date, time, timedelta

# Ensure project is importable
sys.path.insert(0, os.path.dirname(__file__))

from scheduler.env.persistence import DATA_DIR
for f in ["calendar.json", "memory.json", "contacts.json", "preferences.json", "routines.json"]:
    p = DATA_DIR / f
    if p.exists():
        os.remove(p)

from scheduler.env.calendar_store import CalendarStore
from scheduler.env.preferences import UserPreferences
from scheduler.env.requests import RequestStore
from scheduler.env.contacts import ContactStore
from scheduler.env.memory import MemoryStore
from scheduler.env.routines import RoutineStore
from scheduler.reasoning.modules import ReasoningEngine
from scheduler.knowledge.graph import SchedulingKG
from scheduler.tools.scheduler_tools import SchedulerState, create_scheduler_tools
from scheduler.reasoning.constraints import has_conflict, meets_buffer_requirement


def build_state():
    for f in ["calendar.json", "memory.json", "contacts.json", "preferences.json", "routines.json"]:
        p = DATA_DIR / f
        if p.exists():
            os.remove(p)

    calendar = CalendarStore()
    prefs = UserPreferences.load()
    prefs.default_buffer_minutes = 15
    prefs.work_hours_start = time(9, 0)
    prefs.work_hours_end = time(17, 0)
    prefs.lunch_break_start = time(12, 30)
    prefs.lunch_break_end = time(13, 30)
    prefs.autonomous_scheduling = True
    prefs.save()

    request_store = RequestStore()
    contact_store = ContactStore()
    memory_store = MemoryStore()
    routine_store = RoutineStore()
    reasoning_engine = ReasoningEngine(prefs)
    kg = SchedulingKG(calendar, prefs, contact_store, routine_store)

    state = SchedulerState(
        calendar, prefs, request_store, contact_store, memory_store,
        reasoning_engine, kg=kg,
    )
    state.routine_store = routine_store
    return state


def test_scenario1_proactive_rescheduling():
    """When Sarah's 2pm meeting moves to 3pm, Dad's rejected 2pm request is auto-scheduled."""
    print("\n" + "=" * 70)
    print("SCENARIO 1: Proactive Rescheduling When Slot Frees Up")
    print("=" * 70)

    state = build_state()
    tools = create_scheduler_tools(state, include_contact_and_memory=True)
    tool_map = {fn.__name__: fn for fn in tools}

    march2 = datetime(2026, 3, 2)

    # Step 1: Sarah schedules project sync at 2pm
    appt = state.calendar.add(
        title="Project Sync",
        start=march2.replace(hour=14),
        end=march2.replace(hour=15),
        participants=["Sarah"],
        status="confirmed",
    )
    print(f"  [1] Sarah's 'Project Sync' scheduled 2:00-3:00 PM -> id={appt.id[:8]}")

    # Step 2: Dad requests 2pm, gets rejected (conflict)
    dad_req = state.request_store.add_request(
        raw_text="Hey, can we catch up tomorrow at 2pm?",
        requester="Dad",
        proposed_start=march2.replace(hour=14),
        proposed_end=march2.replace(hour=15),
        activity_type="social",
    )
    dad_dec = state.request_store.add_pending_decision(
        request_id=dad_req.id,
        action="reject",
        proposed_start=march2.replace(hour=14),
        proposed_end=march2.replace(hour=15),
        explanation="Conflict with Sarah's Project Sync at 2pm.",
    )
    state.request_store.reject_decision(dad_dec.id)
    print(f"  [2] Dad's 2pm request REJECTED (conflict with Sarah)")

    # Step 3: Sarah moves to 3pm via update_appointment
    result = tool_map["update_appointment"](
        appointment_id=appt.id,
        start_iso=march2.replace(hour=15).isoformat(),
        end_iso=march2.replace(hour=16).isoformat(),
    )
    print(f"  [3] Sarah's meeting moved to 3pm: {result[:80]}...")

    # Verify: Dad's meeting should have been auto-scheduled
    dad_appts = [a for a in state.calendar.list_all() if "Dad" in a.participants]
    proactive_msgs = [m for m in state.cross_persona_messages if m["recipient"] == "Dad"]

    if dad_appts:
        da = dad_appts[0]
        print(f"  [OK] Dad auto-scheduled: '{da.title}' at {da.start.strftime('%H:%M')}-{da.end.strftime('%H:%M')}")
    else:
        print("  [FAIL] Dad's meeting was NOT auto-scheduled")

    if proactive_msgs:
        print(f"  [OK] Proactive notification sent to Dad: {proactive_msgs[0]['message'][:80]}...")
    else:
        print("  [FAIL] No proactive notification sent to Dad")

    assert len(dad_appts) == 1, "Dad should have exactly 1 auto-scheduled appointment"
    assert dad_appts[0].start.hour == 14, "Dad's appointment should be at 2pm"
    assert len(proactive_msgs) >= 1, "Dad should receive a proactive message"
    print("  PASSED")


def test_scenario4_reschedule_conflict():
    """update_appointment should reject moves into conflicting slots."""
    print("\n" + "=" * 70)
    print("SCENARIO 4: Reschedule Conflict Detection")
    print("=" * 70)

    state = build_state()
    tools = create_scheduler_tools(state, include_contact_and_memory=True)
    tool_map = {fn.__name__: fn for fn in tools}

    march2 = datetime(2026, 3, 2)

    # Set up: Bob has lunch at 12:30 tomorrow, Sarah has meeting at 3pm
    bob_lunch = state.calendar.add(
        title="Lunch with Bob",
        start=march2.replace(hour=12, minute=30),
        end=march2.replace(hour=13, minute=30),
        participants=["Bob"],
    )
    sarah_meeting = state.calendar.add(
        title="Project Review",
        start=march2.replace(hour=15),
        end=march2.replace(hour=16),
        participants=["Sarah"],
    )
    print(f"  Setup: Bob lunch 12:30-1:30, Sarah meeting 3:00-4:00")

    # Try to move Bob's lunch to 3pm (conflicts with Sarah)
    result = tool_map["update_appointment"](
        appointment_id=bob_lunch.id,
        start_iso=march2.replace(hour=15).isoformat(),
        end_iso=march2.replace(hour=16).isoformat(),
    )
    print(f"  Move Bob's lunch to 3pm: {result}")

    # Should be rejected
    bob_appt = state.calendar.get(bob_lunch.id)
    assert bob_appt.start.hour == 12 and bob_appt.start.minute == 30, \
        "Bob's lunch should NOT have moved (conflict)"
    assert "Cannot update" in result, "Should return conflict error"
    print("  [OK] Conflict correctly detected - move rejected")
    print("  PASSED")


def test_scenario6_buffer_awareness():
    """Fast path should fall through when buffer is violated."""
    print("\n" + "=" * 70)
    print("SCENARIO 6: Buffer Time Awareness")
    print("=" * 70)

    state = build_state()
    march2 = datetime(2026, 3, 2)

    # Set up: existing meeting 12:00-1:00 (noon meeting)
    state.calendar.add(
        title="Noon Meeting",
        start=march2.replace(hour=12),
        end=march2.replace(hour=13),
        participants=["Alice"],
    )
    print("  Setup: 'Noon Meeting' 12:00-1:00 PM, buffer=15 min")

    # Trying to schedule at 1:00 PM (no conflict, but buffer violated)
    proposed_start = march2.replace(hour=13)
    proposed_end = march2.replace(hour=13, minute=30)

    conflict = has_conflict(state.calendar, proposed_start, proposed_end)
    buffer_ok = meets_buffer_requirement(
        state.calendar, proposed_start, proposed_end, state.prefs.default_buffer_minutes
    )

    print(f"  1:00 PM slot: conflict={conflict}, buffer_ok={buffer_ok}")
    assert not conflict, "1pm should have no direct conflict"
    assert not buffer_ok, "1pm should violate 15-min buffer (noon meeting ends at 1pm)"

    # The fast path in orchestrator._try_fast_schedule checks:
    #   if buffer_mins and not meets_buffer_requirement(...): return None
    # Since buffer_ok=False above, the fast path would return None and fall
    # through to the full agent pipeline (which reasons about priority waivers).
    print("  [OK] Buffer violation detected -> fast path would fall through to agent")

    # Verify that 1:15 PM would pass the buffer check
    shifted_start = march2.replace(hour=13, minute=15)
    shifted_end = march2.replace(hour=13, minute=45)
    shifted_buffer_ok = meets_buffer_requirement(
        state.calendar, shifted_start, shifted_end, state.prefs.default_buffer_minutes
    )
    print(f"  1:15 PM slot: buffer_ok={shifted_buffer_ok}")
    assert shifted_buffer_ok, "1:15 PM should satisfy the 15-min buffer"
    print("  [OK] 1:15 PM correctly passes buffer check (agent would suggest this)")
    print("  PASSED")


if __name__ == "__main__":
    test_scenario1_proactive_rescheduling()
    test_scenario4_reschedule_conflict()
    test_scenario6_buffer_awareness()
    print("\n" + "=" * 70)
    print("ALL SCENARIO TESTS PASSED")
    print("=" * 70)
