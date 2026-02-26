"""
Orchestrator: runs Parser → Scheduler → Communicator with compact data flow to optimize tokens.
Falls back to single Scheduler agent if parsing fails so core behavior is unchanged.
"""
import json
import logging
import re
from datetime import date, datetime
from typing import Any, Optional, Tuple

import asyncio

from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.env.requests import RequestStore
from scheduler.agents.parser_agent import create_parser_agent
from scheduler.agents.scheduler_agent import create_scheduler_agent
from scheduler.llm import llm_complete

logger = logging.getLogger(__name__)

_CHAT_SYSTEM_PROMPT = """\
You are a friendly scheduling assistant. The user sent a casual/non-scheduling \
message. Reply briefly (1-2 sentences) in a warm, natural tone. \
If they seem confused, gently remind them you can help with scheduling. \
Do NOT invent calendar data or availability — you have no access to the calendar here."""


def _clean_chat_reply(raw: str) -> str:
    """Strip markdown noise from scheduler output without an LLM call."""
    if not raw or not raw.strip():
        return raw or ""
    text = raw.strip()
    lines = text.splitlines()

    # Already short? Return as-is.
    if len(lines) <= 3 and len(text) < 300:
        return text

    # Grab last non-header, non-bullet paragraphs as the final answer
    non_blank = [l.strip() for l in lines if l.strip()
                 and not l.strip().startswith(('#', '>', '-', '*', '1.', '2.', '3.'))]
    return ' '.join(non_blank[-2:]) if non_blank else text


