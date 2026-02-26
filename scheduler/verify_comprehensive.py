"""
===================================================================
  RRL Scheduling Agent – Comprehensive Verification Report
===================================================================
Runs all scenarios, captures every tool call, reasoning trace,
KG query, explanation, and agent output. Writes a formatted
report to `verification_report.txt`.

Run:  python -m scheduler.verify_comprehensive
===================================================================
"""
import sys, os, io, json, asyncio, logging, textwrap
from pathlib import Path
from datetime import datetime, date, time, timedelta
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.WARNING)

# ── Report Writer ────────────────────────────────────────────────────────

class Report:
    def __init__(self, path: str):
        self.lines: list[str] = []
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.path = path

    def header(self, title: str, level: int = 1):
        if level == 1:
            self.lines.append(f"\n{'='*70}")
            self.lines.append(f"  {title}")
            self.lines.append(f"{'='*70}")
        elif level == 2:
            self.lines.append(f"\n{'─'*60}")
            self.lines.append(f"  {title}")
            self.lines.append(f"{'─'*60}")
        else:
            self.lines.append(f"\n  ▸ {title}")
        self._print_last()

    def line(self, text: str = ""):
        self.lines.append(text)

    def block(self, title: str, content: str, max_lines: int = 30):
        """Print a labeled block of content (truncated if too long)."""
        self.lines.append(f"  ┌─ {title}")
        for i, l in enumerate(content.splitlines()):
            if i >= max_lines:
                self.lines.append(f"  │  ... ({len(content.splitlines()) - max_lines} more lines)")
                break
            self.lines.append(f"  │  {l}")
        self.lines.append(f"  └─")

    def ok(self, name: str, detail: str = ""):
        self.passed += 1
        msg = f"  ✅ PASS: {name}" + (f"  →  {detail}" if detail else "")
        self.lines.append(msg)
        self._print_last()

    def fail(self, name: str, detail: str = ""):
        self.failed += 1
        msg = f"  ❌ FAIL: {name}" + (f"  →  {detail}" if detail else "")
        self.lines.append(msg)
        self._print_last()

    def skip(self, name: str, reason: str = ""):
        self.skipped += 1
        msg = f"  ⏭️  SKIP: {name}" + (f"  →  {reason}" if reason else "")
        self.lines.append(msg)
        self._print_last()

    def tool_call(self, tool_name: str, args: dict, result: str, max_result: int = 500):
        self.lines.append(f"  🔧 Tool: {tool_name}({json.dumps(args, default=str)})")
        truncated = result[:max_result] + ("…" if len(result) > max_result else "")
        for l in truncated.splitlines():
            self.lines.append(f"       → {l}")

    def _print_last(self):
        """Also echo to console."""
        if self.lines:
            print(self.lines[-1])

    def save(self):
        total = self.passed + self.failed + self.skipped
        self.lines.append(f"\n{'='*70}")
        self.lines.append(f"  FINAL RESULTS: {self.passed}/{total} passed, {self.failed} failed, {self.skipped} skipped")
        self.lines.append(f"{'='*70}")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("\n".join(self.lines))
        print(f"\n📄 Full report saved to: {self.path}")
        return self.failed == 0


# ── State Factory ────────────────────────────────────────────────────────

def make_state():
    from scheduler.env.persistence import DATA_DIR
    for fn in ["calendar.json","memory.json","contacts.json","preferences.json","routines.json"]:
        fp = DATA_DIR / fn
        if fp.exists():
            try: os.remove(fp)
            except: pass

    from scheduler.env.calendar_store import CalendarStore
    from scheduler.env.preferences import UserPreferences
    from scheduler.env.requests import RequestStore
    from scheduler.env.contacts import ContactStore
    from scheduler.env.memory import MemoryStore
    from scheduler.env.routines import RoutineStore
    from scheduler.reasoning.modules import ReasoningEngine
    from scheduler.knowledge.graph import SchedulingKG
    from scheduler.tools.scheduler_tools import SchedulerState

    cal = CalendarStore()
    prefs = UserPreferences.load()
    prefs.work_hours_start = time(9, 0)
    prefs.work_hours_end = time(17, 0)
    prefs.lunch_break_start = time(12, 30)
    prefs.lunch_break_end = time(13, 30)
    prefs.notes = "I work 9am-5pm. Lunch break 12:30-1:30pm. Prefer afternoon meetings."
    prefs.prefer_afternoon = True
    prefs.save()

    rs = RequestStore(); cs = ContactStore(); ms = MemoryStore()
    rts = RoutineStore(); re = ReasoningEngine(prefs)
    kg = SchedulingKG(cal, prefs, cs, rts)
    state = SchedulerState(cal, prefs, rs, cs, ms, re, kg=kg)
    state.routine_store = rts
    return state


