"""
Scheduler agent: decides slots, checks constraints, records pending decisions.
Supports both standalone (full context) and pipeline (parsed input, compact context).
Uses the shared _azure_factory for dual auth strategy.
"""
import asyncio
import json
from typing import Any, Optional

from scheduler.tools.scheduler_tools import SchedulerState, create_scheduler_tools
from scheduler.agents._azure_factory import create_azure_agent


SCHEDULER_INSTRUCTIONS = """Autonomous scheduling agent. DECIDE and ACT — never ask the user.

WORKFLOW: check calendar/prefs → pick best slot → add_tentative_appointment → add_pending_decision.
Default duration: 60 min. Conflicts: move lower-priority events or pick alternative. Lunch activities during lunch break = OK.
In add_pending_decision, include draft_message_to_requester matching contact's tone.
Reply in 1-3 sentences stating what you did (past tense). No markdown.

SPARQL prefixes: PREFIX sched: <http://example.org/scheduling#> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""

SCHEDULER_PIPELINE_INSTRUCTIONS = """Autonomous scheduler (pipeline mode). Parsed request and context are below. DECIDE and ACT immediately.

RULES:
- Calendar, preferences, free slots, AND conflict status are PRE-INJECTED below.
- Do NOT call get_calendar, get_preferences, get_free_slots, or check_conflict — they are already provided.
- If [CONFLICT STATUS] says "No conflict", go straight to add_tentative_appointment + add_pending_decision.
- CRITICAL: Call add_tentative_appointment and add_pending_decision TOGETHER in ONE response to minimize latency. Do NOT wait for one result before calling the other.
- Default duration: 60 min if unspecified. Lunch activities during lunch break = OK. Dinner in evening = OK.
- Conflicts: move lower-priority events via update_appointment, or pick alternative slot from [FREE SLOTS].
- In add_pending_decision, write draft_message_to_requester matching the contact's tone (Boss=formal, Friend=casual). This IS the reply they see.
- Reply in 1-3 sentences (past tense). No markdown/bullets.

SPARQL: PREFIX sched: <http://example.org/scheduling#> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""


class SchedulerAgentSession:
    """Holds credential, provider, and agent. Call close() when done."""

    def __init__(self, agent: Any, credential: Any, provider: Any):
        self.agent = agent
        self._credential = credential
        self._provider = provider

    async def close(self) -> None:
        if self._provider:
            if hasattr(self._provider, "__aexit__"):
                await self._provider.__aexit__(None, None, None)
            elif hasattr(self._provider, "close"):
                await self._provider.close() if asyncio.iscoroutinefunction(getattr(self._provider, "close", None)) else self._provider.close()
        if self._credential:
            await self._credential.__aexit__(None, None, None)

    async def run(self, message: str) -> str:
        """Run the agent and return the final response text."""
        result = await self.agent.run(message)
        return result.text if hasattr(result, "text") else str(result)


def _build_pipeline_instructions(
    parsed_json: str,
    request_id: str,
    contact_name: str,
    contact_relationship: str,
    current_date: Any,
    history_compact: Optional[list[dict]] = None,
    conversation_context: Optional[list[dict]] = None,
    prefetched_calendar: Optional[str] = None,
    prefetched_prefs: Optional[str] = None,
    prefetched_free_slots: Optional[str] = None,
    prefetched_conflict: Optional[str] = None,
) -> str:
    """Build compact context for pipeline mode.

    Pre-injects calendar, preferences, free slots, and conflict status so the
    agent can decide without extra tool round-trips.
    """
    instructions = SCHEDULER_PIPELINE_INSTRUCTIONS
    instructions += f"\n[REQUEST_ID] {request_id}"
    instructions += f"\n[CURRENT DATE] {current_date.isoformat() if hasattr(current_date, 'isoformat') else current_date}"
    instructions += f"\n[CONTACT] {contact_name} ({contact_relationship})"
    instructions += f"\n[PARSED REQUEST]\n{parsed_json}"
    if prefetched_prefs:
        instructions += f"\n[USER PREFERENCES]\n{prefetched_prefs}"
    if prefetched_calendar:
        instructions += f"\n[CURRENT CALENDAR]\n{prefetched_calendar}"
    if prefetched_free_slots:
        instructions += f"\n[FREE SLOTS ON REQUESTED DAY]\n{prefetched_free_slots}"
    if prefetched_conflict:
        instructions += f"\n[CONFLICT STATUS]\n{prefetched_conflict}"
    if history_compact:
        instructions += f"\n[RECENT HISTORY]\n{json.dumps(history_compact, separators=(',', ':'))}"
    if conversation_context:
        lines = []
        for turn in conversation_context[-12:]:
            role = turn.get("role", "")
            raw_content = turn.get("content") or ""
            if isinstance(raw_content, list):
                raw_content = " ".join(str(x) for x in raw_content if x)
            content = str(raw_content).strip()
            if not content:
                continue
            label = "Contact (" + contact_name + ")" if role == "user" else "Owner"
            lines.append(f"{label}: {content[:300]}{'…' if len(content) > 300 else ''}")
        if lines:
            instructions += "\n[RECENT CONVERSATION]\n" + "\n".join(lines)
            instructions += "\nUse this thread so if they e.g. declined a time you can suggest alternatives instead of repeating."
    return instructions


