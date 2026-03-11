"""
Tools the Scheduler agent uses to read/write calendar, preferences, and pending decisions.
State (calendar, prefs, request_store) is injected via create_scheduler_tools(state).
"""
import json
from datetime import datetime, timedelta
from typing import Any, Optional

from scheduler.env.calendar_store import CalendarStore
from scheduler.env.preferences import UserPreferences
from scheduler.env.requests import RequestStore, IncomingRequest
from scheduler.env.contacts import ContactStore, Contact
from scheduler.env.memory import MemoryStore
from scheduler.reasoning.modules import ReasoningEngine
from scheduler.knowledge.tables import appointments_table, free_slots, preferences_summary, pending_summary
from scheduler.knowledge.graph import SchedulingKG
from scheduler.reasoning.constraints import (
    has_conflict,
    meets_buffer_requirement,
    is_outside_work_hours,
    is_outside_user_meeting_window,
    is_outside_contact_availability,
    overlaps_lunch_break,
)
from scheduler.reasoning.explanations import explain_why_slot


class SchedulerState:
    """Holds refs to calendar, preferences, request store, and new agentic modules."""
    def __init__(
        self,
        calendar: CalendarStore,
        prefs: UserPreferences,
        request_store: RequestStore,
        contact_store: ContactStore,
        memory_store: MemoryStore,
        reasoning_engine: ReasoningEngine,
        kg: Optional[SchedulingKG] = None,
    ):
        self.calendar = calendar
        self.prefs = prefs
        self.request_store = request_store
        self.contact_store = contact_store
        self.memory_store = memory_store
        self.reasoning_engine = reasoning_engine
        self.kg = kg
        # Cross-persona message bus: agent sends messages to contacts here
        # Each entry: {recipient, message, source_persona, timestamp}
        self.cross_persona_messages: list[dict] = []
        # Per-persona reasoning traces (latest reasoning per contact)
        self.per_persona_reasoning: dict[str, str] = {}