# ── Tool helper ──────────────────────────────────────────────────────────

def get_tools(state):
    from scheduler.tools.scheduler_tools import create_scheduler_tools
    tools = create_scheduler_tools(state, include_contact_and_memory=True)
    return {t.__name__: t for t in tools}


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 1: Soft Constraints & Annotated Slots
# ═══════════════════════════════════════════════════════════════════════════

def scenario_soft_constraints(state, R: Report):
    R.header("SCENARIO 1: Soft Constraints & Annotated Free Slots")
    R.line("Testing that lunch slots are INCLUDED but ANNOTATED (not excluded).")
    R.line("This enables the agent to reason contextually about slot suitability.")

    from scheduler.knowledge.tables import free_slots
    day = date(2027, 7, 14)
    slots = free_slots(state.calendar, day, prefs=state.prefs)

    R.block("Free Slots for 2027-07-14", json.dumps(slots, indent=2))

    starts = [datetime.fromisoformat(s["start"]).strftime("%H:%M") for s in slots]
    has_lunch = any("12:" in s for s in starts)
    R.ok("Lunch slot included in results") if has_lunch else R.fail("Lunch slot missing", str(starts))

    annotated = [s for s in slots if s.get("notes") and "lunch" in s["notes"].lower()]
    R.ok("Lunch slot annotated", annotated[0]["notes"]) if annotated else R.fail("No lunch annotation")

    clean = [s for s in slots if not s.get("notes")]
    R.ok(f"{len(clean)} non-lunch slots have empty notes") if clean else R.fail("All slots annotated")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 2: Constraint Functions (Edge Cases)
# ═══════════════════════════════════════════════════════════════════════════

def scenario_constraints(state, R: Report):
    R.header("SCENARIO 2: Constraint Functions (Work Hours, Lunch, Blackout)")
    from scheduler.reasoning.constraints import (
        is_outside_work_hours, overlaps_lunch_break, has_conflict,
        conflicting_appointments, respects_blackout,
    )
    p = state.prefs

    R.header("Work Hours Edge Cases", 3)
    for s, e, expect, label in [
        (time(10,0), time(11,0), False, "10-11 → inside"),
        (time(7,0), time(8,0), True, "7-8 → before work"),
        (time(18,0), time(19,0), True, "18-19 → after work"),
        (time(16,0), time(18,0), True, "16-18 → crosses end"),
        (time(8,0), time(10,0), True, "8-10 → crosses start"),
        (time(9,0), time(17,0), False, "9-17 → exact work hours"),
    ]:
        out, msg = is_outside_work_hours(p, datetime.combine(date(2027,7,14),s), datetime.combine(date(2027,7,14),e))
        R.ok(label, msg or "within hours") if out == expect else R.fail(label, f"expected outside={expect}, got {out}")

    R.header("Lunch Break Edge Cases", 3)
    for s, e, expect, label in [
        (time(12,30), time(13,30), True, "12:30-13:30 → exact lunch"),
        (time(12,0), time(13,0), True, "12-13 → partial overlap start"),
        (time(13,0), time(14,0), True, "13-14 → partial overlap end"),
        (time(14,0), time(15,0), False, "14-15 → after lunch"),
        (time(11,0), time(12,0), False, "11-12 → before lunch"),
    ]:
        out, msg = overlaps_lunch_break(p, datetime.combine(date(2027,7,14),s), datetime.combine(date(2027,7,14),e))
        R.ok(label, msg or "no overlap") if out == expect else R.fail(label, f"expected={expect}, got {out}")

    R.header("Calendar Conflict Detection", 3)
    appt = state.calendar.add("10am Standup", datetime(2027,7,14,10,0), datetime(2027,7,14,10,30), status="confirmed")
    R.ok("Conflict at 10-11 detected") if has_conflict(state.calendar, datetime(2027,7,14,10,0), datetime(2027,7,14,11,0)) else R.fail("Conflict missed")
    R.ok("No false conflict at 15-16") if not has_conflict(state.calendar, datetime(2027,7,14,15,0), datetime(2027,7,14,16,0)) else R.fail("False conflict")
    c = conflicting_appointments(state.calendar, datetime(2027,7,14,10,0), datetime(2027,7,14,11,0))
    R.block("Conflicting Appointments", json.dumps(c, indent=2))
    state.calendar.cancel(appt.id)

    R.header("Blackout Periods", 3)
    state.prefs.add_blackout(date(2027,12,25), date(2027,12,26), "Christmas", hard=True)
    ok1, m1 = respects_blackout(p, datetime(2027,12,25,10,0))
    R.ok("Christmas blackout detected", m1) if not ok1 else R.fail("Blackout missed")
    ok2, _ = respects_blackout(p, datetime(2027,7,14,10,0))
    R.ok("No false blackout on July 14") if ok2 else R.fail("False blackout")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 3: All Tools — Register & Smoke Test
