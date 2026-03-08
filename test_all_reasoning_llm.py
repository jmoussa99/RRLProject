#!/usr/bin/env python3
"""
LLM-powered reasoning test suite for RRL-Scheduler.

Tests all reasoning modules that use the Azure OpenAI LLM:
  1. Priority Evaluation (LLM path)
  2. Constraint Checking (LLM path)
  3. Explanation Generation (LLM path)
  4. Pattern Learning (LLM path)
  5. Fast Path + Full Agent Pipeline (end-to-end via orchestrator)

Requires AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, and
AZURE_OPENAI_CHAT_DEPLOYMENT_NAME to be set (loaded from .env).
"""
import os
import sys
import asyncio
import json
from datetime import datetime, date, time, timedelta

sys.path.insert(0, os.path.dirname(__file__))

# Load .env before anything else
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

from scheduler.config import check_config
ok, missing = check_config()
if not ok:
    print(f"SKIP: Missing env vars: {missing}")
    print("Set them in .env to run LLM tests.")
    sys.exit(0)

from scheduler.env.persistence import DATA_DIR

PASS = 0
FAIL = 0


def _clean():
    for f in ["calendar.json", "memory.json", "contacts.json",
              "preferences.json", "routines.json"]:
        p = DATA_DIR / f
        if p.exists():
            os.remove(p)


def _state():
    from scheduler.env.calendar_store import CalendarStore
    from scheduler.env.preferences import UserPreferences
    from scheduler.env.requests import RequestStore
    from scheduler.env.contacts import ContactStore
    from scheduler.env.memory import MemoryStore
    from scheduler.env.routines import RoutineStore
    from scheduler.reasoning.modules import ReasoningEngine
    from scheduler.knowledge.graph import SchedulingKG
    from scheduler.tools.scheduler_tools import SchedulerState

    _clean()
    prefs = UserPreferences(
        prefer_afternoon=True,
        default_buffer_minutes=15,
        work_hours_start=time(9, 0),
        work_hours_end=time(17, 0),
        lunch_break_start=time(12, 30),
        lunch_break_end=time(13, 30),
        autonomous_scheduling=True,
    )
    prefs.save()
    cal = CalendarStore()
    req = RequestStore()
    con = ContactStore()
    mem = MemoryStore()
    rout = RoutineStore()
    eng = ReasoningEngine(prefs)
    kg = SchedulingKG(cal, prefs, con, rout)
    st = SchedulerState(cal, prefs, req, con, mem, eng, kg=kg)
    st.routine_store = rout
    return st


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"    [PASS] {name}")
    else:
        FAIL += 1
        print(f"    [FAIL] {name}  {detail}")


# ═══════════════════════════════════════════════════════════════════════════════
# 1. LLM PRIORITY EVALUATION
# ═══════════════════════════════════════════════════════════════════════════════

def test_llm_priority():
    print("\n" + "=" * 70)
    print("1. LLM PRIORITY EVALUATION")
    print("=" * 70)

    state = _state()
    engine = state.reasoning_engine
    alice = state.contact_store.get_contact_by_name("Alice")  # Boss
    bob = state.contact_store.get_contact_by_name("Bob")      # Friend
    sarah = state.contact_store.get_contact_by_name("Sarah")  # Colleague

    # Boss => should be High or Critical
    p1 = engine.evaluate_priority(alice, "I need to discuss the quarterly report with you tomorrow.")
    print(f"    Alice (Boss): {p1[:120]}")
    check("Boss priority is High or Critical",
          "Critical" in p1 or "High" in p1, f"got: {p1[:80]}")

    # Friend => should be Low or Medium
    p2 = engine.evaluate_priority(bob, "Wanna grab coffee sometime this week?")
    print(f"    Bob (Friend): {p2[:120]}")
    check("Friend priority is Low or Medium",
          "Low" in p2 or "Medium" in p2, f"got: {p2[:80]}")

    # Colleague with urgency => should be High or Critical
    p3 = engine.evaluate_priority(sarah, "URGENT: the production server is down, we need to meet ASAP!")
    print(f"    Sarah (urgent): {p3[:120]}")
    check("Urgent colleague request is High or Critical",
          "Critical" in p3 or "High" in p3, f"got: {p3[:80]}")

    # Unknown sender
    p4 = engine.evaluate_priority(None, "Can we schedule a call?")
    print(f"    Unknown: {p4[:120]}")
    check("Unknown sender returns a priority level",
          any(lvl in p4 for lvl in ["Critical", "High", "Medium", "Low"]),
          f"got: {p4[:80]}")


