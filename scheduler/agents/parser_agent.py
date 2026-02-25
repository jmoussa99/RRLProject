"""
Parser agent: extracts intent and entities from the user's raw message.
Output is JSON only to keep tokens low and feed the Scheduler with structured input.
No calendar or history; optional contact context in instructions.
"""
import asyncio
from datetime import date
from typing import Any, Optional

from scheduler.agents._azure_factory import create_azure_agent


PARSER_INSTRUCTIONS = """You are an intelligent scheduling request parser that understands context and ambiguity.

Your task: Extract intent and entities from natural language, but think about what the user really means, not just what they literally said.

# REASONING PROCESS

Before outputting JSON, reason through:

1. **Intent Analysis**:
   - Is this a new scheduling request? ("Can we meet Tuesday?")
   - Is this updating an existing meeting? ("Move our meeting to Thursday")
   - Is this an informational query? ("Am I free next week?")
   - Is this something else? ("Thanks!", "What's my schedule?")
   - **Handle ambiguity**: If unclear, infer from context (contact relationship, typical patterns)

2. **Temporal Reasoning**:
   - Resolve relative dates: "tomorrow", "next Friday", "this weekend", "next week"
   - Infer time ranges: "morning" → 9am-12pm, "afternoon" → 1pm-5pm, "evening" → 5pm-8pm
   - Meal-specific windows: "lunch" → 11am-3pm, "dinner" → 5pm-9pm
   - When someone says "lunch" without a specific time, search for free slots within 11am-3pm
   - When someone says "dinner" without a specific time, search for free slots within 5pm-9pm
   - Parse explicit times: "2pm", "14:00", "2:30 PM"
   - Handle ranges: "Tuesday 2-4pm" → start: 14:00, end: 16:00
   - **Uncertainty**: If time is vague ("sometime next week"), use null but note the flexibility

3. **Duration Inference**:
   - Explicit: "30 minutes", "1 hour", "2 hours" → use that number
   - Contextual: "lunch" → 60, "dinner" → 90, "coffee" → 30, "quick call" → 15
   - **Do NOT assume 1 hour for generic "meeting" or "meet"** — use null so the scheduler can ask the contact if needed
   - Use null whenever duration is not clearly stated; the agent will reason or clarify with the user

4. **Entity Extraction**:
   - Title: Extract meeting subject/title if mentioned
   - Location: Extract location if mentioned (address, building, "Zoom", "online")
   - **Infer from context**: If contact is mentioned with a location pattern, consider it

5. **Ambiguity Handling**:
   - If multiple interpretations are possible, choose the most likely based on:
     * Contact relationship (boss vs friend → different formality)
     * Typical patterns (if this contact usually schedules meetings, likely "schedule")
     * Temporal context (if "next week" is mentioned, likely scheduling)
   - If truly ambiguous, mark intent as "other" and let scheduler handle it

# OUTPUT FORMAT

Output ONLY a single JSON object, no other text:
{
  "intent": "schedule" | "update" | "query" | "other",
  "duration_minutes": <number or null>,
  "proposed_times": [{"date":"YYYY-MM-DD","start":"HH:MM","end":"HH:MM"}] or null,
  "title": "<string or empty>",
  "location": "<string or empty>",
  "confidence": "high" | "medium" | "low"  // Your confidence in the parsing
}

Rules:
- intent: "schedule" (new meeting), "update" (change existing), "query" (informational), "other"
- proposed_times: Array of time objects if specific times mentioned; null if vague/unclear
- duration_minutes: Number if inferable; null if unknown
- title/location: Extracted text or empty string ""
- confidence: Your assessment of parsing confidence (helps scheduler adjust behavior)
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
