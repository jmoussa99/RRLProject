"""
Parser agent: extracts intent and entities from the user's raw message.
Output is JSON only to keep tokens low and feed the Scheduler with structured input.
No calendar or history; optional contact context in instructions.
"""
import asyncio
from datetime import date
from typing import Any, Optional

from scheduler.agents._azure_factory import create_azure_agent


PARSER_INSTRUCTIONS = """Extract intent and entities from a scheduling message. Output ONLY JSON, no other text.

Resolve relative dates using [TODAY]. Time ranges: morning=9-12, afternoon=1-5, evening=5-8, lunch=11-3, dinner=5-9.
Duration hints: lunch=60, dinner=90, coffee=30, quick call=15. Use null if unclear.

Output format:
{"intent":"schedule|update|query|other","duration_minutes":<int or null>,"proposed_times":[{"date":"YYYY-MM-DD","start":"HH:MM","end":"HH:MM"}] or null,"title":"","location":"","confidence":"high|medium|low"}
"""


class ParserAgentSession:
    """Lightweight session for Parser agent. Call close() when done."""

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
        result = await self.agent.run(message)
        return result.text if hasattr(result, "text") else str(result).strip()


async def create_parser_agent(
    contact_name: str = "",
    contact_relationship: str = "",
    current_date: "date | str | None" = None,
    conversation_context: Optional[list[dict]] = None,
) -> ParserAgentSession:
    """Create Parser agent. No tools; contact context passed in instructions to save tokens."""
    instructions = PARSER_INSTRUCTIONS
    if current_date:
        d = current_date.isoformat() if hasattr(current_date, "isoformat") else str(current_date)
        instructions += f"\n[TODAY] {d}  (use this to resolve relative dates like 'tomorrow', 'next Friday', etc.)"
    if contact_name or contact_relationship:
        instructions += f'\n[CONTACT] Name: {contact_name}; Relationship: {contact_relationship}'
    
    if conversation_context:
        lines = []
        # Usually we only need the last few lines to resolve pronouns/implied dates
        for turn in conversation_context[-6:]:
            role = turn.get("role", "")
            raw_content = turn.get("content") or ""
            if isinstance(raw_content, list):
                raw_content = " ".join(str(x) for x in raw_content if x)
            content = str(raw_content).strip()
            if not content:
                continue
            label = "Contact (" + contact_name + ")" if role == "user" else "Assistant"
            lines.append(f"{label}: {content}")
        if lines:
            instructions += "\n[RECENT CONVERSATION (Use to resolve 'it', 'that time', etc)]\n" + "\n".join(lines)

    agent, credential, provider = await create_azure_agent(
        name="RRL-Parser",
        instructions=instructions,
        tools=[],
    )
    return ParserAgentSession(agent, credential, provider)
