#!/usr/bin/env python3
"""
Comprehensive test suite for ALL reasoning capabilities in RRL-Scheduler.

Covers 10 reasoning categories:
  1. Constraint Satisfaction (conflicts, buffers, blackouts, work hours, lunch)
  2. Priority-Based Conflict Resolution (deterministic fallback)
  3. Case-Based Reasoning (similar case retrieval)
  4. Temporal Reasoning (free slots, interval logic)
  5. Spatial Reasoning (haversine, nearby events)
  6. Knowledge Graph / SPARQL (ontology queries)
  7. Memory & Pattern Learning (interaction history, pattern detection)
  8. Explanation Generation (template-based slot explanations)
  9. Proactive Rescheduling (freed-slot auto-scheduling)
  10. Fast Path Decision Logic (deterministic scheduling bypass)

All tests are deterministic (no LLM / external API calls).
"""
import os
import sys
import json
from datetime import datetime, date, time, timedelta

sys.path.insert(0, os.path.dirname(__file__))

from scheduler.env.persistence import DATA_DIR

# ── Helpers ──────────────────────────────────────────────────────────────────

PASS = 0
FAIL = 0

def _clean():
    for f in ["calendar.json", "memory.json", "contacts.json",
              "preferences.json", "routines.json"]:
        p = DATA_DIR / f
        if p.exists():
            os.remove(p)


def _prefs(**overrides):
    from scheduler.env.preferences import UserPreferences
    _clean()
    p = UserPreferences(
        prefer_afternoon=True,
        default_buffer_minutes=15,
        work_hours_start=time(9, 0),
        work_hours_end=time(17, 0),
        lunch_break_start=time(12, 30),
        lunch_break_end=time(13, 30),
        autonomous_scheduling=True,
    )
    for k, v in overrides.items():
        setattr(p, k, v)
    p.save()
    return p


def _state():
    from scheduler.env.calendar_store import CalendarStore
    from scheduler.env.requests import RequestStore
    from scheduler.env.contacts import ContactStore
    from scheduler.env.memory import MemoryStore
    from scheduler.env.routines import RoutineStore
    from scheduler.reasoning.modules import ReasoningEngine
    from scheduler.knowledge.graph import SchedulingKG
    from scheduler.tools.scheduler_tools import SchedulerState

    prefs = _prefs()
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
# 1. CONSTRAINT SATISFACTION
# ═══════════════════════════════════════════════════════════════════════════════

def test_constraint_satisfaction():
    print("\n" + "=" * 70)
    print("1. CONSTRAINT SATISFACTION")
    print("=" * 70)

    from scheduler.reasoning.constraints import (
        has_conflict, conflicting_appointments, meets_buffer_requirement,
        with_buffer, respects_blackout, is_outside_work_hours, overlaps_lunch_break,
    )

    state = _state()
    march2 = datetime(2026, 3, 2)

    # Add some appointments
    a1 = state.calendar.add(title="Team Standup", start=march2.replace(hour=10),
                            end=march2.replace(hour=11), participants=["Sarah"])
    a2 = state.calendar.add(title="Lunch with Bob", start=march2.replace(hour=12, minute=30),
                            end=march2.replace(hour=13, minute=30), participants=["Bob"],
                            activity_type="social")

    # 1a. Conflict detection
    check("Direct overlap detected",
          has_conflict(state.calendar, march2.replace(hour=10, minute=30),
                       march2.replace(hour=11, minute=30)))
    check("No conflict in clear slot",
          not has_conflict(state.calendar, march2.replace(hour=14),
                           march2.replace(hour=15)))
    check("Exclude self from conflict",
          not has_conflict(state.calendar, march2.replace(hour=10),
                           march2.replace(hour=11), exclude_appointment_id=a1.id))

    # 1b. Conflicting appointments list
    conflicts = conflicting_appointments(state.calendar,
                                         march2.replace(hour=10, minute=30),
                                         march2.replace(hour=11, minute=30))
    check("Conflicting list returns correct appointment",
          len(conflicts) == 1 and conflicts[0]["title"] == "Team Standup")

    # 1c. Buffer requirement
    check("Buffer violated (adjacent to 10-11 meeting)",
          not meets_buffer_requirement(state.calendar,
                                       march2.replace(hour=11),
                                       march2.replace(hour=12), 15))
    check("Buffer satisfied (15 min gap)",
          meets_buffer_requirement(state.calendar,
                                   march2.replace(hour=11, minute=15),
                                   march2.replace(hour=12), 15))

    # 1d. with_buffer helper
    buf_start, buf_end = with_buffer(march2.replace(hour=14), march2.replace(hour=15), 15)
    check("with_buffer expands correctly",
          buf_start == march2.replace(hour=13, minute=45) and
          buf_end == march2.replace(hour=15, minute=15))

    # 1e. Blackout
    state.prefs.add_blackout(date(2026, 3, 5), date(2026, 3, 7), "Vacation", hard=True)
    state.prefs.add_blackout(date(2026, 3, 10), date(2026, 3, 10), "Prefer off", hard=False)
    blacked, reason = respects_blackout(state.prefs, datetime(2026, 3, 6))
    check("Hard blackout detected", not blacked, f"got ok={blacked}")
    ok_soft, _ = respects_blackout(state.prefs, datetime(2026, 3, 10), hard_only=True)
    check("Soft blackout ignored with hard_only=True", ok_soft)
    ok_clear, _ = respects_blackout(state.prefs, datetime(2026, 3, 2))
    check("Non-blackout date passes", ok_clear)

    # 1f. Work hours
    outside, msg = is_outside_work_hours(state.prefs,
                                          march2.replace(hour=8),
                                          march2.replace(hour=9))
    check("Before work hours flagged", outside)
    inside, _ = is_outside_work_hours(state.prefs,
                                       march2.replace(hour=10),
                                       march2.replace(hour=11))
    check("Within work hours passes", not inside)
    after, _ = is_outside_work_hours(state.prefs,
                                      march2.replace(hour=17, minute=30),
                                      march2.replace(hour=18, minute=30))
    check("After work hours flagged", after)

    # 1g. Lunch break
    lunch, _ = overlaps_lunch_break(state.prefs,
                                     march2.replace(hour=12),
                                     march2.replace(hour=13))
    check("Lunch overlap detected", lunch)
    no_lunch, _ = overlaps_lunch_break(state.prefs,
                                        march2.replace(hour=14),
                                        march2.replace(hour=15))
    check("Non-lunch slot passes", not no_lunch)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. PRIORITY-BASED CONFLICT RESOLUTION
