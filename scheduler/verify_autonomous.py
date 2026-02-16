"""
Verify Autonomous Features: Proactive Scheduling and Cascading Notifications.
"""
import asyncio
from datetime import date, datetime, timedelta
import logging

# Setup paths (hack for direct run)
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from scheduler.app import _state
from scheduler.proactive_scheduler import run_proactive_scheduling
from scheduler.tools.scheduler_tools import create_scheduler_tools

def verify():
    print("Initializing state...")
    state = _state()
    
    # 1. Test Proactive Scheduling
    print("\n[Test 1] Proactive Scheduling")
    # Clean up any existing test routine to start fresh
    existing = [r for r in state.routine_store.list_routines() if r.name == "TestGym"]
    for r in existing:
        state.routine_store.delete_routine(r.id)
        
    state.routine_store.add_routine("TestGym", frequency=1, duration=30, time_range="Any")
    print("Added routine 'TestGym' (1x/week)")
    
    actions = run_proactive_scheduling(state, state.routine_store)
    print("Proactive Actions:")
    for a in actions:
        print(a)
    
    # Verify it was added to calendar
    found = False
    start_of_week = date.today() - timedelta(days=date.today().weekday())
    week_start = datetime.combine(start_of_week, datetime.min.time())
    week_end = week_start + timedelta(days=7)
    
    appts = state.calendar.list_between(week_start, week_end)
    for a in appts:
        if a.title == "TestGym":
            print(f"PASS: Found scheduled routine '{a.title}' at {a.start}")
            found = True
            # Cleanup appointment
            state.calendar.cancel(a.id)
            break
            
    if not found:
        print("FAIL: Routine was not scheduled.")
        
    # Cleanup routine
    r = state.routine_store.list_routines()[-1]
    if r.name == "TestGym":
        state.routine_store.delete_routine(r.id)

    # 2. Test Cascading Notifications
    print("\n[Test 2] Cascading Notifications")
    # Add dummy appointment with participant
    appt = state.calendar.add(
        "Meeting with Bob", 
        datetime.now() + timedelta(days=1, hours=10),
        datetime.now() + timedelta(days=1, hours=11),
        participants=["Bob"],
        status="confirmed"
    )
    print(f"Created appointment {appt.id} with Bob")
    
    # Update it (Time move)
    tools = create_scheduler_tools(state)
    # Find update_appointment tool
    update_tool = next(t for t in tools if t.__name__ == "update_appointment")
    
    new_start = appt.start + timedelta(hours=1)
    new_end = appt.end + timedelta(hours=1)
    
    res = update_tool(
        appointment_id=appt.id,
        start_iso=new_start.isoformat(),
        end_iso=new_end.isoformat()
    )
    print(f"Update Result: {res}")
    
    # Verify notification
    notes = state.request_store.list_notifications()
    bob_note = next((n for n in notes if n.recipient == "Bob" and "moved" in n.message), None)
    
    if bob_note:
        print(f"PASS: Found notification for Bob: {bob_note.message}")
    else:
        print("FAIL: No notification found for Bob.")
        
    # Cleanup
    state.calendar.cancel(appt.id)

if __name__ == "__main__":
    verify()
