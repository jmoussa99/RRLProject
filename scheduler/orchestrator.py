"""
Orchestrator: runs Parser → Scheduler → Communicator with compact data flow to optimize tokens.
Falls back to single Scheduler agent if parsing fails so core behavior is unchanged.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional, Tuple

import asyncio

from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.env.requests import RequestStore
from scheduler.agents.parser_agent import create_parser_agent
from scheduler.agents.scheduler_agent import create_scheduler_agent
from scheduler.llm import llm_complete
from scheduler.reasoning.constraints import (
    has_conflict,
    meets_buffer_requirement,
    respects_blackout,
    is_outside_work_hours,
    is_outside_user_meeting_window,
    is_outside_contact_availability,
    overlaps_lunch_break,
)

logger = logging.getLogger(__name__)


def _apply_lunch_preference(state: SchedulerState, parsed: dict) -> None:
    """When activity is lunch and user has lunch_break_start/end set, override proposed_times to use that window.
    If only one of start/end is set (e.g. "lunch at 1pm" → start only), infer the other as ±1 hour."""
    if not parsed or not isinstance(parsed, dict):
        return
    activity = (parsed.get("activity_type") or "").lower()
    title = (parsed.get("title") or "").lower()
    if "lunch" not in activity and "lunch" not in title:
        return
    prefs = state.prefs
    lunch_start = prefs.lunch_break_start
    lunch_end = prefs.lunch_break_end
    if not lunch_start and not lunch_end:
        return
    # If only one is set (e.g. user said "lunch at 1pm"), infer the other (default 1 hour)
    if lunch_start and not lunch_end:
        from datetime import datetime, timedelta
        dt = datetime.combine(datetime.today().date(), lunch_start) + timedelta(hours=1)
        lunch_end = dt.time()
    elif lunch_end and not lunch_start:
        from datetime import datetime, timedelta
        dt = datetime.combine(datetime.today().date(), lunch_end) - timedelta(hours=1)
        lunch_start = dt.time()
    proposed_times = parsed.get("proposed_times") or []
    if not proposed_times or not isinstance(proposed_times, list):
        return
    first = proposed_times[0]
    if not isinstance(first, dict) or not first.get("date"):
        return
    first["start"] = lunch_start.strftime("%H:%M")
    first["end"] = lunch_end.strftime("%H:%M")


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


def _build_reasoning_trace_fast(
    state: SchedulerState,
    parsed: dict,
    contact: Any,
    user_message: str,
) -> str:
    """Build the UI reasoning trace using only deterministic (instant) methods.

    Previously this made 2 LLM calls (evaluate_priority + get_learned_patterns)
    that added ~10s of latency while never being used by the scheduling agent.
    """
    trace = "=== REASONING ENGINE ANALYSIS ===\n\n"

    is_fast_update = parsed and isinstance(parsed, dict) and parsed.get("intent") == "update"

    if is_fast_update:
        trace += "Fast Update path: Bypassed deep reasoning engine to execute change quickly.\n\n"
    elif contact:
        priority_result = state.reasoning_engine._evaluate_priority_fallback(contact, user_message)
        trace += f"1. PRIORITY ASSESSMENT:\n   {priority_result}\n\n"

        try:
            proposed_time = None
            proposed_times = parsed.get("proposed_times") or []
            if proposed_times and isinstance(proposed_times, list) and len(proposed_times) > 0:
                first_time = proposed_times[0]
                if isinstance(first_time, dict) and first_time.get("date") and first_time.get("start"):
                    try:
                        proposed_time = datetime.fromisoformat(f"{first_time['date']}T{first_time['start']}")
                    except Exception:
                        pass

            similar_cases = state.reasoning_engine.find_similar_cases(
                contact=contact,
                activity_type=parsed.get("activity_type", "meeting"),
                proposed_time=proposed_time,
                memory_store=state.memory_store,
            )
            if similar_cases:
                trace += "2. CASE-BASED REASONING:\n"
                trace += f"   Found {len(similar_cases)} similar past cases:\n"
                for i, case in enumerate(similar_cases[:3], 1):
                    interaction = case["interaction"]
                    action = interaction.decision_action
                    feedback = (
                        "Accepted" if interaction.user_feedback is True
                        else "Rejected" if interaction.user_feedback is False
                        else "Pending"
                    )
                    trace += f"   - Case {i}: {action} -> {feedback} (similarity: {case['similarity_score']})\n"
                trace += "\n"
            else:
                trace += "2. CASE-BASED REASONING: No similar past cases found.\n\n"
        except Exception as e:
            logger.debug("Case-based reasoning failed: %s", e)
            trace += "2. CASE-BASED REASONING: Analysis unavailable.\n\n"

        if contact.memory_stream:
            trace += "3. MEMORY CONTEXT:\n"
            trace += f"   Retrieved {len(contact.memory_stream)} total memory items.\n"
            trace += f"   Recent context: {len(contact.memory_stream[-3:])} items available.\n\n"
        else:
            trace += "3. MEMORY CONTEXT: No memory stream available for this contact.\n\n"
    else:
        trace += "1. PRIORITY ASSESSMENT: Medium (Unknown Contact - no relationship context)\n\n"
        trace += "2. CASE-BASED REASONING: Cannot analyze without contact context.\n\n"
        trace += "3. MEMORY CONTEXT: No contact-specific memory available.\n\n"

    try:
        patterns = state.memory_store._patterns_fallback()
        if patterns and len(patterns) > 50:
            trace += f"4. LEARNED PATTERNS:\n   {patterns[:200]}...\n\n"
    except Exception as e:
        logger.debug("Pattern analysis failed: %s", e)

    trace += "=== END REASONING ANALYSIS ===\n"
    return trace


_FAST_DRAFT_SYSTEM = """\
Write a 1-2 sentence scheduling confirmation message FROM the calendar owner TO the contact.
Match the tone: Formal for bosses/clients, Casual for friends, Professional for colleagues.
Do NOT reveal you are an AI. Sound natural and human."""


def _try_fast_schedule(
    state: SchedulerState,
    parsed: dict,
    contact: Any,
    contact_name: str,
    request_id: str,
    user_message: str,
    reasoning_trace: str,
) -> Optional[Tuple[str, str]]:
    """Deterministic fast path: schedule directly when there are no conflicts.

    Returns ``(chat_reply, reasoning_trace)`` on success, or ``None`` if the
    request should fall through to the full agent pipeline.
    """
    if parsed.get("intent") != "schedule":
        return None

    proposed_times = parsed.get("proposed_times") or []
    if not proposed_times or not isinstance(proposed_times, list):
        return None

    first = proposed_times[0]
    if not isinstance(first, dict) or not first.get("date") or not first.get("start"):
        return None

    try:
        proposed_start = datetime.fromisoformat(f"{first['date']}T{first['start']}")
    except (ValueError, TypeError):
        return None

    end_str = first.get("end")
    duration = parsed.get("duration_minutes") or 60
    if end_str:
        try:
            proposed_end = datetime.fromisoformat(f"{first['date']}T{end_str}")
        except (ValueError, TypeError):
            proposed_end = proposed_start + timedelta(minutes=duration)
    else:
        proposed_end = proposed_start + timedelta(minutes=duration)

    # Hard-constraint checks -- any failure ⇒ fall through to full agent
    if has_conflict(state.calendar, proposed_start, proposed_end):
        return None

    blackout_ok, _ = respects_blackout(state.prefs, proposed_start, hard_only=True)
    if not blackout_ok:
        return None

    outside, _ = is_outside_work_hours(state.prefs, proposed_start, proposed_end)
    activity_type = parsed.get("activity_type", "meeting")
    is_social = activity_type.lower() in ("lunch", "social", "meal", "dinner")
    if outside and not is_social:
        return None

    # User custom constraints (e.g. "no meetings after 6pm")
    outside_user_window, _ = is_outside_user_meeting_window(state.prefs, proposed_start, proposed_end)
    if outside_user_window:
        return None

    # Contact availability (e.g. "Sarah only 9-5")
    outside_contact, _ = is_outside_contact_availability(contact, proposed_start, proposed_end)
    if outside_contact:
        return None

    # Buffer violation => fall through so the agent can reason about priority waivers
    buffer_mins = state.prefs.default_buffer_minutes
    if buffer_mins and not meets_buffer_requirement(
        state.calendar, proposed_start, proposed_end, buffer_mins
    ):
        return None

    title = parsed.get("title") or "Meeting"
    location = parsed.get("location") or None

    appt = state.calendar.add(
        title=title,
        start=proposed_start,
        end=proposed_end,
        activity_type=activity_type,
        participants=[contact_name] if contact_name else [],
        status="tentative",
        source_request_id=request_id,
        location=location,
    )

    explanation = (
        f"Scheduled '{title}' on {proposed_start.strftime('%A %Y-%m-%d %H:%M')}"
        f" - {proposed_end.strftime('%H:%M')}. No conflicts detected."
    )

    # Generate a tone-matched draft via a single lightweight LLM call
    tone = contact.tone if contact else "professional"
    relationship = contact.relationship if contact else "unknown"
    draft_prompt = (
        f"Contact: {contact_name} ({relationship}, tone={tone})\n"
        f"Action: Confirmed meeting '{title}' for {proposed_start.strftime('%A %b %d at %I:%M %p')}"
        f" - {proposed_end.strftime('%I:%M %p')}"
    )
    if location:
        draft_prompt += f" at {location}"
    draft_prompt += f"\nOriginal request: {user_message[:200]}"

    try:
        draft = llm_complete(_FAST_DRAFT_SYSTEM, draft_prompt, temperature=0.5, max_tokens=120)
    except Exception:
        draft = f"Sounds good! I've got us down for {proposed_start.strftime('%A at %I:%M %p')}."

    decision = state.request_store.add_pending_decision(
        request_id=request_id,
        action="schedule",
        proposed_start=proposed_start,
        proposed_end=proposed_end,
        appointment_id=appt.id,
        explanation=explanation,
        draft_message_to_requester=draft,
    )

    # Auto-approve if autonomous mode is on
    if state.prefs.autonomous_scheduling:
        state.request_store.approve_decision(decision.id)
        state.calendar.confirm(appt.id)
        draft += " (Automatically confirmed)"

    full_explanation = f"{explanation}\n\n[System Trace]:\n{reasoning_trace}"
    state.request_store.update_decision_explanation(decision.id, full_explanation)
    state.request_store.update_decision_draft(decision.id, draft)

    reasoning_trace += "\n\n--- FAST PATH (no agent needed) ---\n" + explanation
    return (draft, reasoning_trace)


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

    # Apply user preferences: e.g. "lunch tomorrow" → use lunch_break_start/end from preferences
    _apply_lunch_preference(state, parsed)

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
    
    # Build reasoning trace for UI using fast deterministic fallbacks only.
    # These are never injected into the LLM context so speed is paramount.
    reasoning_trace = _build_reasoning_trace_fast(state, parsed, contact, user_message)

    # 2b) Fast path: skip the agent entirely for simple no-conflict scheduling
    fast_result = _try_fast_schedule(
        state, parsed, contact, contact_name,
        request_id, user_message, reasoning_trace,
    )
    if fast_result is not None:
        return fast_result

    # 3) Scheduler (pipeline mode) -- only reached when fast path cannot handle it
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

    # Auto-approve/reject if autonomous mode is enabled
    if state.prefs.autonomous_scheduling:
        if decision.action == "schedule":
            state.request_store.approve_decision(decision.id)
            if decision.appointment_id:
                state.calendar.confirm(decision.appointment_id)
            scheduler_reply = scheduler_reply.strip() + " (Automatically confirmed)"
        elif decision.action in ("reject", "suggest_alternative"):
            state.request_store.reject_decision(decision.id)
        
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
    # If decision says "schedule" but no appointment exists (e.g. add_tentative rejected), don't show a success draft
    if decision.action == "schedule" and (not decision.appointment_id or not state.calendar.get(decision.appointment_id)):
        draft = ""
    if draft:
        state.request_store.update_decision_draft(decision.id, draft)
        reasoning_trace += f"\n\n--- Agent Internal Status ---\n{_clean_chat_reply(scheduler_reply)}"
        return (draft, reasoning_trace)

    return (_clean_chat_reply(scheduler_reply), reasoning_trace)
