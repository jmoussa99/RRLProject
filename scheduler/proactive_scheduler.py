"""
Proactive Scheduler: Checks routines and schedules missing events.
"""
from datetime import date, datetime, timedelta
from typing import List

from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.env.routines import Routine
from scheduler.reasoning.constraints import has_conflict

def run_proactive_scheduling(state: SchedulerState, routine_store) -> List[str]:
    """
    Check all routines. If current week count < frequency, try to add tentative slots.
    Returns list of actions taken.
    """
    actions = []
    routines = routine_store.list_routines()
    
    today = date.today()
    # Define "Current Week" as Monday to Sunday containing today
    start_of_week = today - timedelta(days=today.weekday())
    end_of_week = start_of_week + timedelta(days=6)
    
    # Get all appointments for this week
    week_start_dt = datetime.combine(start_of_week, datetime.min.time())
    week_end_dt = datetime.combine(end_of_week, datetime.max.time())
    
    appointments = state.calendar.list_between(week_start_dt, week_end_dt)
    
    for r in routines:
        # Count existing
        count = sum(1 for a in appointments if r.name.lower() in a.title.lower())
        needed = r.frequency_per_week - count
        
        if needed <= 0:
            continue
            
        actions.append(f"Routine '{r.name}': found {count}/{r.frequency_per_week}. Scheduling {needed} more.")
        
        # Try to schedule 'needed' times
        scheduled = 0
        # Simple heuristic: scan days from today onwards
        check_day = today
        while scheduled < needed and check_day <= end_of_week:
            # Check if day is preferred
            day_name = check_day.strftime("%A")
            if r.preferred_days and day_name not in r.preferred_days:
                check_day += timedelta(days=1)
                continue
                
            # Try to find a slot
            # Morning: 8-12, Afternoon: 12-17, Evening: 17-21, Any: 8-21
            if r.preferred_time_range == "Morning":
                start_hour, end_hour = 8, 12
            elif r.preferred_time_range == "Evening":
                start_hour, end_hour = 17, 21
            else:
                start_hour, end_hour = 9, 18
            
            # Scan hours
            current_dt = datetime.combine(check_day, datetime.min.time()) + timedelta(hours=start_hour)
            day_end_dt = datetime.combine(check_day, datetime.min.time()) + timedelta(hours=end_hour)
            
            while current_dt + timedelta(minutes=r.duration_minutes) <= day_end_dt:
                slot_start = current_dt
                slot_end = current_dt + timedelta(minutes=r.duration_minutes)
                
                if not has_conflict(state.calendar, slot_start, slot_end):
                    # Found a slot!
                    state.calendar.add(
                        title=r.name,
                        start=slot_start,
                        end=slot_end,
                        status="tentative",
                        activity_type="routine"
                    )
                    actions.append(f"  -> Scheduled {r.name} on {slot_start.strftime('%A %H:%M')}")
                    scheduled += 1
                    break # One per day for now
                
                current_dt += timedelta(minutes=30) # Step 30 mins
            
            check_day += timedelta(days=1)
            
        if scheduled < needed:
             actions.append(f"  -> Could not find enough slots for '{r.name}' (scheduled {scheduled}/{needed}).")

    return actions