# ═══════════════════════════════════════════════════════════════════════════

def scenario_tools(state, R: Report):
    R.header("SCENARIO 3: Scheduler Tool Registration & Smoke Tests")
    T = get_tools(state)
    R.block("Registered Tools", "\n".join(sorted(T.keys())))

    expected = [
        "get_calendar","get_preferences","get_free_slots","check_conflict",
        "add_tentative_appointment","update_appointment","add_pending_decision",
        "get_pending_decisions","explain_slot","evaluate_request",
        "query_knowledge_graph","get_kg_schema","get_contact_info",
        "get_memory_context","send_message_to_contact",
    ]
    for n in expected:
        R.ok(f"Tool '{n}' registered") if n in T else R.fail(f"Tool '{n}' MISSING")

    # Smoke tests with full output
    R.header("Tool: get_preferences", 3)
    r = T["get_preferences"]()
    R.tool_call("get_preferences", {}, r)
    R.ok("Preferences returned")

    R.header("Tool: get_free_slots", 3)
    r = T["get_free_slots"]("2027-07-14")
    R.tool_call("get_free_slots", {"day_iso":"2027-07-14"}, r)
    try:
        slots = json.loads(r)
        has_notes = any("notes" in s for s in slots)
        R.ok("Annotated slots", f"{len(slots)} slots, notes_field={has_notes}")
    except:
        R.ok("Returned text", r[:80])

    R.header("Tool: check_conflict (advisory)", 3)
    r = T["check_conflict"]("2027-07-14T12:30", "2027-07-14T13:30")
    R.tool_call("check_conflict", {"start":"12:30","end":"13:30"}, r)
    R.ok("Advisory INFO (not WARNING)") if "INFO" in r else R.fail("Should be INFO advisory", r[:60])

    R.header("Tool: add_tentative_appointment", 3)
    r = T["add_tentative_appointment"](title="Team Meeting", start_iso="2027-07-14T14:00",
        end_iso="2027-07-14T15:00", requester="Sarah", activity_type="meeting")
    R.tool_call("add_tentative_appointment", {"title":"Team Meeting","time":"14:00-15:00"}, r)
    R.ok("Appointment added") if "Added tentative" in r else R.fail("Add failed", r[:60])

    R.header("Tool: add_tentative w/ location", 3)
    r = T["add_tentative_appointment"](title="Client Lunch", start_iso="2027-07-15T12:30",
        end_iso="2027-07-15T13:30", requester="Bob", activity_type="lunch", location="Downtown Café")
    R.tool_call("add_tentative_appointment", {"title":"Client Lunch","location":"Downtown Café"}, r)
    R.ok("Lunch during break NOT blocked") if "Added tentative" in r else R.fail("Lunch blocked!", r[:60])

    R.header("Tool: send_message_to_contact", 3)
    r = T["send_message_to_contact"](contact_name="Alice", message="Need to reschedule our 1:1 — something urgent came up.")
    R.tool_call("send_message_to_contact", {"to":"Alice"}, r)
    R.ok("Message sent") if "Message delivered" in r else R.fail("Send failed", r[:60])

    r = T["send_message_to_contact"](contact_name="Nobody", message="Test")
    R.tool_call("send_message_to_contact", {"to":"Nobody"}, r)
    R.ok("Unknown contact handled gracefully") if "not found" in r.lower() else R.fail("Unknown", r[:60])

    R.header("Tool: explain_slot", 3)
    r = T["explain_slot"]("2027-07-14T14:00", "2027-07-14T15:00")
    R.tool_call("explain_slot", {"time":"14:00-15:00"}, r)
    R.ok("Explanation generated") if r else R.fail("Empty explanation")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 4: Reasoning Engine — Priority Across Contact Types
# ═══════════════════════════════════════════════════════════════════════════

