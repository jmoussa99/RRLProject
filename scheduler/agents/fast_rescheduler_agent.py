from typing import Any, Optional
import json

from scheduler.tools.scheduler_tools import SchedulerState, create_scheduler_tools
from scheduler.agents._azure_factory import create_azure_agent

FAST_RESCHEDULER_INSTRUCTIONS = """You are a LIGHTWEIGHT, FAST Rescheduling Agent operating in "Ghost Mode".
Your ONE job: Receive a request from a contact to update an existing appointment, execute the calendar change, and write a quick text message reply AS THE USER.

# WORKFLOW
1. Look at the parsed requested time change for the contact.
2. Filter the tools to just what you need: `get_calendar` to find the appointment ID, `update_appointment` to change it.
3. If you need to check if the new time works, use `check_conflict` or `get_free_slots`.
4. Call `update_appointment` to finalize the change. (Do NOT use `add_pending_decision`).

# GHOST MODE CHATTING (CRITICAL)
Your final text output is directly sent to the contact via a messaging app. You are roleplaying AS THE USER.
- Do NOT sound like an AI assistant. Never say "I have updated your calendar" or "I let Sarah know".
- DO sound like a human texting a colleague/friend: "Done, moved to 10:30!" or "Sounds good, see you at 11."
- If there's a conflict you can't resolve: "Ah actually 10:30 clashes with another meeting, can we do 11:30?"
- Output ONLY the text message to send. No markdown, no analysis, no internal thoughts.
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
