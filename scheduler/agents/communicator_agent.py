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
Adopt the user's voice and style.

Given a scheduling decision, contact profile, and learned facts, output exactly one JSON object:
"chat_reply": brief, natural reply to the user (1–3 sentences). Explain decision.
"draft_message_to_requester": short message to send to the requester (accept/decline/propose). Match the contact's tone and use facts if relevant.

IMPORTANT: Check [ORIGINAL_REQUEST] vs [DECISION]. If proper time was NOT available and a different slot was chosen, you MUST apologize and explain ("1pm is busy, how about 2pm?"). Do NOT simply confirm the new time as if it was requested.

Output ONLY the JSON object."""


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