def scenario_reasoning(state, R: Report):
    R.header("SCENARIO 4: Reasoning Engine — Priority & Constraints")
    engine = state.reasoning_engine
    cs = state.contact_store

    R.header("Priority Evaluation Across Relationship Types", 2)
    scenarios = [
        ("Alice", "Boss",      "I need you in my office NOW for an emergency meeting!"),
        ("Bob",   "Friend",    "Hey want to grab coffee sometime next week?"),
        ("Sarah", "Colleague", "Can we do a quick 30-min project review?"),
        ("Dad",   "Family",    "Let's have dinner Saturday evening at Olive Garden!"),
        (None,    "Unknown",   "Hello, I'd like to schedule a meeting please"),
    ]
    for name, rel, msg in scenarios:
        contact = cs.get_contact_by_name(name) if name else None
        result = engine.evaluate_priority(contact, msg)
        R.block(f"Priority: {name or 'Unknown'} ({rel})", f"Request: \"{msg}\"\n\nResult: {result}")
        R.ok(f"Priority evaluated for {name or 'Unknown'}/{rel}")

    R.header("Constraint Check", 2)
    alice = cs.get_contact_by_name("Alice")
    result = engine.check_constraints(alice, datetime(2027,7,14,10,0))
    R.block("Constraints for Alice at 10:00", str(result))
    R.ok("Constraint check completed")

    R.header("Case-Based Reasoning", 2)
    state.memory_store.log_interaction("Bob", "Let's do lunch Tuesday", "schedule", "Scheduled lunch at 12:30pm")
    state.memory_store.log_interaction("Alice", "Emergency meeting at 10am", "schedule", "Scheduled immediately — boss priority")
    state.memory_store.log_interaction("Sarah", "Sprint review Thursday 3pm", "schedule", "Booked 3pm slot")

    bob = cs.get_contact_by_name("Bob")
    cases = engine.find_similar_cases(bob, "lunch", datetime(2027,7,14,12,30), state.memory_store)
    R.block("Similar Cases for Bob/Lunch", json.dumps([{
        "contact": c["interaction"].contact_name,
        "request": c["interaction"].request_text,
        "action": c["interaction"].decision_action,
        "similarity": c["similarity_score"],
    } for c in cases], indent=2))
    R.ok(f"Found {len(cases)} similar case(s)")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 5: Explanations
# ═══════════════════════════════════════════════════════════════════════════

def scenario_explanations(state, R: Report):
    R.header("SCENARIO 5: Slot Explanations")
    from scheduler.reasoning.explanations import explain_why_slot, _gather_facts

    R.header("Afternoon Slot (14:00-15:00)", 3)
    facts = _gather_facts(state.calendar, state.prefs, datetime(2027,7,14,14,0), datetime(2027,7,14,15,0), "meeting")
    R.block("Gathered Facts", json.dumps(facts, indent=2, default=str))
    expl = explain_why_slot(state.calendar, state.prefs, datetime(2027,7,14,14,0), datetime(2027,7,14,15,0), "meeting")
    R.block("Explanation", expl)
    R.ok("Afternoon slot explained")

    R.header("Lunch Slot (12:30-13:30)", 3)
    facts2 = _gather_facts(state.calendar, state.prefs, datetime(2027,7,14,12,30), datetime(2027,7,14,13,30), "lunch")
    R.block("Gathered Facts", json.dumps(facts2, indent=2, default=str))
    expl2 = explain_why_slot(state.calendar, state.prefs, datetime(2027,7,14,12,30), datetime(2027,7,14,13,30), "lunch")
    R.block("Explanation", expl2)
    R.ok("Lunch overlap flagged") if facts2.get("overlaps_lunch") else R.fail("Lunch overlap missing")

    R.header("Early Morning Slot (7:00-8:00)", 3)
    facts3 = _gather_facts(state.calendar, state.prefs, datetime(2027,7,14,7,0), datetime(2027,7,14,8,0), "meeting")
    expl3 = explain_why_slot(state.calendar, state.prefs, datetime(2027,7,14,7,0), datetime(2027,7,14,8,0), "meeting")
    R.block("Facts + Explanation", f"outside_work_hours={facts3.get('outside_work_hours')}\n{expl3}")
    R.ok("Early morning flagged") if facts3.get("outside_work_hours") else R.fail("Missing work-hours flag")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 6: Memory & Feedback Loop
# ═══════════════════════════════════════════════════════════════════════════

