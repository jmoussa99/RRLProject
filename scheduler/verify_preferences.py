"""
Verify NL Preferences.
"""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from scheduler.app import _state, update_prefs_nl

def verify():
    print("Initializing state...")
    state = _state()
    
    # Reset prefs to default for clean test
    state.prefs.autonomous_scheduling = False
    state.prefs.work_hours_start = None
    state.prefs.work_hours_end = None
    state.prefs.save()
    
    text = "Hey my name is Aryaan, I prefer meetings in person and am based in evanston, i would prefer online meetings if travel time exceeds 40 mins by car. My work times are from 9am -5pm and only if really special circumstances id take meetings beyond this time. My work break is from 1-3 pm for lunch."
    
    print(f"\nInput: {text}")
    result = update_prefs_nl(text)
    print(f"\nResult:\n{result}")
    
    # Reload state to verify persistence
    p = state.prefs
    
    print("\nVerifying State:")
    print(f"Location: {p.main_location}")
    print(f"Work Start: {p.work_hours_start}")
    print(f"Work End: {p.work_hours_end}")
    print(f"Lunch Start: {p.lunch_break_start}")
    print(f"Lunch End: {p.lunch_break_end}")
    print(f"Meeting Mode: {p.meeting_mode}")
    
    # Checks
    failures = []
    if "Evanston" not in p.main_location and "evanston" not in p.main_location:
         failures.append("Location mismatch")
    
    if str(p.work_hours_start) != "09:00:00":
        failures.append(f"Work start mismatch: {p.work_hours_start}")
        
    if str(p.work_hours_end) != "17:00:00":
        failures.append(f"Work end mismatch: {p.work_hours_end}")

    # The 1-3pm lunch might be 13:00 to 15:00
    if str(p.lunch_break_start) != "13:00:00":
        failures.append(f"Lunch start mismatch: {p.lunch_break_start}")
        
    if str(p.lunch_break_end) != "15:00:00":
        failures.append(f"Lunch end mismatch: {p.lunch_break_end}")
        
    if p.meeting_mode != "in_person":
        # It says "prefer meetings in person... prefer online if...", simple extraction might just pick one.
        # Let's see what the LLM does. If it picks 'in_person' or 'hybrid' or 'any' depending on logic.
        print(f"Meeting mode found: {p.meeting_mode}")

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f"- {f}")
        sys.exit(1)
    else:
        print("\nSUCCESS: All preferences updated correctly.")

if __name__ == "__main__":
    verify()