# ═══════════════════════════════════════════════════════════════════════════════
# 2. LLM CONSTRAINT CHECKING
# ═══════════════════════════════════════════════════════════════════════════════

def test_llm_constraints():
    print("\n" + "=" * 70)
    print("2. LLM CONSTRAINT CHECKING")
    print("=" * 70)

    state = _state()
    engine = state.reasoning_engine
    alice = state.contact_store.get_contact_by_name("Alice")  # "Prefers mornings"
    bob = state.contact_store.get_contact_by_name("Bob")      # "Flexible. Loves lunch meetings."

    # Morning meeting for user who prefers afternoon
    issues1 = engine.check_constraints(alice, datetime(2026, 3, 2, 8, 30))
    print(f"    Alice 8:30am: {issues1}")
    check("Early morning flags constraint issues",
          len(issues1) > 0, f"got: {issues1}")

    # Afternoon meeting (user prefers afternoon, Alice prefers mornings)
    issues2 = engine.check_constraints(alice, datetime(2026, 3, 2, 15, 0))
    print(f"    Alice 3pm: {issues2}")
    check("Afternoon meeting returns issues list (may flag Alice's morning pref)",
          isinstance(issues2, list))

    # Bob is flexible, lunch meeting at noon
    issues3 = engine.check_constraints(bob, datetime(2026, 3, 2, 12, 0))
    print(f"    Bob noon: {issues3}")
    check("Bob noon returns list", isinstance(issues3, list))


# ═══════════════════════════════════════════════════════════════════════════════
# 3. LLM EXPLANATION GENERATION
# ═══════════════════════════════════════════════════════════════════════════════

def test_llm_explanations():
    print("\n" + "=" * 70)
    print("3. LLM EXPLANATION GENERATION")
    print("=" * 70)

    from scheduler.reasoning.explanations import explain_why_slot

    state = _state()
    march2 = datetime(2026, 3, 2)

    # Add a conflict
    state.calendar.add(title="Team Standup", start=march2.replace(hour=10),
                       end=march2.replace(hour=11))

    # Clear afternoon slot
    exp1 = explain_why_slot(state.calendar, state.prefs,
                            march2.replace(hour=14), march2.replace(hour=15))
    print(f"    Clear 2-3pm: {exp1[:150]}")
    check("Clear slot explanation is non-empty", len(exp1) > 10)
    check("Mentions no conflict or available",
          any(w in exp1.lower() for w in ["no conflict", "available", "free", "clear", "no existing"]))

    # Conflicting slot
    exp2 = explain_why_slot(state.calendar, state.prefs,
                            march2.replace(hour=10, minute=30),
                            march2.replace(hour=11, minute=30))
    print(f"    Conflict 10:30: {exp2[:150]}")
    check("Conflict explanation mentions conflict",
          any(w in exp2.lower() for w in ["conflict", "overlap", "standup", "existing", "clash"]))

    # Morning slot (preference mismatch)
    exp3 = explain_why_slot(state.calendar, state.prefs,
                            march2.replace(hour=9), march2.replace(hour=10))
    print(f"    Morning 9am: {exp3[:150]}")
    check("Morning explanation is non-empty", len(exp3) > 10)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. LLM PATTERN LEARNING
# ═══════════════════════════════════════════════════════════════════════════════