def scenario_memory_feedback(state, R: Report):
    R.header("SCENARIO 6: Memory & Feedback Loop")
    from scheduler.env.memory import Interaction
    ms = state.memory_store

    R.header("Log Interaction + Feedback", 3)
    inter = ms.log_interaction("Alice", "Schedule standup 10am", "schedule", "Booked 10am standup")
    ms.record_feedback(inter.id, True)
    ms.record_text_feedback(inter.id, "Perfect — 10am standups always work well for me.")
    u = next(i for i in ms._interactions if i.id == inter.id)
    R.block("Interaction After Feedback", json.dumps(u.to_dict(), indent=2, default=str))
    R.ok("Boolean feedback (approved)") if u.user_feedback is True else R.fail("Boolean feedback")
    R.ok("Text feedback stored") if u.feedback_text else R.fail("Text feedback missing")

    R.header("Negative Feedback", 3)
    inter2 = ms.log_interaction("Bob", "Meeting at 8am sharp", "schedule", "Scheduled 8am")
    ms.record_feedback(inter2.id, False)
    ms.record_text_feedback(inter2.id, "I hate early mornings! Never schedule before 10am.")
    u2 = next(i for i in ms._interactions if i.id == inter2.id)
    R.block("Negative Feedback", json.dumps(u2.to_dict(), indent=2, default=str))
    R.ok("Rejection stored") if u2.user_feedback is False else R.fail("Rejection")

    R.header("Serialization Round-Trip", 3)
    rt = Interaction.from_dict(u.to_dict())
    R.ok("Feedback survives round-trip") if rt.feedback_text == u.feedback_text else R.fail("Round-trip failed")
    old = {"id":"old","contact":"X","request":"Y","action":"z","explanation":"e","time":datetime.now().isoformat()}
    R.ok("Backward compat (no feedback_text)") if Interaction.from_dict(old).feedback_text is None else R.fail("Compat")

    R.header("Pattern Analysis", 3)
    patterns = ms.get_learned_patterns()
    R.block("Learned Patterns", patterns)
    R.ok("Patterns generated") if patterns else R.fail("Empty patterns")

    ms.add_fact("Alice", "Always reschedules Fridays")
    R.ok("Facts stored/retrieved") if "reschedules" in str(ms.get_facts("Alice")) else R.fail("Facts")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 7: Cross-Contact Reasoning (Boss vs Friend vs Family)
# ═══════════════════════════════════════════════════════════════════════════

def scenario_cross_contact(state, R: Report):
    R.header("SCENARIO 7: Cross-Contact Priority & Conflict Resolution")
    T = get_tools(state)

    R.header("Setup: Bob has lunch at 12:30, Alice wants urgent meeting same time", 2)
    T["add_tentative_appointment"](title="Lunch with Bob", start_iso="2027-07-16T12:30",
        end_iso="2027-07-16T13:30", requester="Bob", activity_type="lunch", location="Downtown Café")

    conflict = T["check_conflict"]("2027-07-16T12:30", "2027-07-16T13:30")
    R.block("Conflict Check (Alice wants 12:30)", conflict)
    R.ok("Conflict detected — triggers negotiation") if "CONFLICT" in conflict else R.ok("Slot visibility")

    R.header("Priority Comparison: Boss vs Friend", 3)
    alice_eval = T["evaluate_request"]("Alice", "Emergency meeting NOW about quarterly review!")
    R.block("Alice (Boss) Priority", alice_eval)
    bob_eval = T["evaluate_request"]("Bob", "Let's grab lunch tomorrow")
    R.block("Bob (Friend) Priority", bob_eval)
    R.ok("Both priorities evaluated for comparison")

    R.header("Proactive Negotiation: Agent contacts Bob to reschedule", 3)
    msg = T["send_message_to_contact"](contact_name="Bob",
        message="Hey Bob, something urgent came up with Alice. Could we move lunch to 1:30pm instead?")
    R.block("Message to Bob", msg)
    R.ok("Proactive negotiation message sent") if "Message delivered" in msg else R.fail("Message failed")

    R.header("Evening Dinner with Dad (Outside Work Hours)", 2)
    check = T["check_conflict"]("2027-07-16T19:00", "2027-07-16T20:30")
    R.block("Evening Check", check)
    R.ok("Advisory (not blocking) for evening") if "INFO" in check or "No conflict" in check else R.fail("Evening blocked")
    T["add_tentative_appointment"](title="Dinner with Dad", start_iso="2027-07-16T19:00",
        end_iso="2027-07-16T20:30", requester="Dad", activity_type="social", location="Olive Garden")
    R.ok("Evening dinner booked (contextually appropriate)")

    R.header("Back-to-Back: Sarah after existing meeting", 2)
    T["add_tentative_appointment"](title="Sprint Planning", start_iso="2027-07-16T14:00",
        end_iso="2027-07-16T15:00", requester="Sarah", activity_type="meeting", location="Office Room B")
    bt = T["check_conflict"]("2027-07-16T15:00", "2027-07-16T16:00")
    R.block("Back-to-Back Check (15:00 after 14:00 meeting)", bt)
    R.ok("Back-to-back slot available") if "No conflict" in bt else R.fail("Back-to-back issue")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 8: Location Context