# ═══════════════════════════════════════════════════════════════════════════════

def test_priority_reasoning():
    print("\n" + "=" * 70)
    print("2. PRIORITY-BASED CONFLICT RESOLUTION")
    print("=" * 70)

    from scheduler.reasoning.modules import ReasoningEngine

    state = _state()
    engine = state.reasoning_engine

    alice = state.contact_store.get_contact_by_name("Alice")  # Boss
    bob = state.contact_store.get_contact_by_name("Bob")      # Friend
    sarah = state.contact_store.get_contact_by_name("Sarah")  # Colleague
    dad = state.contact_store.get_contact_by_name("Dad")      # Family

    # Boss => Critical
    p = engine._evaluate_priority_fallback(alice, "Can we meet tomorrow?")
    check("Boss -> Critical", "Critical" in p, f"got: {p}")

    # Friend => Low
    p = engine._evaluate_priority_fallback(bob, "Wanna grab coffee?")
    check("Friend -> Low", "Low" in p, f"got: {p}")

    # Colleague => Medium (default)
    p = engine._evaluate_priority_fallback(sarah, "Project sync tomorrow?")
    check("Colleague -> Medium", "Medium" in p, f"got: {p}")

    # Family => Medium (default, not in special list)
    p = engine._evaluate_priority_fallback(dad, "Can we catch up?")
    check("Family -> Medium", "Medium" in p, f"got: {p}")

    # Urgency keywords override
    p = engine._evaluate_priority_fallback(bob, "URGENT: need to talk ASAP")
    check("Urgency keywords -> Critical override", "Critical" in p, f"got: {p}")

    # Unknown sender
    p = engine._evaluate_priority_fallback(None, "Hello?")
    check("Unknown sender -> Medium", "Medium" in p, f"got: {p}")


# ═══════════════════════════════════════════════════════════════════════════════
# 3. CASE-BASED REASONING
# ═══════════════════════════════════════════════════════════════════════════════