def create_scheduler_tools(
    state: SchedulerState,
    include_contact_and_memory: bool = True,
) -> list[Any]:
    """Build tool functions that close over state, for use with create_agent(tools=...).
    Set include_contact_and_memory=False when contact/history are passed in context to save tokens."""
    # pylint: disable=possibly-unused-variable

    def get_calendar(days_ahead: int = 14) -> str:
        """Return the user's appointments for the next days_ahead days. Call this to see current schedule before proposing a slot."""
        today = datetime.now().date()
        from_dt = datetime.combine(today, datetime.min.time())
        to_dt = from_dt + timedelta(days=days_ahead)
        rows = appointments_table(state.calendar, from_dt, to_dt)
        if not rows:
            return "No appointments in this period."
        import json
        return json.dumps(rows, indent=2)

    def get_preferences() -> str:
        """Return the user's scheduling preferences (buffer, afternoon preference, blackouts). Use to respect constraints."""
        import json
        return json.dumps(preferences_summary(state.prefs), indent=2)

    def get_free_slots(day_iso: str, slot_minutes: int = 60) -> str:
        """Get free slots on a given day with advisory annotations. day_iso format: YYYY-MM-DD.
        Returns list of {start, end, notes} slots. Slots during lunch break are included but annotated
        so you can reason contextually (e.g., lunch meetings are fine during lunch break)."""
        try:
            d = datetime.fromisoformat(day_iso.replace("Z", "+00:00")).date() if "T" in day_iso else datetime.strptime(day_iso, "%Y-%m-%d").date()
        except Exception:
            return "Invalid day format. Use YYYY-MM-DD."
        slots = free_slots(state.calendar, d, slot_minutes=slot_minutes, prefs=state.prefs)
        import json
        return json.dumps(slots, indent=2)

    def check_conflict(start_iso: str, end_iso: str, exclude_appointment_id: str = None) -> str:
        """Check if a time range conflicts with existing appointments, work hours, or lunch break. Pass the ID of the meeting you are updating to exclude it from conflict checks."""
        try:
            start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        except Exception:
            return "Invalid datetime format."
        issues = []
        if has_conflict(state.calendar, start, end, exclude_appointment_id=exclude_appointment_id):
            from scheduler.reasoning.constraints import conflicting_appointments
            conflicts = conflicting_appointments(state.calendar, start, end, exclude_appointment_id=exclude_appointment_id)
            import json
            issues.append("CONFLICT: " + json.dumps(conflicts))
        outside, reason = is_outside_work_hours(state.prefs, start, end)
        if outside:
            issues.append(f"INFO: {reason} — consider whether this is appropriate for the activity type")
        lunch_overlap, lunch_reason = overlaps_lunch_break(state.prefs, start, end)
        if lunch_overlap:
            issues.append(f"INFO: {lunch_reason} — lunch/social activities are fine here, but work meetings should avoid this slot")
        if issues:
            return " | ".join(issues)
        return "No conflict. Slot is within work hours and does not overlap lunch break."

    def add_tentative_appointment(
        title: str,
        start_iso: str,
        end_iso: str,
        requester: str = "",
        activity_type: str = "meeting",
        request_id: Optional[str] = None,
        location: Optional[str] = None,
    ) -> str:
        """Add a tentative appointment to the calendar. Use after user or you have chosen a slot.
        Pass location when known (e.g. from parsed request or 'Zoom' for online). Returns appointment id and status.
        The tool will warn you if the slot violates work hours or lunch break preferences — read warnings carefully before proceeding."""
        try:
            start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        except Exception:
            return "Invalid datetime format."
        if has_conflict(state.calendar, start, end):
            return "Cannot add: time slot conflicts with existing appointment."
        # User custom constraints (no meetings before/after set times)
        outside_user, reason_user = is_outside_user_meeting_window(state.prefs, start, end)
        if outside_user:
            return f"Cannot add: {reason_user}"
        # Contact availability (e.g. contact only available 9-5)
        contact = state.contact_store.get_contact_by_name(requester) if requester else None
        outside_contact, reason_contact = is_outside_contact_availability(contact, start, end)
        if outside_contact:
            return f"Cannot add: {reason_contact}"
        # Work hours: hard reject for non-social activities (same as fast path)
        outside_work, reason_work = is_outside_work_hours(state.prefs, start, end)
        is_social = activity_type.lower() in ("lunch", "social", "meal", "dinner") or "lunch" in (title or "").lower()
        if outside_work and not is_social:
            return f"Cannot add: {reason_work}"
        # Check preference constraints and build warnings (for social or when work hours not set)
        warnings = []
        if outside_work and is_social:
            warnings.append(f"⚠ {reason_work}")
        lunch_overlap, lunch_reason = overlaps_lunch_break(state.prefs, start, end)
        if lunch_overlap:
            is_lunch_activity = activity_type.lower() in ("lunch", "social", "meal") or "lunch" in (title or "").lower()
            if is_lunch_activity:
                warnings.append(f"ℹ {lunch_reason} — acceptable for lunch/social activity")
            else:
                warnings.append(f"⚠ {lunch_reason} — this is NOT a lunch activity, scheduling here blocks personal lunch break")
        appt = state.calendar.add(
            title=title or "Meeting",
            start=start,
            end=end,
            activity_type=activity_type,
            participants=[requester] if requester else [],
            status="tentative",
            source_request_id=request_id,
            location=location,
        )
        loc_note = f" location={location}" if location else ""
        result = f"Added tentative appointment id={appt.id} ({start.isoformat()} - {end.isoformat()}){loc_note}."
        if warnings:
            result += "\n" + "\n".join(warnings)
        return result

    def add_pending_decision(
        request_id: str,
        action: str,
        explanation: str,
        proposed_start_iso: Optional[str] = None,
        proposed_end_iso: Optional[str] = None,
        appointment_id: Optional[str] = None,
        draft_message_to_requester: str = "",
    ) -> str:
        """Record a pending decision for user approval (grace period). action: 'schedule' or 'reject'. Include explanation and optional draft_message_to_requester."""
        try:
            start = datetime.fromisoformat(proposed_start_iso.replace("Z", "+00:00")) if proposed_start_iso else None
            end = datetime.fromisoformat(proposed_end_iso.replace("Z", "+00:00")) if proposed_end_iso else None
        except Exception:
            start, end = None, None
        d = state.request_store.add_pending_decision(
            request_id=request_id,
            action=action,
            proposed_start=start,
            proposed_end=end,
            appointment_id=appointment_id,
            explanation=explanation,
            draft_message_to_requester=draft_message_to_requester or "",
        )
        return f"Pending decision recorded: id={d.id}. User can approve or reject in the UI."

    def get_pending_decisions() -> str:
        """List all pending decisions awaiting user approval."""
        import json
        return json.dumps(pending_summary(state.request_store), indent=2)

    def explain_slot(start_iso: str, end_iso: str, activity_type: str = "meeting") -> str:
        """Generate a short explanation for why a slot is suitable or not (conflicts, blackouts, preferences)."""
        try:
            start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        except Exception:
            return "Invalid datetime format."
        return explain_why_slot(state.calendar, state.prefs, start, end, activity_type)

    def get_contact_info(name: str) -> str:
        """Get profile for a contact (relationship, tone, constraints)."""
        c = state.contact_store.get_contact_by_name(name)
        if not c:
            return "Contact not found."
        import json
        return json.dumps(c.to_dict(), indent=2)

    def get_memory_context(contact_name: str) -> str:
        """Get recent interaction history with this contact."""
        history = state.memory_store.get_history(contact_name)
        if not history:
            return "No recent history."
        import json
        return json.dumps([h.to_dict() for h in history], indent=2)

    def evaluate_request(contact_name: str, request_text: str) -> str:
        """Use reasoning engine to evaluate priority and constraints."""
        c = state.contact_store.get_contact_by_name(contact_name)
        priority = state.reasoning_engine.evaluate_priority(c, request_text)
        # Note: constraints usually checked against specific slots, but here we can return general reasoning
        val = {
            "priority_assessment": priority,
            "learned_patterns": state.memory_store.get_learned_patterns()
        }
        import json
        return json.dumps(val, indent=2)

    def update_appointment(
        appointment_id: str,
        title: Optional[str] = None,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
        location: Optional[str] = None,
    ) -> str:
        """Update an existing appointment's time, title, or location. Use for:
        (1) Rescheduling when a contact says 'move X to Y' — find the appointment ID from get_calendar or [CURRENT CALENDAR] first.
        (2) Moving a lower-priority event to make room for a higher-priority request.
        IMPORTANT: Keep the same date unless explicitly told otherwise. Pass BOTH start_iso and end_iso when changing time.
        Participants are notified automatically. If the freed slot matches a previously rejected request, it will be auto-scheduled."""
        # Get old appointment to check participants and original time
        old_appt = state.calendar.get(appointment_id)
        if not old_appt:
             return "Appointment not found."

        # Capture old values before update modifies the object
        old_start = old_appt.start
        old_end = old_appt.end
        participants = list(old_appt.participants)

        start = None
        end = None
        if start_iso:
            try:
                start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            except ValueError:
                return "Invalid start date format."
        if end_iso:
            try:
                end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
            except ValueError:
                return "Invalid end date format."
        
        # Check conflict if moving time
        if (start and start != old_start) or (end and end != old_end):
            check_start = start or old_start
            check_end = end or old_end
            if has_conflict(state.calendar, check_start, check_end, exclude_appointment_id=appointment_id):
                 return "Cannot update: New time slot conflicts with existing appointment."

        updated = state.calendar.update(
            appointment_id, 
            title=title, 
            start=start, 
            end=end, 
            location=location
        )
        
        msg = f"Updated appointment {updated.id}. New details: {updated.to_short_dict()}"
        
        # Cascading Notification Logic
        time_changed = (start and start != old_start) or (end and end != old_end)
        if time_changed and participants:
            for p in participants:
                note_text = f"Reschedule Notice: '{updated.title}' moved to {updated.start.strftime('%Y-%m-%d %H:%M')}."
                state.request_store.add_notification(p, note_text)
                msg += f"\n  -> Notification queued for {p}."

        # Proactive rescheduling: check if the freed slot allows previously
        # rejected requests to be scheduled now.
        if time_changed:
            freed_results = state.request_store.find_rejected_requests_for_slot(old_start, old_end)
            for req, old_decision in freed_results:
                if not has_conflict(state.calendar, req.proposed_start, req.proposed_end):
                    appt = state.calendar.add(
                        title=req.raw_text[:60] or "Meeting",
                        start=req.proposed_start,
                        end=req.proposed_end,
                        activity_type=req.activity_type,
                        participants=[req.requester] if req.requester else [],
                        status="tentative",
                        source_request_id=req.id,
                    )
                    new_dec = state.request_store.add_pending_decision(
                        request_id=req.id,
                        action="schedule",
                        proposed_start=req.proposed_start,
                        proposed_end=req.proposed_end,
                        appointment_id=appt.id,
                        explanation=f"Slot freed up after '{updated.title}' was moved. Auto-scheduled.",
                        draft_message_to_requester=(
                            f"Great news — the {req.proposed_start.strftime('%I:%M %p')} slot just "
                            f"opened up! I've penciled us in for {req.proposed_start.strftime('%A %b %d at %I:%M %p')}."
                        ),
                    )
                    # Notify the requester via cross-persona message bus
                    note = (
                        f"Good news! The {req.proposed_start.strftime('%I:%M %p')} slot on "
                        f"{req.proposed_start.strftime('%A %b %d')} just opened up. "
                        f"I've tentatively scheduled our meeting."
                    )
                    state.cross_persona_messages.append({
                        "recipient": req.requester,
                        "message": note,
                        "source_persona": "agent",
                        "timestamp": datetime.now().isoformat(),
                    })
                    state.request_store.add_notification(req.requester, note)
                    msg += f"\n  -> Proactive: auto-scheduled '{req.raw_text[:40]}' for {req.requester} (slot freed)."

        return msg

    def query_knowledge_graph(sparql_query: str) -> str:
        """Execute a SPARQL SELECT query against the scheduling knowledge graph. Returns JSON array of bindings. Use for taxonomy or multi-hop questions (e.g. all professional contacts, appointments with their participants' constraints)."""
        if not state.kg:
            return "Knowledge graph not available."
        try:
            rows = state.kg.query(sparql_query)
            return json.dumps(rows, indent=2)
        except Exception as e:
            return f"SPARQL error: {e}. Check query syntax and prefixes (PREFIX sched: <http://example.org/scheduling#>)."

    KG_SCHEMA_SUMMARY = """PREFIX sched: <http://example.org/scheduling#>
Classes: Appointment, Contact, Blackout, UserPreference, RoutineSpec.
Appointment: hasTitle, hasStart, hasEnd, hasLocation, hasActivityType, hasPriority, hasParticipant, hasStatus.
Contact: hasName, hasRelationship, hasTone, hasConstraintText.
UserPreference: prefersAfternoon, bufferMinutes, workHoursStart, workHoursEnd, hasBlackout.
URIs: sched:appt/{id}, sched:contact/{id}, sched:user."""

    def get_kg_schema() -> str:
        """Return a compact summary of the knowledge graph ontology. Call this before writing SPARQL to see classes and properties."""
        return KG_SCHEMA_SUMMARY

    # Core tools — keep minimal to reduce token overhead per round-trip
    core = [
        get_calendar,
        get_preferences,
        get_free_slots,
        check_conflict,
        add_tentative_appointment,
        update_appointment,
        add_pending_decision,
        query_knowledge_graph,
        get_kg_schema,
    ]
    if include_contact_and_memory:
        core.extend([get_contact_info, get_memory_context])

    # ── Location-aware tools ───────────────────────────────────────────
    def geocode_location(place_name: str) -> str:
        """Geocode a place name to coordinates and address. Use this to resolve a location
        (e.g. 'Olive Garden, Chicago') to a precise address with lat/lon.
        Returns JSON: {name, lat, lon, formatted_address, city, state} or an error message."""
        from scheduler.tools.location import geocode
        result = geocode(place_name)
        if result is None:
            return f"Could not geocode '{place_name}'. Check the name or GEOAPIFY_API_KEY."
        return json.dumps(result, indent=2)

    def check_nearby_events(location: str, days_ahead: int = 7, radius_km: float = 10.0) -> str:
        """Check if any upcoming calendar events are geographically near a given location.
        Use this BEFORE scheduling to discover convenience opportunities. For example, if
        planning dinner in Chicago on Thursday, this might find 'Bowling at Pin Alley (Friday,
        2.3 km away)' — suggesting the user could group both events on the same day to save travel.
        Returns a readable summary of nearby events with distances and travel times."""
        from scheduler.tools.location import geocode, find_nearby_events
        target_geo = geocode(location)
        if target_geo is None:
            return f"Could not geocode '{location}'. Unable to check nearby events."
        nearby = find_nearby_events(state.calendar, target_geo, days_ahead=days_ahead, radius_km=radius_km)
        if not nearby:
            return f"No upcoming events within {radius_km} km of '{location}'."
        lines = [f"Found {len(nearby)} event(s) near '{location}':"]
        for ev in nearby:
            lines.append(
                f"  • {ev['title']} ({ev['start'][:16]} – {ev['end'][11:16]}) "
                f"at {ev['location']} — {ev['distance_km']} km away, ~{int(ev['travel_time_min'])} min drive"
            )
        lines.append("")
        lines.append("💡 Consider grouping nearby events on the same day to reduce travel.")
        return "\n".join(lines)

    core.extend([geocode_location, check_nearby_events])

    def send_message_to_contact(contact_name: str, message: str) -> str:
        """Send a proactive message to any contact. Use to:
        - Notify someone about a schedule change affecting them
        - Ask a contact if a different time works
        - Inform your boss about an urgent situation requiring absence
        - Follow up on a rescheduled meeting
        The message will appear directly in that contact's chat."""
        c = state.contact_store.get_contact_by_name(contact_name)
        if not c:
            return f"Contact '{contact_name}' not found. Available contacts: {', '.join(ct.name for ct in state.contact_store.list_contacts())}"
        # Push to cross-persona message bus (arrives in the target contact's chat)
        state.cross_persona_messages.append({
            "recipient": contact_name,
            "message": message,
            "source_persona": "agent",
            "timestamp": datetime.now().isoformat(),
        })
        # Also keep in notification store for persistence
        state.request_store.add_notification(contact_name, message)
        return f"Message delivered to {contact_name}'s chat: {message[:100]}{'…' if len(message) > 100 else ''}"

    core.append(send_message_to_contact)
    return core