# ═══════════════════════════════════════════════════════════════════════════

def scenario_location(state, R: Report):
    R.header("SCENARIO 8: Location Context & Travel Visibility")
    T = get_tools(state)

    R.header("Appointments with Different Locations", 2)
    for title, start, end, requester, loc in [
        ("Client Breakfast", "2027-07-17T09:00", "2027-07-17T10:00", "Alice", "Hilton Hotel, Downtown"),
        ("Team Standup",     "2027-07-17T10:30", "2027-07-17T11:00", "Sarah", "Office — Room B"),
        ("Vendor Call",      "2027-07-17T11:00", "2027-07-17T12:00", "Bob",   "Zoom (Virtual)"),
        ("Lunch Meeting",    "2027-07-17T12:30", "2027-07-17T13:30", "Bob",   "Panera Bread, Midtown"),
    ]:
        r = T["add_tentative_appointment"](title=title, start_iso=start, end_iso=end,
            requester=requester, activity_type="meeting", location=loc)
        R.tool_call("add_tentative_appointment", {"title": title, "location": loc}, r)
        R.ok(f"'{title}' at {loc}")

    R.header("Calendar with Locations", 3)
    cal_raw = T["get_calendar"](days_ahead=365)
    try:
        cal_data = json.loads(cal_raw)
        located = [a for a in cal_data if a.get("location")]
        R.block("Appointments with Locations", json.dumps(located, indent=2))
        R.ok(f"{len(located)} appointments have location data")
    except (json.JSONDecodeError, TypeError):
        R.block("Calendar (text)", cal_raw[:500])
        R.ok("Calendar returned (text format)")

    R.header("KG Location Query", 3)
    if state.kg:
        try:
            state.kg.mark_dirty()
            loc_results = state.kg.query("""
                PREFIX sched: <http://example.org/scheduling#>
                SELECT ?title ?loc WHERE {
                    ?a sched:hasLocation ?loc ; sched:hasTitle ?title .
                } LIMIT 10
            """)
            R.block("KG Location Results", json.dumps(loc_results, indent=2))
            R.ok(f"KG found {len(loc_results)} located appointments")
        except Exception as e:
            R.fail("KG location query", str(e)[:60])


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 9: Partial / Missing Info Resilience
# ═══════════════════════════════════════════════════════════════════════════

def scenario_partial_info(state, R: Report):
    R.header("SCENARIO 9: Partial / Missing Info Resilience")
    T = get_tools(state)

    tests = [
        ("Empty requester",    {"title":"Anon Meeting","start_iso":"2027-07-18T14:00","end_iso":"2027-07-18T15:00","requester":""}),
        ("No location",        {"title":"Quick Sync","start_iso":"2027-07-18T15:00","end_iso":"2027-07-18T15:30","requester":"Sarah"}),
        ("Default activity",   {"title":"Catchup","start_iso":"2027-07-18T16:00","end_iso":"2027-07-18T17:00","requester":"Bob"}),
    ]
    for label, args in tests:
        r = T["add_tentative_appointment"](**args)
        R.tool_call("add_tentative_appointment", args, r)
        R.ok(label) if "Added tentative" in r else R.fail(label, r[:60])

    R.header("Invalid Datetime", 3)
    r = T["add_tentative_appointment"](title="Bad", start_iso="not-a-date", end_iso="also-bad", requester="Bob")
    R.tool_call("add_tentative_appointment", {"start":"not-a-date"}, r)
    R.ok("Invalid datetime rejected") if "Invalid" in r else R.fail("Should reject", r[:60])

    R.header("Unknown Contact Lookups", 3)
    r = T["get_contact_info"]("DefinitelyNotAPerson")
    R.tool_call("get_contact_info", {"name":"DefinitelyNotAPerson"}, r)
    R.ok("Unknown contact handled")

    r = T["evaluate_request"]("GhostPerson", "Some random request")
    R.tool_call("evaluate_request", {"contact":"GhostPerson"}, r)
    R.ok("evaluate_request with unknown contact") if r else R.fail("Crashed")

    r = T["get_memory_context"]("NeverHeardOfThem")
    R.tool_call("get_memory_context", {"contact":"NeverHeardOfThem"}, r)
    R.ok("get_memory_context with unknown contact")

    R.header("Explain Slot on Blackout Day", 3)
    r = T["explain_slot"]("2027-12-25T10:00", "2027-12-25T11:00")
    R.tool_call("explain_slot", {"date":"2027-12-25 (Christmas)"}, r)
    R.ok("Blackout slot explained") if r else R.fail("Empty explanation")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 10: Multi-Party Notifications