def test_case_based_reasoning():
    print("\n" + "=" * 70)
    print("3. CASE-BASED REASONING")
    print("=" * 70)

    state = _state()
    engine = state.reasoning_engine
    bob = state.contact_store.get_contact_by_name("Bob")

    # Log some interactions for Bob
    ts_mon_2pm = datetime(2026, 3, 2, 14, 0)
    ts_tue_3pm = datetime(2026, 3, 3, 15, 0)
    ts_mon_10am = datetime(2026, 3, 2, 10, 0)

    i1 = state.memory_store.log_interaction("Bob", "Lunch Monday?", "schedule",
                                             "Scheduled lunch")
    i1.timestamp = ts_mon_2pm
    i1.user_feedback = True

    i2 = state.memory_store.log_interaction("Bob", "Coffee Tuesday?", "schedule",
                                             "Scheduled coffee")
    i2.timestamp = ts_tue_3pm
    i2.user_feedback = True

    i3 = state.memory_store.log_interaction("Sarah", "Meeting Monday?", "schedule",
                                             "Scheduled meeting")
    i3.timestamp = ts_mon_10am

    # Find similar cases for Bob on a Monday at 2pm
    cases = engine.find_similar_cases(
        contact=bob,
        activity_type="social",
        proposed_time=datetime(2026, 3, 9, 14, 0),  # Next Monday 2pm
        memory_store=state.memory_store,
    )

    check("Found similar cases for Bob", len(cases) > 0)
    check("Most similar case is Bob's Monday 2pm",
          cases[0]["interaction"].contact_name == "Bob" if cases else False)
    check("Similarity score > 0 for contact match",
          cases[0]["similarity_score"] >= 3 if cases else False,
          f"score={cases[0]['similarity_score']}" if cases else "no cases")

    # Verify day-of-week matching boosts score
    mon_cases = [c for c in cases if c["features"].get("day_match")]
    check("Day-of-week match detected",
          len(mon_cases) > 0)

    # No history for unknown contact
    empty = engine.find_similar_cases(None, "meeting", None, state.memory_store)
    check("No cases for unknown contact", len(empty) == 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. TEMPORAL REASONING (Free Slots / Interval Logic)
# ═══════════════════════════════════════════════════════════════════════════════

def test_temporal_reasoning():
    print("\n" + "=" * 70)
    print("4. TEMPORAL REASONING (Free Slots / Intervals)")
    print("=" * 70)

    from scheduler.knowledge.tables import appointments_table, free_slots

    state = _state()
    march2 = datetime(2026, 3, 2)

    # Add appointments: 10-11, 14-15
    state.calendar.add(title="Morning Meeting", start=march2.replace(hour=10),
                       end=march2.replace(hour=11))
    state.calendar.add(title="Afternoon Review", start=march2.replace(hour=14),
                       end=march2.replace(hour=15))

    # appointments_table
    table = appointments_table(state.calendar,
                               march2.replace(hour=0), march2.replace(hour=23, minute=59))
    check("appointments_table returns 2 rows", len(table) == 2)
    check("Table rows have required keys",
          all(k in table[0] for k in ["id", "title", "start", "end"]))

    # free_slots
    slots = free_slots(state.calendar, march2.date(), prefs=state.prefs)
    slot_starts = [s["start"] for s in slots]
    check("Free slots computed", len(slots) > 0)

    # 9-10 should be free
    has_9am = any("09:00" in s for s in slot_starts)
    check("9:00-10:00 slot available", has_9am)

    # 10-11 should NOT be free (busy)
    has_10am = any("T10:00" in s for s in slot_starts)
    check("10:00-11:00 slot NOT available (busy)", not has_10am)

    # 11-12 should be free
    has_11am = any("T11:00" in s for s in slot_starts)
    check("11:00-12:00 slot available", has_11am)

    # Lunch overlap annotation
    lunch_slots = [s for s in slots if "lunch" in s.get("notes", "").lower()]
    check("Lunch-overlap slots annotated", len(lunch_slots) > 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 5. SPATIAL REASONING
# ═══════════════════════════════════════════════════════════════════════════════

def test_spatial_reasoning():
    print("\n" + "=" * 70)
    print("5. SPATIAL REASONING (Haversine / Distance)")
    print("=" * 70)

    from scheduler.tools.location import _haversine_km, travel_distance

    # Chicago downtown to O'Hare (~25 km)
    chi_loop = {"lat": 41.8781, "lon": -87.6298}
    ohare = {"lat": 41.9742, "lon": -87.9073}

    dist = _haversine_km(chi_loop["lat"], chi_loop["lon"],
                         ohare["lat"], ohare["lon"])
    check("Haversine: Chicago Loop to O'Hare ~20-30 km",
          20 < dist < 30, f"got {dist:.1f} km")

    # Same point => 0
    zero = _haversine_km(41.8781, -87.6298, 41.8781, -87.6298)
    check("Haversine: same point = 0 km", zero < 0.01)

    # travel_distance with haversine fallback (no API key)
    td = travel_distance(chi_loop, ohare)
    check("travel_distance returns distance_km",
          "distance_km" in td and td["distance_km"] > 0)
    check("travel_distance returns travel_time_min",
          "travel_time_min" in td and td["travel_time_min"] > 0)
    check("Fallback mode is haversine_estimate",
          td["mode"] == "haversine_estimate")


# ═══════════════════════════════════════════════════════════════════════════════
# 6. KNOWLEDGE GRAPH / SPARQL
# ═══════════════════════════════════════════════════════════════════════════════

def test_knowledge_graph():
    print("\n" + "=" * 70)
    print("6. KNOWLEDGE GRAPH / SPARQL")
    print("=" * 70)

    state = _state()
    march2 = datetime(2026, 3, 2)

    # Add data
    appt = state.calendar.add(title="Board Meeting", start=march2.replace(hour=10),
                               end=march2.replace(hour=11), participants=["Alice"],
                               priority="high", activity_type="work_meeting")
    state.kg.mark_dirty()

    # 6a. Query all appointments
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        SELECT ?title WHERE { ?a a sched:Appointment ; sched:hasTitle ?title . }
    """)
    titles = [r["title"] for r in rows]
    check("SPARQL: found appointment by title", "Board Meeting" in titles)

    # 6b. Query contacts by relationship (Boss)
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        SELECT ?name WHERE {
            ?c a sched:Contact ; sched:hasName ?name ; sched:hasRelationship sched:Boss .
        }
    """)
    names = [r["name"] for r in rows]
    check("SPARQL: Alice is Boss", "Alice" in names)

    # 6c. Query priority hierarchy
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        SELECT ?higher ?lower WHERE {
            ?higher sched:higherThan ?lower .
        }
    """)
    check("SPARQL: priority hierarchy has entries", len(rows) >= 3)
    pairs = [(r["higher"].split("#")[-1], r["lower"].split("#")[-1]) for r in rows]
    check("SPARQL: Critical > High",
          ("Critical", "High") in pairs, f"pairs={pairs}")
    check("SPARQL: High > Medium",
          ("High", "Medium") in pairs)

    # 6d. Query user preferences
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        SELECT ?buffer WHERE {
            ?u a sched:UserPreference ; sched:bufferMinutes ?buffer .
        }
    """)
    check("SPARQL: buffer minutes = 15",
          len(rows) > 0 and rows[0]["buffer"] == 15,
          f"got {rows}")

    # 6e. Describe a contact
    alice = state.contact_store.get_contact_by_name("Alice")
    desc = state.kg.describe(f"http://example.org/scheduling/contact/{alice.id}")
    pred_names = [p["p"].split("#")[-1] for p in desc["predicates"]]
    check("Describe: contact has hasName predicate", "hasName" in pred_names)
    check("Describe: contact has hasRelationship predicate", "hasRelationship" in pred_names)

    # 6f. Activity type taxonomy
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?sub WHERE { ?sub rdfs:subClassOf sched:ActivityType . }
    """)
    subtypes = [r["sub"].split("#")[-1] for r in rows]
    check("Ontology: Meeting subclass of ActivityType", "Meeting" in subtypes)
    check("Ontology: Social subclass of ActivityType", "Social" in subtypes)
    check("Ontology: Medical subclass of ActivityType", "Medical" in subtypes)

    # 6g. Relationship taxonomy
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?sub WHERE { ?sub rdfs:subClassOf sched:Professional . }
    """)
    pro_subs = [r["sub"].split("#")[-1] for r in rows]
    check("Ontology: Boss subclass of Professional", "Boss" in pro_subs)
    check("Ontology: Colleague subclass of Professional", "Colleague" in pro_subs)


