"""
Parser agent: extracts intent and entities from the user's raw message.
Output is JSON only to keep tokens low and feed the Scheduler with structured input.
No calendar or history; optional contact context in instructions.
"""
import asyncio
from typing import Any, Optional

from scheduler.agents._azure_factory import create_azure_agent


PARSER_INSTRUCTIONS = """You are a scheduling request parser. Extract intent and entities from the user message.

Output ONLY a single JSON object, no other text:
{"intent":"schedule"|"update"|"query"|"other","duration_minutes":<number or null>,"proposed_times":[{"date":"YYYY-MM-DD","start":"HH:MM","end":"HH:MM"}],"title":"","location":""}

Rules:
- intent: "schedule" (new meeting), "update" (change existing), "query" (e.g. am I free?), "other"
- proposed_times: only if user mentioned specific time(s); use null if unclear
- duration_minutes: infer (e.g. "lunch"=60); null if unknown
- title/location: empty string if not stated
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
) -> ParserAgentSession:
    """Create Parser agent. No tools; contact context passed in instructions to save tokens."""
    instructions = PARSER_INSTRUCTIONS
    if current_date:
        d = current_date.isoformat() if hasattr(current_date, "isoformat") else str(current_date)
        instructions += f"\n[TODAY] {d}  (use this to resolve relative dates like 'tomorrow', 'next Friday', etc.)"
    if contact_name or contact_relationship:
        instructions += f'\n[CONTACT] Name: {contact_name}; Relationship: {contact_relationship}'
    agent, credential, provider = await create_azure_agent(
        name="RRL-Parser",
        instructions=instructions,
        tools=[],
    )
    return ParserAgentSession(agent, credential, provider)