def test_llm_patterns():
    print("\n" + "=" * 70)
    print("4. LLM PATTERN LEARNING")
    print("=" * 70)

    state = _state()

    # Seed interaction history
    for i in range(5):
        inter = state.memory_store.log_interaction(
            "Alice", f"Meeting request #{i+1}", "schedule", f"Scheduled meeting #{i+1}")
        state.memory_store.record_feedback(inter.id, True)

    for i in range(3):
        inter = state.memory_store.log_interaction(
            "Bob", f"Lunch request #{i+1}", "schedule", f"Scheduled lunch #{i+1}")
        state.memory_store.record_feedback(inter.id, i < 2)  # 2 approved, 1 rejected

    inter = state.memory_store.log_interaction(
        "Bob", "Early morning coffee", "reject", "Rejected: too early")
    state.memory_store.record_feedback(inter.id, False)

    patterns = state.memory_store.get_learned_patterns()
    print(f"    Patterns: {patterns[:200]}")
    check("Pattern analysis returns non-empty text", len(patterns) > 20)
    check("Pattern analysis mentions contacts or patterns",
          any(w in patterns.lower() for w in ["alice", "bob", "pattern", "accept",
                                               "reject", "schedul", "interaction",
                                               "approv", "meeting"]))


# ═══════════════════════════════════════════════════════════════════════════════
# 5. LLM SYNC HELPER (llm_complete / llm_json)
# ═══════════════════════════════════════════════════════════════════════════════

def test_llm_basic():
    print("\n" + "=" * 70)
    print("5. LLM BASIC CONNECTIVITY (llm_complete / llm_json)")
    print("=" * 70)

    from scheduler.llm import llm_complete, llm_json

    # Basic text completion
    reply = llm_complete("You are a helpful assistant.", "Say 'hello world' and nothing else.",
                         temperature=0, max_tokens=20)
    print(f"    llm_complete: {reply}")
    check("llm_complete returns text", len(reply) > 0)
    check("llm_complete says hello",
          "hello" in reply.lower())

    # JSON completion
    result = llm_json(
        "Return ONLY a JSON object with the key 'color' set to 'blue'.",
        "What color is the sky?",
        temperature=0, max_tokens=50)
    print(f"    llm_json: {result}")
    check("llm_json returns dict", isinstance(result, dict))
    check("llm_json has 'color' key", "color" in result)


# ═══════════════════════════════════════════════════════════════════════════════
# 6. END-TO-END PIPELINE (Parser → Fast Path / Scheduler Agent)
# ═══════════════════════════════════════════════════════════════════════════════

