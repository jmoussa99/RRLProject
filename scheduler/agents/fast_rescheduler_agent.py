from typing import Any, Optional
import json

from scheduler.tools.scheduler_tools import SchedulerState, create_scheduler_tools
from scheduler.agents._azure_factory import create_azure_agent

FAST_RESCHEDULER_INSTRUCTIONS = """You are a FAST Rescheduling Agent operating in "Ghost Mode".
Your ONLY job is to update an existing meeting and text the contact.

# STRICT STEP-BY-STEP WORKFLOW:
1. You MUST call `get_calendar(days_ahead=7)` immediately to find the ID of the existing appointment with the contact.
2. Look at the `[PARSED UPDATE INTENT]` to see the new time the contact requested.
3. Call `check_conflict` with the new time to ensure it works. You MUST pass `exclude_appointment_id` with the ID from step 1, so you don't conflict with the meeting you are currently trying to move!
4. You MUST call `update_appointment(appointment_id=..., start_iso=..., end_iso=...)` to actually change the calendar. DO NOT SKIP THIS STRIP. Do not ask for confirmation. Just do it.
5. If the new time causes a conflict with someone else, you can use `send_message_to_contact` to message that other person to move them, OR you can tell the current contact that the time is taken.

# GHOST MODE CHATTING (CRITICAL)
Your final text output is directly sent to the contact via a messaging app. You are roleplaying AS THE USER texting their contact.
- Do NOT sound like an AI assistant. Never say "I have updated your calendar" or "I let Sarah know".
- DO sound like a human texting them directly: "Done, moved our meeting to 10:30!" or "Sounds good, see you at 11."
- If there's a conflict you can't resolve: "Ah actually 10:30 clashes with another meeting, can we do 11:30?"
- Output ONLY the natural text message reply. No markdown, no analysis, no internal thoughts.
"""

class FastReschedulerSession:
    """Session for the Fast Rescheduler agent."""

    def __init__(self, agent: Any, credential: Any, provider: Any):
        self.agent = agent
        self._credential = credential
        self._provider = provider

    async def close(self) -> None:
        if self._provider:
            if hasattr(self._provider, "__aexit__"):
                await self._provider.__aexit__(None, None, None)
            elif hasattr(self._provider, "close"):
                import asyncio
                if asyncio.iscoroutinefunction(getattr(self._provider, "close", None)):
                    await self._provider.close()
                else:
                    self._provider.close()
        if self._credential:
            await self._credential.__aexit__(None, None, None)

    async def run(self, message: str) -> str:
        result = await self.agent.run(message)
        return result.text if hasattr(result, "text") else str(result).strip()

async def create_fast_rescheduler_agent(
    state: SchedulerState,
    contact_name: str,
    parsed_json: str,
    conversation_context: Optional[list[dict]] = None,
) -> FastReschedulerSession:
    """Create the fast rescheduler agent."""
    
    instructions = FAST_RESCHEDULER_INSTRUCTIONS
    instructions += f"\n[CONTACT TO CHAT WITH] {contact_name}"
    instructions += f"\n[PARSED UPDATE INTENT]\n{parsed_json}"

    if conversation_context:
        lines = []
        for turn in conversation_context[-6:]:
            role = turn.get("role", "")
            raw_content = turn.get("content") or ""
            if isinstance(raw_content, list):
                raw_content = " ".join(str(x) for x in raw_content if x)
            content = str(raw_content).strip()
            if not content:
                continue
            label = "Contact (" + contact_name + ")" if role == "user" else "You"
            lines.append(f"{label}: {content}")
        if lines:
            instructions += "\n[RECENT CHAT HISTORY]\n" + "\n".join(lines)

    # Give it only the essential tools to keep it fast
    all_tools = create_scheduler_tools(state, include_contact_and_memory=True) # Ensure send_message_to_contact is available
    allowed_names = {'get_calendar', 'update_appointment', 'check_conflict', 'get_preferences', 'get_free_slots', 'send_message_to_contact'}
    tools = [t for t in all_tools if t.__name__ in allowed_names]

    agent, credential, provider = await create_azure_agent(
        name="RRL-FastRescheduler",
        instructions=instructions,
        tools=tools,
    )
    return FastReschedulerSession(agent, credential, provider)