# ═══════════════════════════════════════════════════════════════════════════════
# 7. MEMORY & PATTERN LEARNING
# ═══════════════════════════════════════════════════════════════════════════════

def test_memory_and_patterns():
    print("\n" + "=" * 70)
    print("7. MEMORY & PATTERN LEARNING")
    print("=" * 70)

    state = _state()

    # 7a. Log interactions
    i1 = state.memory_store.log_interaction("Alice", "Meeting at 10am", "schedule",
                                             "Scheduled with Alice")
    i2 = state.memory_store.log_interaction("Alice", "Meeting at 2pm", "schedule",
                                             "Scheduled with Alice")
    i3 = state.memory_store.log_interaction("Bob", "Lunch?", "schedule",
                                             "Scheduled lunch")
    check("Logged 3 interactions", len(state.memory_store._interactions) >= 3)

    # 7b. Get history by contact
    alice_hist = state.memory_store.get_history("Alice", limit=5)
    check("Alice history has 2 entries", len(alice_hist) == 2)
    bob_hist = state.memory_store.get_history("Bob", limit=5)
    check("Bob history has 1 entry", len(bob_hist) == 1)

    # 7c. Record feedback
    state.memory_store.record_feedback(i1.id, True)
    state.memory_store.record_feedback(i2.id, True)
    state.memory_store.record_feedback(i3.id, False)
    check("Feedback recorded (i1 approved)",
          state.memory_store._interactions[0].user_feedback is True)

    # 7d. Text feedback
    state.memory_store.record_text_feedback(i3.id, "I don't like lunch meetings on Mondays")
    check("Text feedback stored",
          any(i.feedback_text == "I don't like lunch meetings on Mondays"
              for i in state.memory_store._interactions))

    # 7e. Facts
    state.memory_store.add_fact("Alice", "Prefers morning meetings")
    facts = state.memory_store.get_facts("Alice")
    check("Fact stored for Alice", "Prefers morning meetings" in facts)
    check("No facts for unknown contact", len(state.memory_store.get_facts("Unknown")) == 0)

    # 7f. Pattern fallback (deterministic)
    pattern = state.memory_store._patterns_fallback()
    check("Pattern fallback returns non-empty string", len(pattern) > 10)
    check("Pattern mentions rejection (1 rejected)",
          "reject" in pattern.lower() or "stable" in pattern.lower() or "approved" in pattern.lower())

    # 7g. Contact memory stream
    alice = state.contact_store.get_contact_by_name("Alice")
    alice.add_memory("Scheduled board meeting", context_type="interaction")
    alice.add_memory("Prefers mornings", context_type="preference")
    check("Contact memory stream has 2 items", len(alice.memory_stream) == 2)
    check("Memory item has timestamp",
          "timestamp" in alice.memory_stream[0])