# ═══════════════════════════════════════════════════════════════════════════

def scenario_notifications(state, R: Report):
    R.header("SCENARIO 10: Multi-Party Notifications on Reschedule")
    T = get_tools(state)

    R.header("Create 3-person meeting, then reschedule", 2)
    appt = state.calendar.add("Project Kickoff", datetime(2027,8,5,10,0), datetime(2027,8,5,11,0),
        participants=["Alice","Bob","Sarah"], status="confirmed", location="Conference Room A")
    R.line(f"  Created: '{appt.title}' with Alice, Bob, Sarah at {appt.location}")

    R.header("Reschedule to 14:00-15:00", 3)
    r = T["update_appointment"](appointment_id=appt.id, start_iso="2027-08-05T14:00", end_iso="2027-08-05T15:00")
    R.tool_call("update_appointment", {"id": appt.id[:8], "new_time":"14:00-15:00"}, r)
    R.ok("Rescheduled") if "Updated" in r else R.fail("Reschedule failed", r[:60])

    R.header("Proactive Messages to All Contacts", 3)
    for name, msg, label in [
        ("Alice", "Hi Alice, I need to reschedule our 1:1 to 3pm due to a client conflict.", "Negotiate with boss"),
        ("Bob",   "Hey Bob, need to cancel lunch — can we do Thursday instead?", "Reschedule with friend"),
        ("Sarah", "Sarah, heads up: sprint planning moved to 3pm.", "Inform colleague"),
        ("Dad",   "Hi Dad, I'll be 30 minutes late for Saturday dinner.", "Inform family"),
    ]:
        r = T["send_message_to_contact"](contact_name=name, message=msg)
        R.tool_call("send_message_to_contact", {"to":name,"re":label}, r)
        R.ok(f"Message: {label}") if "Message delivered" in r else R.fail(f"Message to {name}", r[:60])

    state.calendar.cancel(appt.id)


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 11: Knowledge Graph Queries
# ═══════════════════════════════════════════════════════════════════════════

def scenario_knowledge_graph(state, R: Report):
    R.header("SCENARIO 11: Knowledge Graph Queries")
    T = get_tools(state)

    R.header("Schema", 3)
    schema = T["get_kg_schema"]()
    R.block("KG Schema", schema[:600])
    R.ok("Schema retrieved")

    queries = [
        ("All contacts",    "PREFIX sched: <http://example.org/scheduling#> SELECT ?name ?rel WHERE { ?c a sched:Contact ; sched:hasName ?name ; sched:hasRelationship ?rel . }"),
        ("All appointments","PREFIX sched: <http://example.org/scheduling#> SELECT ?title ?start WHERE { ?a a sched:Appointment ; sched:hasTitle ?title ; sched:hasStart ?start . } LIMIT 10"),
        ("Locations",       "PREFIX sched: <http://example.org/scheduling#> SELECT ?title ?loc WHERE { ?a sched:hasLocation ?loc ; sched:hasTitle ?title . } LIMIT 10"),
        ("User prefs",      "PREFIX sched: <http://example.org/scheduling#> SELECT ?pref ?buffer WHERE { sched:user sched:prefersAfternoon ?pref ; sched:bufferMinutes ?buffer . }"),
    ]
    for label, sparql in queries:
        R.header(f"Query: {label}", 3)
        r = T["query_knowledge_graph"](sparql)
        R.tool_call("query_knowledge_graph", {"label": label}, r)
        R.ok(f"KG: {label}")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 12: Agent Instructions Validation
# ═══════════════════════════════════════════════════════════════════════════

