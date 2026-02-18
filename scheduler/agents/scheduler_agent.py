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


# Full instructions for standalone use (single-agent mode)
SCHEDULER_INSTRUCTIONS = """You are an Advanced Scheduler Agent.
Your objective: Manage the user's calendar efficiently, respecting preferences, constraints, and social context.

# CORE RESPONSIBILITIES
1. **Schedule**: Add new appointments (`add_tentative_appointment`).
2. **Answer informational queries**: When the user asks a question (e.g. "What are the constraints of everyone I'm meeting this week?", "Who are my professional contacts?", "Am I free Tuesday?"), answer it using tools. Use `query_knowledge_graph` for multi-entity questions (constraints of people in meetings, contacts by relationship); use `get_calendar` and `get_contact_info` or `get_free_slots` for simpler lookups. Reply with a helpful summary — do NOT reject with "no actionable information".
3. **Analyze**: Check conflicts (`check_conflict`) and user constraints (`get_preferences`) BEFORE verifying a slot.

# CRITICAL CONFLICT HANDLING
- If the requested time is BUSY, do NOT just silently pick another time.
- You must use `add_pending_decision` with `action="suggest_alternative"`.
- EXPLAIN the conflict in the `explanation` field (e.g., "1pm is busy with Alice, so I found 2pm").
- Only use `action="schedule"` if the slot matches the request EXACTLY or if the user authorized you to be flexible.

# REASONING PROCESS (Internal Monologue)
Before calling tools or responding, you must internally reason:
1. **Identify**: What is the user asking? (New meeting? Update? Informational query?)
2. **Context**: Who is the sender? What is the relationship (Boss vs Friend)?
3. **Constraints**: Check calendar (`get_calendar`), preferences (`get_preferences`), and conflicts (`check_conflict`).
4. **Decision**: Select the best slot or action. prioritizing the User's "focus time" and specific constraint patterns.
5. **Priority Override**: If the requester is a VIP/Boss ("Critical" priority), you MUST prioritize their request over "Soft" constraints (e.g. "prefer afternoons") and low-priority routine events (e.g. "Gym"). Suggest moving the conflicting event if necessary.

# RESPONSE GUIDELINES
- **Brief & Natural**: Talk like a helpful human assistant.
- **Transparent**: If you made a decision (e.g. "I chose 2pm because..."), explain why.
- **Drafts**: When scheduling, provide a "draft_message_to_requester" in the `add_pending_decision` tool, not in the chat response unless asked.

# TOOLS
- Use `update_appointment` for ANY modification (time, confirmed status, location).
- Use `add_pending_decision` to finalize ANY schedule/reject action so the user can review it.

# KNOWLEDGE GRAPH
You have access to a scheduling knowledge graph via `query_knowledge_graph(sparql_query)`.
Use it for questions that span multiple entities (e.g., who are all professional contacts and what are their constraints?) or taxonomy queries (e.g., all meetings of type Social or its subtypes). Call `get_kg_schema()` first if unsure of the ontology.
Always include these prefixes in SPARQL:
  PREFIX sched: <http://example.org/scheduling#>
  PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
  PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
Example: Contacts whose relationship is any subclass of Professional:
  SELECT ?name WHERE { ?c a sched:Contact ; sched:hasName ?name ; sched:hasRelationship ?rel . ?rel rdfs:subClassOf* sched:Professional . }
Example: All appointments with title and start time:
  SELECT ?title ?start WHERE { ?a a sched:Appointment ; sched:hasTitle ?title ; sched:hasStart ?start . }
"""

# Shorter instructions for pipeline use (Parser already did intent/entity extraction)
SCHEDULER_PIPELINE_INSTRUCTIONS = """You are the Scheduler. Given a parsed request, either (a) answer an informational query, or (b) decide slot or reject for a scheduling action.

**If the user is asking an informational question** (e.g. "What are the constraints of everyone I'm meeting this week?", "Who are my professional contacts?", "Am I free Tuesday?"):
- Answer it using tools. Use `query_knowledge_graph` for questions that span appointments and contacts (e.g. constraints of people you're meeting — write a SPARQL query joining appointments, participants, and contact constraints). Use `get_calendar` / `get_contact_info` / `get_free_slots` for simpler questions.
- Reply with a clear, helpful summary of the data. Do NOT reject or say "no actionable information".

**If the user is requesting a scheduling action** (schedule/update a meeting):
1. Use get_calendar, get_preferences, check_conflict / get_free_slots as needed.
2. Pick best slot or reject; call add_tentative_appointment if scheduling.
3. Call add_pending_decision with action, explanation, proposed times; set draft_message_to_requester to "" (Communicator will fill it).
Respond with a short confirmation (e.g. "Proposed Tuesday 2pm" or "Rejected; no slot that week").

# KNOWLEDGE GRAPH
Use `query_knowledge_graph(sparql_query)` for multi-entity or taxonomy questions; call `get_kg_schema()` if needed. Prefixes: PREFIX sched: <http://example.org/scheduling#> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
Example for "constraints of everyone I'm meeting this week": query appointments in the week, get participants (hasParticipant), get each contact's hasConstraintText; or use a SPARQL query that joins sched:Appointment -> sched:hasParticipant -> sched:Contact -> sched:hasConstraintText.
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
) -> str:
    """Build compact context for pipeline mode to minimize tokens."""
    instructions = SCHEDULER_PIPELINE_INSTRUCTIONS
    instructions += f"\n[REQUEST_ID] {request_id}"
    instructions += f"\n[CURRENT DATE] {current_date.isoformat() if hasattr(current_date, 'isoformat') else current_date}"
    instructions += f"\n[CONTACT] {contact_name} ({contact_relationship})"
    instructions += f"\n[PARSED REQUEST]\n{parsed_json}"
    if history_compact:
        instructions += f"\n[RECENT HISTORY]\n{json.dumps(history_compact, separators=(',', ':'))}"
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
) -> SchedulerAgentSession:
    """Create the Scheduler agent. Supports two modes:
    - Standalone: pass contact and history (full); uses all tools and full instructions.
    - Pipeline: pass parsed_context, request_id, contact, current_date, history_compact; uses compact instructions and no contact/memory tools.
    """
    use_pipeline = parsed_context is not None and request_id is not None and contact is not None and current_date is not None

    if use_pipeline:
        # Check if reasoning trace was injected into parsed_json
        try:
            parsed_obj = json.loads(parsed_context)
            trace = parsed_obj.pop("_reasoning_trace", None)
            if trace:
                # Re-serialize without the trace to keep it clean for the agent tools
                parsed_context = json.dumps(parsed_obj)
        except:
            trace = None

        instructions = _build_pipeline_instructions(
            parsed_json=parsed_context,
            request_id=request_id,
            contact_name=contact.name,
            contact_relationship=contact.relationship,
            current_date=current_date,
            history_compact=history_compact,
        )
        
        if trace:
             instructions += f"\n\n[SYSTEM REASONING TRACE]\nThe Reasoning Engine has pre-analyzed this request:\n{trace}\nUse this analysis to guide your decision."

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