async def create_scheduler_agent(
    state: SchedulerState,
    current_date: Any = None,
    contact: Any = None,
    history: Any = None,
    *,
    parsed_context: Optional[str] = None,
    request_id: Optional[str] = None,
    history_compact: Optional[list[dict]] = None,
    conversation_context: Optional[list[dict]] = None,
) -> SchedulerAgentSession:
    """Create the Scheduler agent. Supports two modes:
    - Standalone: pass contact and history (full); uses all tools and full instructions.
    - Pipeline: pass parsed_context, request_id, contact, current_date, history_compact; uses compact instructions and no contact/memory tools.
    """
    use_pipeline = parsed_context is not None and request_id is not None and contact is not None and current_date is not None

    if use_pipeline:
        # Check if reasoning trace was injected into parsed_json
        parsed_obj = None
        trace = None
        try:
            parsed_obj = json.loads(parsed_context)
            trace = parsed_obj.pop("_reasoning_trace", None)
            if trace:
                parsed_context = json.dumps(parsed_obj)
        except Exception:
            pass

        # Pre-fetch calendar, preferences, and free slots so the agent
        # doesn't need to waste tool round-trips on these.
        from scheduler.knowledge.tables import appointments_table, free_slots as compute_free_slots, preferences_summary
        from datetime import datetime, timedelta

        today = current_date if hasattr(current_date, 'isoformat') else datetime.now().date()
        from_dt = datetime.combine(today, datetime.min.time())
        to_dt = from_dt + timedelta(days=14)
        cal_rows = appointments_table(state.calendar, from_dt, to_dt)
        prefetched_calendar = json.dumps(cal_rows, separators=(",", ":")) if cal_rows else "No appointments."
        prefetched_prefs = json.dumps(preferences_summary(state.prefs), separators=(",", ":"))

        # Extract the requested day from parsed context to prefetch free slots + conflict
        prefetched_free_slots = None
        prefetched_conflict = None
        try:
            proposed = parsed_obj.get("proposed_times") if parsed_obj else None
            if proposed and isinstance(proposed, list) and len(proposed) > 0:
                first = proposed[0]
                req_day = first.get("date")
                if req_day:
                    d = datetime.strptime(req_day, "%Y-%m-%d").date()
                    slots = compute_free_slots(state.calendar, d, slot_minutes=60, prefs=state.prefs)
                    prefetched_free_slots = json.dumps(slots, separators=(",", ":"))

                # Pre-compute conflict for the proposed slot
                req_start = first.get("start")
                if req_day and req_start:
                    from scheduler.reasoning.constraints import has_conflict as _has_conflict, conflicting_appointments as _conflicting
                    p_start = datetime.fromisoformat(f"{req_day}T{req_start}")
                    req_end = first.get("end")
                    dur = (parsed_obj or {}).get("duration_minutes") or 60
                    p_end = datetime.fromisoformat(f"{req_day}T{req_end}") if req_end else p_start + timedelta(minutes=dur)
                    if _has_conflict(state.calendar, p_start, p_end):
                        conflicts = _conflicting(state.calendar, p_start, p_end)
                        prefetched_conflict = "CONFLICT with: " + json.dumps(conflicts, separators=(",", ":"))
                    else:
                        prefetched_conflict = "No conflict. Slot is clear."
        except Exception:
            pass

        instructions = _build_pipeline_instructions(
            parsed_json=parsed_context,
            request_id=request_id,
            contact_name=contact.name,
            contact_relationship=contact.relationship,
            current_date=current_date,
            history_compact=history_compact,
            conversation_context=conversation_context,
            prefetched_calendar=prefetched_calendar,
            prefetched_prefs=prefetched_prefs,
            prefetched_free_slots=prefetched_free_slots,
            prefetched_conflict=prefetched_conflict,
        )
        
        tools = create_scheduler_tools(state, include_contact_and_memory=False)
    else:
        instructions = SCHEDULER_INSTRUCTIONS
        if current_date:
            instructions += f"\n\n[CURRENT DATE]: {current_date.isoformat()}"
        if contact:
            instructions += f"""
\n[CURRENT CONTACT]
Name: {contact.name}
Role: {contact.relationship}
Tone: {contact.tone}
Constraints: {contact.constraints}
(Adapt your tone and priority accordingly.)"""
        if history:
            history_data = [{"req": h.request_text, "act": h.decision_action, "exp": h.explanation} for h in history]
            instructions += f"\n\n[INTERACTION HISTORY]:\n{json.dumps(history_data, separators=(',', ':'))}"
        tools = create_scheduler_tools(state, include_contact_and_memory=True)

    agent, credential, provider = await create_azure_agent(
        name="RRL-Scheduler",
        instructions=instructions,
        tools=tools,
    )
    return SchedulerAgentSession(agent, credential, provider)