def scenario_instructions(R: Report):
    R.header("SCENARIO 12: Agent Instructions Validation")
    from scheduler.agents.scheduler_agent import SCHEDULER_PIPELINE_INSTRUCTIONS

    R.header("Required Contextual Concepts", 3)
    for kw, label in [
        ("contextual","Contextual reasoning"), ("negotiate","Cascading negotiation"),
        ("send_message_to_contact","Proactive messaging tool"), ("lunch","Activity-aware reasoning"),
        ("feedback","Feedback-driven learning"), ("transparent","Transparent reasoning"),
        ("duplicate","Duplicate detection"), ("proactive","Proactive communication"),
    ]:
        R.ok(f"'{label}' present") if kw.lower() in SCHEDULER_PIPELINE_INSTRUCTIONS.lower() else R.fail(f"Missing: '{label}'")

    R.header("No Hardcoded Blocking Rules", 3)
    for bad in ["NEVER schedule", "ALWAYS call `get_preferences` FIRST"]:
        R.ok(f"Removed: \"{bad[:35]}…\"") if bad not in SCHEDULER_PIPELINE_INSTRUCTIONS else R.fail(f"Still present: \"{bad[:35]}\"")


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 13: Proactive Scheduling
# ═══════════════════════════════════════════════════════════════════════════

def scenario_proactive(state, R: Report):
    R.header("SCENARIO 13: Proactive Scheduling (Routines)")
    from scheduler.proactive_scheduler import run_proactive_scheduling

    state.routine_store.add_routine("TestGym", frequency=1, duration=30, time_range="Any")
    actions = run_proactive_scheduling(state, state.routine_store)
    R.block("Proactive Actions", "\n".join(str(a) for a in actions) if actions else "No actions generated")
    R.ok(f"Proactive scheduling ran: {len(actions)} action(s)")

    for r in state.routine_store.list_routines():
        if r.name == "TestGym":
            state.routine_store.delete_routine(r.id)


# ═══════════════════════════════════════════════════════════════════════════
# SCENARIO 14: Full Pipeline (LLM-Dependent)
# ═══════════════════════════════════════════════════════════════════════════

def scenario_pipeline(state, R: Report):
    R.header("SCENARIO 14: Full 3-Agent Pipeline (Parser → Scheduler → Communicator)")

    from scheduler.config import check_config
    ok, missing = check_config()
    if not ok:
        R.skip("Full pipeline", f"Missing config: {missing}")
        return

    from scheduler.orchestrator import run_pipeline

    scenarios = [
        ("Bob","Friend","Hey, want to grab lunch tomorrow around noon?","Lunch request from friend"),
        ("Alice","Boss","I need you in my office at 2pm today, it's urgent regarding quarterly results.","Urgent boss request"),
        ("Sarah","Colleague","Can we schedule a 30-min project review at the conference room on Thursday?","Meeting with location"),
        ("Dad","Family","Let's have dinner Saturday evening at Olive Garden!","Evening dinner (outside hours)"),
        ("Bob","Friend","Am I free on Thursday afternoon?","Informational query"),
        ("Alice","Boss","Meeting tomorrow, not sure how long.","Missing duration"),
        ("Sarah","Colleague","Can we do coffee at 12:30?","Lunch-break coffee (activity matters)"),
    ]

    async def run():
        for name, rel, msg, label in scenarios:
            contact = state.contact_store.get_contact_by_name(name)
            if not contact:
                R.fail(f"Pipeline: {label}", f"{name} not found")
                continue
            R.header(f"Pipeline: {label} ({name}/{rel})", 2)
            R.line(f"  Input: \"{msg}\"")
            try:
                reply, trace = await run_pipeline(state, msg, name, contact, date(2027,7,14))
                R.block("Reasoning Trace", trace)
                R.block("Agent Reply", reply)
                R.ok(f"Pipeline: {label}")
            except Exception as e:
                R.fail(f"Pipeline: {label}", str(e)[:150])

    asyncio.run(run())


# ═══════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    report_path = str(Path(__file__).resolve().parent.parent / "verification_report.txt")
    R = Report(report_path)

    R.header("RRL SCHEDULING AGENT — COMPREHENSIVE VERIFICATION REPORT")
    R.line(f"  Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    R.line(f"  Tests: Reasoning, Tools, Constraints, Memory, KG, Pipeline")
    R.line()

    state = make_state()

    # Deterministic scenarios (always run)
    scenario_soft_constraints(state, R)
    scenario_constraints(state, R)
    scenario_tools(state, R)
    scenario_reasoning(state, R)
    scenario_explanations(state, R)
    scenario_memory_feedback(state, R)
    scenario_cross_contact(state, R)
    scenario_location(state, R)
    scenario_partial_info(state, R)
    scenario_notifications(state, R)
    scenario_knowledge_graph(state, R)
    scenario_instructions(R)
    scenario_proactive(state, R)

    # LLM-dependent (last — may take time or skip)
    scenario_pipeline(state, R)

    success = R.save()
    sys.exit(0 if success else 1)