# ═══════════════════════════════════════════════════════════════════════════════
# 8. EXPLANATION GENERATION
# ═══════════════════════════════════════════════════════════════════════════════

def test_explanation_generation():
    print("\n" + "=" * 70)
    print("8. EXPLANATION GENERATION (Template Fallback)")
    print("=" * 70)

    from scheduler.reasoning.explanations import _gather_facts, _explain_fallback

    state = _state()
    march2 = datetime(2026, 3, 2)

    state.calendar.add(title="Existing Meeting", start=march2.replace(hour=14),
                       end=march2.replace(hour=15))

    # 8a. Clear slot
    facts = _gather_facts(state.calendar, state.prefs,
                          march2.replace(hour=15), march2.replace(hour=16), "meeting")
    check("Facts: no conflicts for 3-4pm", len(facts["conflicts"]) == 0)
    check("Facts: not outside work hours", not facts["outside_work_hours"])
    check("Facts: afternoon preference match", not facts["is_morning"])

    explanation = _explain_fallback(facts, state.prefs, march2.replace(hour=15))
    check("Explanation mentions no conflict", "no conflict" in explanation.lower())
    check("Explanation mentions afternoon preference", "afternoon" in explanation.lower())

    # 8b. Conflicting slot
    facts2 = _gather_facts(state.calendar, state.prefs,
                           march2.replace(hour=14, minute=30),
                           march2.replace(hour=15, minute=30), "meeting")
    check("Facts: conflict detected at 2:30", len(facts2["conflicts"]) > 0)
    exp2 = _explain_fallback(facts2, state.prefs, march2.replace(hour=14, minute=30))
    check("Explanation mentions conflict", "conflict" in exp2.lower() or "existing" in exp2.lower())

    # 8c. Morning slot (preference mismatch)
    facts3 = _gather_facts(state.calendar, state.prefs,
                           march2.replace(hour=9), march2.replace(hour=10), "meeting")
    exp3 = _explain_fallback(facts3, state.prefs, march2.replace(hour=9))
    check("Explanation flags morning vs afternoon preference",
          "morning" in exp3.lower())

    # 8d. Lunch overlap
    facts4 = _gather_facts(state.calendar, state.prefs,
                           march2.replace(hour=12), march2.replace(hour=13), "meeting")
    check("Facts: lunch overlap detected", facts4["overlaps_lunch"])
    exp4 = _explain_fallback(facts4, state.prefs, march2.replace(hour=12))
    check("Explanation warns about lunch overlap", "lunch" in exp4.lower())

    # 8e. Outside work hours
    facts5 = _gather_facts(state.calendar, state.prefs,
                           march2.replace(hour=18), march2.replace(hour=19), "meeting")
    check("Facts: outside work hours", facts5["outside_work_hours"])
    exp5 = _explain_fallback(facts5, state.prefs, march2.replace(hour=18))
    check("Explanation warns about work hours", "work" in exp5.lower() or "hours" in exp5.lower())


# ═══════════════════════════════════════════════════════════════════════════════
# 9. PROACTIVE RESCHEDULING
# ═══════════════════════════════════════════════════════════════════════════════

