"""
Orchestrator: runs Parser → Scheduler → Communicator with compact data flow to optimize tokens.
Falls back to single Scheduler agent if parsing fails so core behavior is unchanged.
"""
import json
import logging
import re
from datetime import date, datetime
from typing import Any, Optional

from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.env.requests import RequestStore
from scheduler.agents.parser_agent import create_parser_agent
from scheduler.agents.scheduler_agent import create_scheduler_agent
from scheduler.agents.communicator_agent import run_communicator

logger = logging.getLogger(__name__)


def _extract_json(text: str) -> Optional[dict]:
    """Extract first JSON object from parser output."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
    return None


def _parsed_to_request(
    request_store: RequestStore,
    raw_text: str,
    requester: str,
    parsed: dict,
) -> str:
    """Create IncomingRequest from parsed JSON; return request_id."""
    proposed_start = None
    proposed_end = None
    duration_minutes = parsed.get("duration_minutes")
    proposed_times = parsed.get("proposed_times") or []
    if proposed_times and isinstance(proposed_times, list) and len(proposed_times) > 0:
        first = proposed_times[0]
        if isinstance(first, dict):
            d = first.get("date")
            s = first.get("start")
            e = first.get("end")
            if d and s:
                try:
                    proposed_start = datetime.fromisoformat(f"{d}T{s}")
                    if e:
                        proposed_end = datetime.fromisoformat(f"{d}T{e}")
                    elif duration_minutes:
                        from datetime import timedelta
                        proposed_end = proposed_start + timedelta(minutes=duration_minutes)
                    else:
                        from datetime import timedelta
                        proposed_end = proposed_start + timedelta(hours=1)
                except (ValueError, TypeError):
                    pass
    r = request_store.add_request(
        raw_text=raw_text,
        requester=requester,
        proposed_start=proposed_start,
        proposed_end=proposed_end,
        duration_minutes=duration_minutes,
        activity_type=parsed.get("activity_type", "meeting"),
        location=parsed.get("location") or None,
    )
    return r.id


async def run_pipeline(
    state: SchedulerState,
    user_message: str,
    contact_name: str,
    contact: Any,
    current_date: date,
) -> str:
    """
    Run Parser → Scheduler → (optional) Communicator. Return final chat reply.
    On parser failure, fall back to single Scheduler agent with full context.
    """
    # 1) Parser (inject today's date so it can resolve "tomorrow", "next week", etc.)
    parser = await create_parser_agent(
        contact_name=contact.name if contact else "",
        contact_relationship=contact.relationship if contact else "",
        current_date=current_date,
    )
    try:
        parser_out = await parser.run(user_message)
    except Exception as e:
        logger.debug("Parser failed, falling back to single agent: %s", e)
        parser_out = None
    finally:
        await parser.close()

    parsed = _extract_json(parser_out) if parser_out else None
    if not parsed or not isinstance(parsed, dict):
        # Fallback: single Scheduler agent (original behavior)
        history_objs = state.memory_store.get_history(contact_name, limit=5)
        session = await create_scheduler_agent(
            state,
            current_date=current_date,
            contact=contact,
            history=history_objs,
        )
        try:
            return await session.run(user_message)
        finally:
            await session.close()

    # 2) Request and compact history
    request_id = _parsed_to_request(
        state.request_store,
        user_message,
        contact_name,
        parsed,
    )
    history_objs = state.memory_store.get_history(contact_name, limit=3)
    history_compact = [
        {"req": h.request_text[:80], "act": h.decision_action, "exp": (h.explanation or "")[:60]}
        for h in history_objs
    ]
    parsed_str = json.dumps(parsed, separators=(",", ":"))

    # 3) Scheduler (pipeline mode)
    session = await create_scheduler_agent(
        state,
        current_date=current_date,
        contact=contact,
        parsed_context=parsed_str,
        request_id=request_id,
        history_compact=history_compact if history_compact else None,
    )
    try:
        scheduler_reply = await session.run("Process the request above.")
    finally:
        await session.close()

    # 4) Pending decision?
    decision = state.request_store.get_latest_decision_for_request(request_id)
    if not decision:
        return scheduler_reply

    # 5) Communicator (skip if no contact)
    if not contact:
        return scheduler_reply
    try:
        comm = await run_communicator(decision, contact)
        chat_reply = comm.get("chat_reply", "").strip() or scheduler_reply
        draft = comm.get("draft_message_to_requester", "").strip()
        if draft:
            state.request_store.update_decision_draft(decision.id, draft)
        return chat_reply
    except Exception as e:
        logger.debug("Communicator failed, using Scheduler reply: %s", e)
        return scheduler_reply
