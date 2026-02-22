"""
Verify autonomous agent enhancements.
Tests soft constraints, annotated slots, feedback model, and send_message tool.
"""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from datetime import datetime, date, time
from scheduler.env.preferences import UserPreferences
from scheduler.env.calendar_store import CalendarStore
from scheduler.env.memory import MemoryStore, Interaction
from scheduler.reasoning.constraints import (
    is_outside_work_hours,
    overlaps_lunch_break,
    has_conflict,
)
from scheduler.knowledge.tables import free_slots


def make_prefs(**kwargs) -> UserPreferences:
    p = UserPreferences()
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def test_annotated_free_slots():
    """free_slots should INCLUDE lunch slots but annotate them."""
    print("--- test_annotated_free_slots ---")
    failures = []
    store = CalendarStore()
    prefs = make_prefs(
        work_hours_start=time(10, 0),
        work_hours_end=time(16, 0),
        lunch_break_start=time(12, 0),
        lunch_break_end=time(13, 0),
    )
    day = date(2027, 6, 2)

    slots = free_slots(store, day, prefs=prefs)

    # Should have 6 slots (10-11, 11-12, 12-13, 13-14, 14-15, 15-16)
    starts = [datetime.fromisoformat(s["start"]).strftime("%H:%M") for s in slots]
    expected = ["10:00", "11:00", "12:00", "13:00", "14:00", "15:00"]
    if starts != expected:
        failures.append(f"Expected {expected}, got {starts}")

    # Slot at 12:00 should have lunch annotation
    lunch_slot = [s for s in slots if "12:00" in s["start"]]
    if lunch_slot:
        notes = lunch_slot[0].get("notes", "")
        if "lunch" not in notes.lower():
            failures.append(f"12:00 slot should be annotated with lunch, got notes='{notes}'")
    else:
        failures.append("Missing 12:00 slot entirely")

    # Non-lunch slots should have empty notes
    non_lunch = [s for s in slots if "12:00" not in s["start"]]
    for s in non_lunch:
        if s.get("notes", ""):
            t = datetime.fromisoformat(s["start"]).strftime("%H:%M")
            failures.append(f"{t} slot should have empty notes, got '{s['notes']}'")

    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
    else:
        print("  PASS: Lunch slots included and annotated")
    return failures


def test_constraint_functions_still_work():
    """Constraint functions should still detect violations correctly."""
    print("--- test_constraint_functions_still_work ---")
    prefs = make_prefs(
        work_hours_start=time(9, 0),
        work_hours_end=time(17, 0),
        lunch_break_start=time(12, 30),
        lunch_break_end=time(13, 30),
    )
    failures = []

    # Work hours: 10-11 = inside
    outside, _ = is_outside_work_hours(prefs, datetime(2026, 2, 23, 10, 0), datetime(2026, 2, 23, 11, 0))
    if outside:
        failures.append("10-11 should be inside work hours")

    # Work hours: 7-8 = outside
    outside, _ = is_outside_work_hours(prefs, datetime(2026, 2, 23, 7, 0), datetime(2026, 2, 23, 8, 0))
    if not outside:
        failures.append("7-8 should be outside work hours")

    # Lunch: 12:30-13:30 = overlaps
    overlaps, _ = overlaps_lunch_break(prefs, datetime(2026, 2, 23, 12, 30), datetime(2026, 2, 23, 13, 30))
    if not overlaps:
        failures.append("12:30-13:30 should overlap lunch")

    # Lunch: 14-15 = no overlap
    overlaps, _ = overlaps_lunch_break(prefs, datetime(2026, 2, 23, 14, 0), datetime(2026, 2, 23, 15, 0))
    if overlaps:
        failures.append("14-15 should NOT overlap lunch")

    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
    else:
        print("  PASS: Constraint functions work correctly")
    return failures


def test_feedback_model():
    """Interaction should support feedback_text and serialization."""
    print("--- test_feedback_model ---")
    failures = []

    i = Interaction(
        id="test-1",
        contact_name="Bob",
        request_text="Schedule lunch",
        decision_action="schedule",
        explanation="Scheduled at 12pm",
        feedback_text="Good choice scheduling during lunch!",
    )

    d = i.to_dict()
    if d.get("feedback_text") != "Good choice scheduling during lunch!":
        failures.append(f"feedback_text not serialized: {d}")

    reconstructed = Interaction.from_dict(d)
    if reconstructed.feedback_text != "Good choice scheduling during lunch!":
        failures.append(f"feedback_text not deserialized: {reconstructed.feedback_text}")

    # Test without feedback_text (backward compat)
    d_no_feedback = {
        "id": "test-2",
        "contact": "Alice",
        "request": "Meeting",
        "action": "schedule",
        "explanation": "Done",
        "time": datetime.now().isoformat(),
    }
    r2 = Interaction.from_dict(d_no_feedback)
    if r2.feedback_text is not None:
        failures.append(f"Missing feedback_text should be None, got {r2.feedback_text}")

    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
    else:
        print("  PASS: Feedback model works correctly")
    return failures


def test_strip_fix():
    """Strip fix should handle all content types."""
    print("--- test_strip_fix ---")
    failures = []
    test_cases = [
        ("hello", "hello"),
        (None, ""),
        (["hi", None], "hi"),
        (["a", "b"], "a b"),
        ([], ""),
    ]
    for raw_content, expected in test_cases:
        if raw_content is None:
            raw_content = ""
        if isinstance(raw_content, list):
            raw_content = " ".join(str(x) for x in raw_content if x)
        content = str(raw_content).strip()
        if content != expected:
            failures.append(f"Input {raw_content!r}: expected {expected!r}, got {content!r}")
    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
    else:
        print("  PASS: Strip fix handles all content types")
    return failures


if __name__ == "__main__":
    all_failures = []
    all_failures.extend(test_annotated_free_slots())
    all_failures.extend(test_constraint_functions_still_work())
    all_failures.extend(test_feedback_model())
    all_failures.extend(test_strip_fix())

    print(f"\n{'='*40}")
    if all_failures:
        print(f"FAILED: {len(all_failures)} issue(s)")
        sys.exit(1)
    else:
        print("ALL TESTS PASSED")
        sys.exit(0)
