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
from scheduler.env.email_sender import send_email as _send_email_impl
from scheduler.reasoning.modules import ReasoningEngine
from scheduler.knowledge.tables import appointments_table, free_slots, preferences_summary, pending_summary
from scheduler.knowledge.graph import SchedulingKG
from scheduler.reasoning.constraints import has_conflict, meets_buffer_requirement, is_outside_work_hours, overlaps_lunch_break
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


def create_scheduler_tools(
    state: SchedulerState,
    include_contact_and_memory: bool = True,
) -> list[Any]:
    """Build tool functions that close over state, for use with create_agent(tools=...).
    Set include_contact_and_memory=False when contact/history are passed in context to save tokens."""
    # pylint: disable=possibly-unused-variable

    def get_calendar(days_ahead: int = 14) -> str:
        """Return the user's appointments for the next days_ahead days. Call this to see current schedule before proposing a slot."""
        from_dt = datetime.now()
        to_dt = from_dt + timedelta(days=days_ahead)
        rows = appointments_table(state.calendar, from_dt, to_dt)
        if not rows:
            return "No appointments in this period."
        import json
        return json.dumps(rows, indent=2)

    def get_preferences() -> str:
        """Return the user's scheduling preferences (buffer, afternoon preference, blackouts, work/lunch hours).
        Includes a 'notes' field with the user's own words about their preferences; use it for contextual reasoning."""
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

    def check_conflict(start_iso: str, end_iso: str) -> str:
        """Check if a time range conflicts with existing appointments, work hours, or lunch break. start_iso and end_iso: ISO datetime strings."""
        try:
            start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        except Exception:
            return "Invalid datetime format."
        issues = []
        if has_conflict(state.calendar, start, end):
            from scheduler.reasoning.constraints import conflicting_appointments
            conflicts = conflicting_appointments(state.calendar, start, end)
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
        # Check preference constraints and build warnings
        warnings = []
        outside, reason = is_outside_work_hours(state.prefs, start, end)
        if outside:
            warnings.append(f"⚠ {reason}")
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
        """Get profile for a contact (relationship, tone, constraints, email). Use email when sending meeting invites."""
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
        """Update an existing appointment. Use to: (1) change time or location when the user asks, or (2) move a conflicting appointment to make room for a higher-priority request (e.g. move 'Gym' to another time so you can schedule the Boss at requested time). When you change the time, participants are notified automatically. Get appointment ids from get_calendar."""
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
                # Create notification
                note_text = f"Reschedule Notice: '{updated.title}' moved to {updated.start.strftime('%Y-%m-%d %H:%M')}."
                state.request_store.add_notification(p, note_text)
                msg += f"\n  -> Notification queued for {p}."
                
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
ActivityType hierarchy: Meeting (WorkMeeting), Social, Medical, Routine, Other.
Relationship hierarchy: Professional (Boss, Colleague, Client, Recruiter), Personal (Friend, Family), Doctor, Vendor.
Priority: Critical, High, Medium, Low.
Appointment: hasTitle, hasStart, hasEnd, hasLocation, hasActivityType, hasPriority, hasParticipant(Contact), hasStatus.
Contact: hasName, hasRelationship, hasTone, hasConstraintText.
UserPreference (single node): prefersAfternoon, bufferMinutes, mainLocation, maxMeetingsPerDay, defaultDurationMinutes, workHoursStart, workHoursEnd, meetingMode, hasBlackout.
Blackout: coversStart, coversEnd, hasBlackoutReason, isHardBlackout.
RoutineSpec: routineName, frequencyPerWeek, durationMinutes, preferredDay, preferredTimeRange.
Instance URIs: appointments sched:appt/{id}, contacts sched:contact/{id}, user sched:user, blackouts sched:blackout/{i}, routines sched:routine/{id}."""

    def get_kg_schema() -> str:
        """Return a compact summary of the knowledge graph ontology. Call this before writing SPARQL to see classes and properties."""
        return KG_SCHEMA_SUMMARY

    # Core tools always included
    core = [
        get_calendar,
        get_preferences,
        get_free_slots,
        check_conflict,
        add_tentative_appointment,
        update_appointment,
        add_pending_decision,
        get_pending_decisions,
        explain_slot,
        evaluate_request,
        query_knowledge_graph,
        get_kg_schema,
    ]
    if include_contact_and_memory:
        core.extend([get_contact_info, get_memory_context])

    def send_message_to_contact(contact_name: str, message: str) -> str:
        """Send a proactive message to any contact. Use to:
        - Notify someone about a schedule change affecting them
        - Ask a contact if a different time works
        - Inform your boss about an urgent situation requiring absence
        - Follow up on a rescheduled meeting
        The message will appear in the chat with that contact and they will see it."""
        c = state.contact_store.get_contact_by_name(contact_name)
        if not c:
            return f"Contact '{contact_name}' not found. Available contacts: {', '.join(ct.name for ct in state.contact_store.list_contacts())}"
        state.request_store.add_notification(contact_name, message)
        return f"Message sent to {contact_name}: {message[:100]}{'…' if len(message) > 100 else ''}"

    def send_email(to_email: str, subject: str, body: str, cc: Optional[str] = None) -> str:
        """Send an email to the given address. Use for:
        - Sending meeting invites or confirmations to an email address
        - Notifying someone by email about a schedule change
        - Following up with a contact via email when you have their address
        to_email: recipient email address. subject: email subject. body: plain-text body. cc: optional comma-separated CC addresses."""
        return _send_email_impl(to_email=to_email, subject=subject, body=body, cc=cc)

    def send_meeting_invite(
        contact_name: str,
        title: str,
        start_iso: str,
        end_iso: str,
        location: Optional[str] = None,
        body_extra: str = "",
    ) -> str:
        """Send a meeting-invite email to a contact. Use after the user has confirmed the time.
        Gets the contact's email from contacts; if missing, returns a message so you can use send_message_to_contact instead.
        title: meeting title. start_iso, end_iso: ISO datetimes. location: optional (e.g. Zoom, room). body_extra: optional extra paragraph."""
        c = state.contact_store.get_contact_by_name(contact_name)
        if not c:
            return f"Contact '{contact_name}' not found."
        if not (c.email and c.email.strip()):
            return (
                f"Contact '{contact_name}' has no email on file. "
                "Use send_message_to_contact to notify them instead, or ask the user to add their email."
            )
        try:
            start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        except Exception:
            return "Invalid start_iso or end_iso format. Use ISO datetime strings."
        date_str = start.strftime("%A, %B %d, %Y")
        time_str = f"{start.strftime('%H:%M')} - {end.strftime('%H:%M')}"
        loc_line = f"\nLocation: {location}" if location else ""
        body = f"""You're invited to a meeting:

{title}
Date: {date_str}
Time: {time_str}{loc_line}
{body_extra}""".strip()
        subject = f"Meeting invite: {title} — {date_str} at {time_str}"
        return _send_email_impl(to_email=c.email.strip(), subject=subject, body=body)

    core.append(send_message_to_contact)
    core.append(send_email)
    core.append(send_meeting_invite)
    return core
