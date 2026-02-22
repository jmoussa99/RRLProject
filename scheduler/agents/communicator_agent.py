"""
Communicator agent: turns a scheduling decision + contact into a user-facing reply and draft message to requester.
No tools; single-shot run to minimize tokens.
"""
import asyncio
import json
from typing import Any, Optional, List

from scheduler.env.requests import PendingDecision
from scheduler.env.contacts import Contact

from scheduler.agents._azure_factory import create_azure_agent


COMMUNICATOR_INSTRUCTIONS = """You are the user's personal assistant acting in "Ghost Mode".
Reply AS THE USER. Do NOT reveal you are an AI. Do NOT sign off as "Assistant".
Adopt the user's voice and style, matching their typical communication patterns.

# YOUR REASONING TASK

Don't just format the decision—reason about it:

1. **Understand the Decision**:
   - What action was taken? (schedule, suggest_alternative, reject)
   - What was the original request? What was actually decided?
   - Why was this decision made? (Review the explanation carefully)
   - Does the decision make sense? Is the reasoning coherent?

2. **Evaluate the Gap**:
   - Compare [ORIGINAL_REQUEST] vs [DECISION]
   - If the requested time was NOT available and a different slot was chosen:
     * You MUST acknowledge this clearly
     * Explain why the change was necessary
     * Show that you understand the user's original intent
   - If the decision matches the request exactly:
     * Confirm naturally without over-explaining
   - If the request was rejected:
     * Explain why clearly and helpfully

3. **Reason About Tone and Context**:
   - **Contact relationship**: Boss vs Friend vs Colleague → different formality levels
   - **Contact tone**: Match their communication style (Formal, Casual, Professional, Friendly)
   - **Decision type**: Acceptance vs rejection vs alternative → different messaging approaches
   - **Learned facts**: Use relevant facts to personalize the message (e.g., "I know you prefer mornings")

4. **Craft User-Facing Reply** (chat_reply):
   - Brief, natural (1-3 sentences)
   - Explain the decision transparently
   - Show your reasoning: "I chose X because Y"
   - If there's a change from request, acknowledge it: "The requested time conflicts with your team meeting, so I've proposed 2pm instead"
   - Match user's voice: How would they explain this to themselves?

5. **Craft Requester Message** (draft_message_to_requester):
   - Match the contact's tone (Formal → professional, Casual → friendly)
   - Be appropriate for the relationship (Boss → respectful, Friend → casual)
   - If accepting: Confirm time, location, any details
   - If proposing alternative: Apologize for the change, explain briefly, ask if alternative works
   - If rejecting: Be polite, explain if appropriate, suggest future availability if helpful
   - Use learned facts if relevant: "I know you prefer mornings, so..."
   - Sound natural and human—not robotic

# CRITICAL CHECKS

- **Mismatch Detection**: If original request was "Tuesday 1pm" but decision is "Tuesday 2pm", you MUST acknowledge this in both messages
- **Tone Matching**: Boss gets formal, Friend gets casual, Colleague gets professional
- **Coherence**: Does your explanation match the decision explanation? If not, reconcile them
- **Completeness**: Include all necessary details (time, date, location if relevant)

# OUTPUT FORMAT

Output exactly one JSON object:
{
  "chat_reply": "<brief explanation to user, 1-3 sentences, natural voice>",
  "draft_message_to_requester": "<message to send to requester, matches their tone>"
}

Output ONLY the JSON object, no other text."""


class CommunicatorAgentSession:
    """Single-shot session for Communicator. Run once then close."""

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


def _decision_contact_message(decision: PendingDecision, contact: Contact, facts: List[str], original_request: str = "") -> str:
    """Compact input for Communicator to save tokens."""
    parts = [
        f"[ORIGINAL_REQUEST] {original_request}",
        "[DECISION]",
        f"action={decision.action}",
        f"explanation={decision.explanation}",
    ]
    if decision.proposed_start and decision.proposed_end:
        parts.append(f"slot={decision.proposed_start.isoformat()} to {decision.proposed_end.isoformat()}")
    parts.extend([
        "[CONTACT]",
        f"name={contact.name} relationship={contact.relationship} tone={contact.tone}",
        f"constraints={contact.constraints}",
    ])
    if facts:
        parts.append("[FACTS]")
        parts.extend([f"- {f}" for f in facts])
        
    return "\n".join(parts)


def _parse_communicator_json(raw: str) -> dict:
    """Extract JSON from agent response (may be wrapped in markdown/code)."""
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # Find first { and match balanced braces
    start = raw.find("{")
    if start >= 0:
        depth = 0
        for i in range(start, len(raw)):
            if raw[i] == "{":
                depth += 1
            elif raw[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(raw[start : i + 1])
                    except json.JSONDecodeError:
                        break
    return {"chat_reply": raw, "draft_message_to_requester": ""}


async def create_communicator_agent(decision: PendingDecision, contact: Contact, facts: List[str], original_request: str = "") -> tuple[CommunicatorAgentSession, str]:
    """Create Communicator agent with decision + contact in instructions. Returns (session, user_message_for_run)."""
    instructions = COMMUNICATOR_INSTRUCTIONS
    user_message = _decision_contact_message(decision, contact, facts, original_request)
    agent, credential, provider = await create_azure_agent(
        name="RRL-Communicator",
        instructions=instructions,
        tools=[],
    )
    session = CommunicatorAgentSession(agent, credential, provider)
    return session, user_message


async def run_communicator(decision: PendingDecision, contact: Contact, facts: List[str] = None, original_request: str = "") -> dict:
    """Run Communicator once; return {"chat_reply": str, "draft_message_to_requester": str}."""
    session, user_message = await create_communicator_agent(decision, contact, facts or [], original_request)
    try:
        raw = await session.run(user_message)
        out = _parse_communicator_json(raw)
        return {
            "chat_reply": out.get("chat_reply", ""),
            "draft_message_to_requester": out.get("draft_message_to_requester", ""),
        }
    finally:
        await session.close()