def test_proactive_rescheduling():
    print("\n" + "=" * 70)
    print("9. PROACTIVE RESCHEDULING (Freed Slot Auto-Schedule)")
    print("=" * 70)

    from scheduler.tools.scheduler_tools import create_scheduler_tools

    state = _state()
    tools = create_scheduler_tools(state, include_contact_and_memory=True)
    tool_map = {fn.__name__: fn for fn in tools}
    march2 = datetime(2026, 3, 2)

    # Setup: Sarah has 2pm, Dad was rejected for 2pm
    appt = state.calendar.add(title="Project Sync", start=march2.replace(hour=14),
                               end=march2.replace(hour=15), participants=["Sarah"])
    dad_req = state.request_store.add_request(
        raw_text="Catch up at 2pm", requester="Dad",
        proposed_start=march2.replace(hour=14), proposed_end=march2.replace(hour=15),
        activity_type="social")
    dad_dec = state.request_store.add_pending_decision(
        request_id=dad_req.id, action="reject",
        proposed_start=march2.replace(hour=14), proposed_end=march2.replace(hour=15),
        explanation="Conflict with Sarah")
    state.request_store.reject_decision(dad_dec.id)

    # Move Sarah to 3pm
    result = tool_map["update_appointment"](
        appointment_id=appt.id,
        start_iso=march2.replace(hour=15).isoformat(),
        end_iso=march2.replace(hour=16).isoformat())

    check("Update succeeded", "Updated appointment" in result)
    check("Proactive scheduling triggered", "Proactive" in result)

    dad_appts = [a for a in state.calendar.list_all() if "Dad" in a.participants]
    check("Dad auto-scheduled at freed 2pm slot", len(dad_appts) == 1)
    check("Dad appointment at correct time",
          dad_appts[0].start.hour == 14 if dad_appts else False)

    # Notification sent
    dad_msgs = [m for m in state.cross_persona_messages if m["recipient"] == "Dad"]
    check("Proactive notification sent to Dad", len(dad_msgs) >= 1)

    # 9b. No proactive scheduling when slot still occupied
    state2 = _state()
    tools2 = create_scheduler_tools(state2, include_contact_and_memory=True)
    tm2 = {fn.__name__: fn for fn in tools2}

    a1 = state2.calendar.add(title="Meeting A", start=march2.replace(hour=10),
                              end=march2.replace(hour=11), participants=["Alice"])
    a2 = state2.calendar.add(title="Meeting B", start=march2.replace(hour=10, minute=30),
                              end=march2.replace(hour=11, minute=30), participants=["Bob"])
    req2 = state2.request_store.add_request(
        raw_text="Meet at 10am", requester="Sarah",
        proposed_start=march2.replace(hour=10), proposed_end=march2.replace(hour=11))
    dec2 = state2.request_store.add_pending_decision(
        request_id=req2.id, action="reject",
        proposed_start=march2.replace(hour=10), proposed_end=march2.replace(hour=11))
    state2.request_store.reject_decision(dec2.id)

    # Move A to 9am -- but B still occupies 10:30-11:30, so Sarah's 10-11 still conflicts
    res2 = tm2["update_appointment"](
        appointment_id=a1.id,
        start_iso=march2.replace(hour=9).isoformat(),
        end_iso=march2.replace(hour=10).isoformat())
    sarah_appts = [a for a in state2.calendar.list_all() if "Sarah" in a.participants]
    check("No proactive scheduling when slot still partially occupied",
          len(sarah_appts) == 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 10. FAST PATH DECISION LOGIC
# ═══════════════════════════════════════════════════════════════════════════════

def test_fast_path_logic():
    print("\n" + "=" * 70)
    print("10. FAST PATH DECISION LOGIC")
    print("=" * 70)

    from scheduler.reasoning.constraints import has_conflict, meets_buffer_requirement

    # 10a. Clear slot => fast path would succeed (no conflict, no buffer issue)
    state = _state()
    march2 = datetime(2026, 3, 2)

    conflict = has_conflict(state.calendar, march2.replace(hour=14), march2.replace(hour=15))
    buffer_ok = meets_buffer_requirement(state.calendar, march2.replace(hour=14),
                                          march2.replace(hour=15), 15)
    check("Clear slot: no conflict", not conflict)
    check("Clear slot: buffer OK", buffer_ok)

    # 10b. Conflict => fast path falls through
    state.calendar.add(title="Existing", start=march2.replace(hour=14),
                       end=march2.replace(hour=15))
    conflict2 = has_conflict(state.calendar, march2.replace(hour=14), march2.replace(hour=15))
    check("Occupied slot: conflict detected", conflict2)

    # 10c. Buffer violation => fast path falls through
    state2 = _state()
    state2.calendar.add(title="Noon Meeting", start=march2.replace(hour=12),
                         end=march2.replace(hour=13))
    buf_ok = meets_buffer_requirement(state2.calendar, march2.replace(hour=13),
                                       march2.replace(hour=13, minute=30), 15)
    check("Buffer violated at 1pm (adjacent to noon meeting)", not buf_ok)

    # 10d. Shifted time passes buffer
    buf_ok2 = meets_buffer_requirement(state2.calendar, march2.replace(hour=13, minute=15),
                                        march2.replace(hour=13, minute=45), 15)
    check("1:15pm passes buffer (15 min gap)", buf_ok2)

    # 10e. Blackout => fast path falls through
    state3 = _state()
    state3.prefs.add_blackout(date(2026, 3, 2), date(2026, 3, 2), "Day off", hard=True)
    from scheduler.reasoning.constraints import respects_blackout
    blacked, _ = respects_blackout(state3.prefs, march2, hard_only=True)
    check("Hard blackout blocks fast path", not blacked)

    # 10f. Work hours => fast path falls through for non-social
    from scheduler.reasoning.constraints import is_outside_work_hours
    outside, _ = is_outside_work_hours(state.prefs, march2.replace(hour=20),
                                        march2.replace(hour=21))
    check("Evening slot flagged as outside work hours", outside)


# ═══════════════════════════════════════════════════════════════════════════════
# 11. CONSTRAINT CHECKING (ReasoningEngine fallback)
# ═══════════════════════════════════════════════════════════════════════════════

def test_constraint_checking_engine():
    print("\n" + "=" * 70)
    print("11. CONSTRAINT CHECKING (ReasoningEngine Fallback)")
    print("=" * 70)

    state = _state()
    engine = state.reasoning_engine
    alice = state.contact_store.get_contact_by_name("Alice")
    bob = state.contact_store.get_contact_by_name("Bob")

    # User prefers afternoon; morning meeting => soft violation
    issues = engine._check_constraints_fallback(alice, datetime(2026, 3, 2, 9, 0))
    check("Morning meeting flags afternoon preference",
          any("afternoon" in i.lower() for i in issues))

    # Afternoon meeting => no preference violation
    issues2 = engine._check_constraints_fallback(alice, datetime(2026, 3, 2, 14, 0))
    afternoon_issues = [i for i in issues2 if "afternoon" in i.lower()]
    check("Afternoon meeting: no afternoon preference issue", len(afternoon_issues) == 0)

    # Contact with morning preference scheduled in afternoon
    # Alice constraints: "Strict scheduling. Prefers mornings."
    issues3 = engine._check_constraints_fallback(alice, datetime(2026, 3, 2, 14, 0))
    morning_pref = [i for i in issues3 if "morning" in i.lower()]
    check("Alice prefers mornings, afternoon flags soft constraint",
          len(morning_pref) > 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 12. ROUTINES
# ═══════════════════════════════════════════════════════════════════════════════

def test_routines():
    print("\n" + "=" * 70)
    print("12. ROUTINE MANAGEMENT")
    print("=" * 70)

    state = _state()

    r1 = state.routine_store.add_routine("Gym", 3, 60,
                                          days=["Monday", "Wednesday", "Friday"],
                                          time_range="Morning")
    r2 = state.routine_store.add_routine("Date Night", 1, 120,
                                          days=["Saturday"], time_range="Evening")

    check("Added 2 routines", len(state.routine_store.list_routines()) == 2)
    check("Gym routine: 3x/week", r1.frequency_per_week == 3)
    check("Date Night: preferred Saturday", "Saturday" in r2.preferred_days)

    # Routines in KG
    state.kg.mark_dirty()
    rows = state.kg.query("""
        PREFIX sched: <http://example.org/scheduling#>
        SELECT ?name ?freq WHERE {
            ?r a sched:RoutineSpec ; sched:routineName ?name ; sched:frequencyPerWeek ?freq .
        }
    """)
    routine_names = [r["name"] for r in rows]
    check("KG: Gym routine synced", "Gym" in routine_names)
    check("KG: Date Night routine synced", "Date Night" in routine_names)

    # Delete
    deleted = state.routine_store.delete_routine(r1.id)
    check("Deleted Gym routine", deleted)
    check("1 routine remaining", len(state.routine_store.list_routines()) == 1)


# ═══════════════════════════════════════════════════════════════════════════════
# 13. REASONING TRACE BUILDER
# ═══════════════════════════════════════════════════════════════════════════════

def test_reasoning_trace():
    print("\n" + "=" * 70)
    print("13. REASONING TRACE BUILDER (Deterministic)")
    print("=" * 70)

    # We can't import from orchestrator (agent_framework dependency),
    # so test the components it calls directly.
    state = _state()
    alice = state.contact_store.get_contact_by_name("Alice")

    # Priority fallback
    priority = state.reasoning_engine._evaluate_priority_fallback(
        alice, "Urgent meeting tomorrow")
    check("Trace: priority computed for Alice", "Critical" in priority)

    # Case-based reasoning
    state.memory_store.log_interaction("Alice", "Board meeting", "schedule", "OK")
    cases = state.reasoning_engine.find_similar_cases(
        alice, "meeting", datetime(2026, 3, 2, 10, 0), state.memory_store)
    check("Trace: similar cases found", len(cases) > 0)

    # Pattern fallback
    pattern = state.memory_store._patterns_fallback()
    check("Trace: pattern analysis returns text", len(pattern) > 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 14. TOOL-LEVEL REASONING (add_tentative, check_conflict, update)
# ═══════════════════════════════════════════════════════════════════════════════

def test_tool_level_reasoning():
    print("\n" + "=" * 70)
    print("14. TOOL-LEVEL REASONING")
    print("=" * 70)

    from scheduler.tools.scheduler_tools import create_scheduler_tools

    state = _state()
    tools = create_scheduler_tools(state, include_contact_and_memory=True)
    tool_map = {fn.__name__: fn for fn in tools}
    march2 = datetime(2026, 3, 2)

    # 14a. add_tentative_appointment
    result = tool_map["add_tentative_appointment"](
        title="Strategy Session", start_iso=march2.replace(hour=14).isoformat(),
        end_iso=march2.replace(hour=15).isoformat(), requester="Alice",
        activity_type="work_meeting")
    check("add_tentative: success", "Added tentative" in result)

    # 14b. add_tentative with conflict
    result2 = tool_map["add_tentative_appointment"](
        title="Duplicate", start_iso=march2.replace(hour=14).isoformat(),
        end_iso=march2.replace(hour=15).isoformat(), requester="Bob")
    check("add_tentative: conflict rejected", "Cannot add" in result2)

    # 14c. add_tentative with lunch overlap warning (non-lunch activity)
    result3 = tool_map["add_tentative_appointment"](
        title="Work Call", start_iso=march2.replace(hour=12, minute=30).isoformat(),
        end_iso=march2.replace(hour=13, minute=30).isoformat(),
        activity_type="work_meeting")
    check("add_tentative: lunch overlap warning for work meeting",
          "lunch" in result3.lower())

    # 14d. check_conflict
    result4 = tool_map["check_conflict"](
        start_iso=march2.replace(hour=14).isoformat(),
        end_iso=march2.replace(hour=15).isoformat())
    check("check_conflict: detects conflict", "CONFLICT" in result4)

    result5 = tool_map["check_conflict"](
        start_iso=march2.replace(hour=16).isoformat(),
        end_iso=march2.replace(hour=17).isoformat())
    check("check_conflict: clear slot", "No conflict" in result5)

    # 14e. update_appointment: conflict prevention
    # Find the Strategy Session (not the Work Call) to attempt moving
    strategy = [a for a in state.calendar.list_all() if a.title == "Strategy Session"][0]
    result6 = tool_map["update_appointment"](
        appointment_id=strategy.id,
        start_iso=march2.replace(hour=12, minute=30).isoformat(),
        end_iso=march2.replace(hour=13, minute=30).isoformat())
    check("update_appointment: conflict with lunch Work Call",
          "Cannot update" in result6)

    # 14f. update_appointment: successful move
    result7 = tool_map["update_appointment"](
        appointment_id=strategy.id,
        start_iso=march2.replace(hour=16).isoformat(),
        end_iso=march2.replace(hour=17).isoformat())
    check("update_appointment: successful move to 4pm", "Updated" in result7)


# ═══════════════════════════════════════════════════════════════════════════════
# 15. REJECTED REQUEST STORE QUERY
# ═══════════════════════════════════════════════════════════════════════════════

def test_rejected_request_query():
    print("\n" + "=" * 70)
    print("15. REJECTED REQUEST STORE QUERY")
    print("=" * 70)

    state = _state()
    march2 = datetime(2026, 3, 2)

    # Add rejected requests at various times
    r1 = state.request_store.add_request("Meet at 2pm", "Bob",
                                          proposed_start=march2.replace(hour=14),
                                          proposed_end=march2.replace(hour=15))
    d1 = state.request_store.add_pending_decision(r1.id, "reject",
                                                    proposed_start=march2.replace(hour=14),
                                                    proposed_end=march2.replace(hour=15))
    state.request_store.reject_decision(d1.id)

    r2 = state.request_store.add_request("Meet at 3pm", "Sarah",
                                          proposed_start=march2.replace(hour=15),
                                          proposed_end=march2.replace(hour=16))
    d2 = state.request_store.add_pending_decision(r2.id, "reject",
                                                    proposed_start=march2.replace(hour=15),
                                                    proposed_end=march2.replace(hour=16))
    state.request_store.reject_decision(d2.id)

    # Approved request (should NOT appear)
    r3 = state.request_store.add_request("Meet at 4pm", "Alice",
                                          proposed_start=march2.replace(hour=16),
                                          proposed_end=march2.replace(hour=17))
    d3 = state.request_store.add_pending_decision(r3.id, "schedule",
                                                    proposed_start=march2.replace(hour=16),
                                                    proposed_end=march2.replace(hour=17))
    state.request_store.approve_decision(d3.id)

    # Query for 2-3pm slot
    found = state.request_store.find_rejected_requests_for_slot(
        march2.replace(hour=14), march2.replace(hour=15))
    check("Found Bob's rejected 2pm request", len(found) == 1)
    check("Correct requester", found[0][0].requester == "Bob" if found else False)

    # Query for 2-4pm (should find both Bob and Sarah)
    found2 = state.request_store.find_rejected_requests_for_slot(
        march2.replace(hour=14), march2.replace(hour=16))
    check("Found 2 rejected requests in 2-4pm window", len(found2) == 2)

    # Query for 4-5pm (only approved, should find none)
    found3 = state.request_store.find_rejected_requests_for_slot(
        march2.replace(hour=16), march2.replace(hour=17))
    check("No rejected requests at 4pm (only approved)", len(found3) == 0)


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    test_constraint_satisfaction()
    test_priority_reasoning()
    test_case_based_reasoning()
    test_temporal_reasoning()
    test_spatial_reasoning()
    test_knowledge_graph()
    test_memory_and_patterns()
    test_explanation_generation()
    test_proactive_rescheduling()
    test_fast_path_logic()
    test_constraint_checking_engine()
    test_routines()
    test_reasoning_trace()
    test_tool_level_reasoning()
    test_rejected_request_query()

    print("\n" + "=" * 70)
    total = PASS + FAIL
    print(f"RESULTS: {PASS}/{total} passed, {FAIL} failed")
    if FAIL == 0:
        print("ALL TESTS PASSED")
    else:
        print(f"FAILURES: {FAIL}")
    print("=" * 70)

    sys.exit(1 if FAIL > 0 else 0)