def _quick_chat_reply(user_message: str, contact_name: str, relationship: str) -> str:
    """Fast conversational reply for non-scheduling messages via the lightweight sync LLM."""
    prompt = f"[Contact: {contact_name} ({relationship})]\nUser says: {user_message}"
    return llm_complete(_CHAT_SYSTEM_PROMPT, prompt, temperature=0.7, max_tokens=150)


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
                    # else: leave proposed_end None so agent does not assume 1hr; it should reason or ask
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
    conversation_context: Optional[list[dict]] = None,
) -> Tuple[str, str]:
    """
    Run Parser → Scheduler → (optional) Communicator.
    Returns (final_chat_reply, reasoning_trace) for per-message trace storage.
    On parser failure, fall back to single Scheduler agent with full context.
    conversation_context: recent chat turns [{"role":"user"|"assistant","content":...}] so the agent can adjust when e.g. contact says "that doesn't work".
    """
    # 1) Parser (inject today's date and conversation context)
    parser = await create_parser_agent(
        contact_name=contact.name if contact else "",
        contact_relationship=contact.relationship if contact else "",
        current_date=current_date,
        conversation_context=conversation_context,
    )
    try:
        parser_out = await parser.run(user_message)
    except Exception as e:
        logger.debug("Parser failed, falling back to single agent: %s", e)
        parser_out = None
    finally:
        await parser.close()

    parsed = _extract_json(parser_out) if parser_out else None

    # Fast path: non-scheduling messages skip the expensive Scheduler+Communicator pipeline
    if parsed and isinstance(parsed, dict) and parsed.get("intent") == "other":
        relationship = contact.relationship if contact else "unknown"
        reply = await asyncio.to_thread(
            _quick_chat_reply, user_message, contact_name, relationship
        )
        return (reply, "Quick chat reply (non-scheduling).")

    # (Removed custom FastReschedulerAgent branch to use proven main agents instead)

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
            reply = await session.run(user_message)
            return (_clean_chat_reply(reply), f"Standalone agent reply.\n\n--- Full Agent Output ---\n{reply}")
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
    
    # Run Dynamic Reasoning BEFORE the agent to generate a comprehensive reasoning trace
    # This demonstrates agentic reasoning capabilities: priority evaluation, case-based reasoning, pattern recognition
    reasoning_trace = "=== REASONING ENGINE ANALYSIS ===\n\n"
    
    is_fast_update = parsed and isinstance(parsed, dict) and parsed.get("intent") == "update"
    
    if is_fast_update:
        reasoning_trace += "Fast Update path: Bypassed deep reasoning engine to execute change quickly.\n\n"
    elif contact:
        # 1. Priority Analysis (with deep reasoning)
        priority_result = state.reasoning_engine.evaluate_priority(contact, user_message)
        reasoning_trace += f"1. PRIORITY ASSESSMENT:\n   {priority_result}\n\n"
        
        # 2. Case-Based Reasoning (find similar past cases)
        try:
            # Extract proposed time from parsed data if available
            proposed_time = None
            if parsed.get("proposed_times") and isinstance(parsed.get("proposed_times"), list) and len(parsed["proposed_times"]) > 0:
                first_time = parsed["proposed_times"][0]
                if isinstance(first_time, dict) and first_time.get("date") and first_time.get("start"):
                    from datetime import datetime
                    try:
                        proposed_time = datetime.fromisoformat(f"{first_time['date']}T{first_time['start']}")
                    except:
                        pass
            
            similar_cases = state.reasoning_engine.find_similar_cases(
                contact=contact,
                activity_type=parsed.get("activity_type", "meeting"),
                proposed_time=proposed_time,
                memory_store=state.memory_store,
            )
            if similar_cases:
                reasoning_trace += f"2. CASE-BASED REASONING:\n"
                reasoning_trace += f"   Found {len(similar_cases)} similar past cases:\n"
                for i, case in enumerate(similar_cases[:3], 1):  # Show top 3
                    interaction = case['interaction']
                    action = interaction.decision_action
                    feedback = "✓ Accepted" if interaction.user_feedback is True else "✗ Rejected" if interaction.user_feedback is False else "? Pending"
                    reasoning_trace += f"   - Case {i}: {action} → {feedback} (similarity: {case['similarity_score']})\n"
                reasoning_trace += "\n"
            else:
                reasoning_trace += "2. CASE-BASED REASONING: No similar past cases found.\n\n"
        except Exception as e:
            logger.debug(f"Case-based reasoning failed: {e}")
            reasoning_trace += "2. CASE-BASED REASONING: Analysis unavailable.\n\n"
        
        # 3. Memory Context (retrieved patterns)
        if contact.memory_stream:
            recent_memories = contact.memory_stream[-3:]  # Last 3 memories
            reasoning_trace += f"3. MEMORY CONTEXT:\n"
            reasoning_trace += f"   Retrieved {len(contact.memory_stream)} total memory items.\n"
            reasoning_trace += f"   Recent context: {len(recent_memories)} items available.\n\n"
        else:
            reasoning_trace += "3. MEMORY CONTEXT: No memory stream available for this contact.\n\n"
    else:
        reasoning_trace += "1. PRIORITY ASSESSMENT: Medium (Unknown Contact - no relationship context)\n\n"
        reasoning_trace += "2. CASE-BASED REASONING: Cannot analyze without contact context.\n\n"
        reasoning_trace += "3. MEMORY CONTEXT: No contact-specific memory available.\n\n"
    
    # 4. Pattern Insights (if available)
    try:
        patterns = state.memory_store.get_learned_patterns()
        if patterns and len(patterns) > 50:  # Meaningful pattern analysis
            reasoning_trace += f"4. LEARNED PATTERNS:\n   {patterns[:200]}...\n\n"
    except Exception as e:
        logger.debug(f"Pattern analysis failed: {e}")
    
    reasoning_trace += "=== END REASONING ANALYSIS ===\n"

    # Keep reasoning_trace for UI/logging but do NOT inject into LLM context
    # to save tokens and reduce latency.

    # 3) Scheduler (pipeline mode)
    session = await create_scheduler_agent(
        state,
        current_date=current_date,
        contact=contact,
        parsed_context=parsed_str,
        request_id=request_id,
        history_compact=history_compact if history_compact else None,
        conversation_context=conversation_context,
    )
    try:
        scheduler_reply = await session.run("Process the request above.")
    finally:
        await session.close()

    # 4) Pending decision?
    decision = state.request_store.get_latest_decision_for_request(request_id)
    if not decision:
        return (_clean_chat_reply(scheduler_reply), reasoning_trace + f"\n\n--- Full Scheduler Output ---\n{scheduler_reply}")

    # Auto-approve if autonomous mode is enabled
    if state.prefs.autonomous_scheduling and decision.action == "schedule":
        state.request_store.approve_decision(decision.id)
        if decision.appointment_id:
            state.calendar.confirm(decision.appointment_id)
        scheduler_reply = scheduler_reply.strip() + " (Automatically confirmed)"
        
    # Update the decision explanation with the Trace for UI visibility
    # (The agent might have written its own explanation, we append our pre-computation)
    full_explanation = f"{decision.explanation}\n\n[System Trace]:\n{reasoning_trace}"
    state.request_store.update_decision_explanation(decision.id, full_explanation)


    # 5) Use the draft the Scheduler already wrote (no separate Communicator call)
    if contact:
        lower_msg = user_message.lower()
        if "prefer" in lower_msg or "like" in lower_msg or "hate" in lower_msg or "avoid" in lower_msg:
             contact.add_learned_preference(user_message)
             state.contact_store._save()

    draft = (decision.draft_message_to_requester or "").strip()
    if draft:
        state.request_store.update_decision_draft(decision.id, draft)
        reasoning_trace += f"\n\n--- Agent Internal Status ---\n{_clean_chat_reply(scheduler_reply)}"
        return (draft, reasoning_trace)

    return (_clean_chat_reply(scheduler_reply), reasoning_trace)