async def test_pipeline_e2e():
    print("\n" + "=" * 70)
    print("6. END-TO-END PIPELINE (with LLM)")
    print("=" * 70)

    from scheduler.orchestrator import run_pipeline

    state = _state()
    march2 = date(2026, 3, 2)

    alice = state.contact_store.get_contact_by_name("Alice")
    bob = state.contact_store.get_contact_by_name("Bob")
    sarah = state.contact_store.get_contact_by_name("Sarah")
    dad = state.contact_store.get_contact_by_name("Dad")

    # ── 6a. Simple scheduling (should hit fast path) ──────────────────────
    print("\n  --- 6a. Simple schedule (Sarah, 2pm) ---")
    reply1, trace1 = await run_pipeline(
        state, "Can we schedule a project sync tomorrow at 2pm?",
        "Sarah", sarah, march2, [])
    print(f"    Reply: {reply1[:150]}")
    print(f"    Trace: {trace1[:100]}...")
    check("6a: Got a reply", len(reply1) > 5)
    check("6a: Reply mentions scheduling or confirmation",
          any(w in reply1.lower() for w in ["schedul", "sync", "2", "pm", "confirm",
                                             "pencil", "set", "book", "slot"]))

    # Verify calendar has the appointment
    appts = state.calendar.list_all()
    sync_appts = [a for a in appts if "sync" in a.title.lower() or "project" in a.title.lower()
                  or a.start.hour == 14]
    check("6a: Appointment added to calendar", len(sync_appts) >= 1)

    # ── 6b. Conflict handling (Dad wants same 2pm slot) ───────────────────
    print("\n  --- 6b. Conflict (Dad, 2pm) ---")
    reply2, trace2 = await run_pipeline(
        state, "Hey, can we catch up tomorrow at 2pm?",
        "Dad", dad, march2, [])
    print(f"    Reply: {reply2[:150]}")
    check("6b: Got a reply", len(reply2) > 5)
    check("6b: Reply addresses the conflict or suggests alternative",
          any(w in reply2.lower() for w in ["conflict", "busy", "unavailable", "alternative",
                                             "instead", "another", "slot", "taken", "occupied",
                                             "2:00", "2 pm", "3", "sorry"]))

    # ── 6c. Reschedule request (Sarah moves to 3pm) ──────────────────────
    print("\n  --- 6c. Reschedule (Sarah moves to 3pm) ---")
    conv_context = [
        {"role": "user", "content": "Can we schedule a project sync tomorrow at 2pm?"},
        {"role": "assistant", "content": reply1},
    ]
    reply3, trace3 = await run_pipeline(
        state, "Actually, can we move that to 3pm instead?",
        "Sarah", sarah, march2, conv_context)
    print(f"    Reply: {reply3[:150]}")
    check("6c: Got a reply", len(reply3) > 5)
    check("6c: Reply mentions 3pm or reschedule",
          any(w in reply3.lower() for w in ["3", "pm", "move", "reschedul", "update",
                                             "change", "shift"]))

    # ── 6d. Non-scheduling message (casual chat) ─────────────────────────
    print("\n  --- 6d. Non-scheduling message ---")
    reply4, trace4 = await run_pipeline(
        state, "Hey, how's it going?",
        "Bob", bob, march2, [])
    print(f"    Reply: {reply4[:150]}")
    check("6d: Got a casual reply", len(reply4) > 3)
    check("6d: Reply is conversational (not scheduling jargon)",
          not any(w in reply4.lower() for w in ["tentative", "appointment_id", "add_pending"]))

    # ── 6e. Boss urgent meeting (high priority) ──────────────────────────
    print("\n  --- 6e. Boss urgent meeting ---")
    reply5, trace5 = await run_pipeline(
        state, "I need an urgent 30-minute meeting with you tomorrow at 10am regarding the server outage.",
        "Alice", alice, march2, [])
    print(f"    Reply: {reply5[:150]}")
    check("6e: Got a reply", len(reply5) > 5)
    check("6e: Reply confirms scheduling",
          any(w in reply5.lower() for w in ["schedul", "10", "am", "confirm", "set",
                                             "pencil", "book", "tentative"]))

    # ── 6f. Buffer-violating request (1pm right after noon meeting) ──────
    print("\n  --- 6f. Buffer violation scenario ---")
    state.calendar.add(title="Noon Meeting", start=datetime(2026, 3, 2, 12, 0),
                       end=datetime(2026, 3, 2, 13, 0), participants=["Alice"])
    reply6, trace6 = await run_pipeline(
        state, "I also need a quick 30-minute check-in right after our noon meeting, so at 1pm sharp.",
        "Alice", alice, march2,
        [{"role": "user", "content": reply5}])
    print(f"    Reply: {reply6[:200]}")
    check("6f: Got a reply", len(reply6) > 5)
    check("6f: Reply addresses the time (1pm or 1:15pm or buffer)",
          any(w in reply6.lower() for w in ["1:00", "1:15", "1 pm", "buffer", "check-in",
                                             "schedul", "right after", "13:00", "13:15"]))

    # ── Summary ──────────────────────────────────────────────────────────
    print(f"\n    Calendar now has {len(state.calendar.list_all())} appointments")
    print(f"    Pending decisions: {len(state.request_store.list_pending_decisions())}")
    print(f"    Cross-persona messages: {len(state.cross_persona_messages)}")
    for a in state.calendar.list_all():
        print(f"      {a.start.strftime('%H:%M')}-{a.end.strftime('%H:%M')} {a.title} [{a.status}] participants={a.participants}")


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    # Sync tests
    test_llm_basic()
    test_llm_priority()
    test_llm_constraints()
    test_llm_explanations()
    test_llm_patterns()

    # Async pipeline test
    asyncio.run(test_pipeline_e2e())

    print("\n" + "=" * 70)
    total = PASS + FAIL
    print(f"RESULTS: {PASS}/{total} passed, {FAIL} failed")
    if FAIL == 0:
        print("ALL LLM TESTS PASSED")
    else:
        print(f"FAILURES: {FAIL}")
    print("=" * 70)

    sys.exit(1 if FAIL > 0 else 0)


if __name__ == "__main__":
    main()
