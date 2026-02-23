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
from scheduler.agents.communicator_agent import run_communicator
from scheduler.llm import llm_complete

logger = logging.getLogger(__name__)

_CHAT_SYSTEM_PROMPT = """\
You are a friendly scheduling assistant. The user sent a casual/non-scheduling \
message. Reply briefly (1-2 sentences) in a warm, natural tone. \
If they seem confused, gently remind them you can help with scheduling. \
Do NOT invent calendar data or availability — you have no access to the calendar here."""


_CONDENSE_PROMPT = """\
You convert verbose scheduling-agent output into a SHORT text-message reply.
Rules:
- Write ONLY the final message the user would see in a chat bubble (1-2 sentences, max 3).
- Sound like a real person texting — casual, concrete, natural.
- Report WHAT WAS DONE — not your planning process. Never say "I'll monitor", "Let me check", or "I'll keep you posted".
- Include the key facts: time, date, who it's with, and what action was taken.
- Do NOT include analysis, bullet points, headers, numbered lists, or markdown formatting.
- Do NOT talk about yourself in the third person or describe your reasoning.
- If a conflict was found, briefly say what you did about it.
- If you messaged someone, just say you did — don't describe your plan to do it.
Examples of GOOD replies:
  "Breakfast with Dad is set for Friday at 11am! 🍳"
  "Heads up — 11am conflicts with a client call, so I moved breakfast to 9:30am. Sent Dad a message to confirm."
  "Got it, rescheduled your meeting with Alice to 3pm on Tuesday."
  "Friday 2:30-3:30pm is booked for the Q4 review with Alice ✓"
Examples of BAD replies (never do this):
  "Once Dad responds, I'll finalize the plan..." (planning language)
  "Let me check the calendar and get back to you..." (process description)
  "Based on the information provided: 1. Preferences..." (analysis dump)
Output ONLY the short chat message, nothing else."""


def _clean_chat_reply(raw: str) -> str:
    """Condense verbose scheduler output into a short text-message reply.

    If the output is already short and conversational, return as-is.
    Otherwise use a quick LLM call to produce a natural chat message.
    """
    if not raw or not raw.strip():
        return raw or ""
    text = raw.strip()
    lines = text.splitlines()

    # Already short and clean? Keep as-is.
    if len(lines) <= 2 and len(text) < 200:
        # Quick check it doesn't sound like planning
        planning_phrases = ["i'll monitor", "let me check", "i'll keep", "next steps",
                            "i will proceed", "let me proceed", "i'll finalize"]
        if not any(p in text.lower() for p in planning_phrases):
            return text

    # Use LLM to condense into a real text message
    try:
        return llm_complete(
            system_prompt=_CONDENSE_PROMPT,
            user_prompt=text[:2000],  # Cap input to avoid token waste
            temperature=0.4,
            max_tokens=120,
        )
    except Exception as e:
        logger.debug("Condense LLM failed: %s, using last paragraph fallback", e)
        # Fallback: grab last non-header paragraph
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

    # Fast path 2: Updates and reschedules skip the deep reasoning pipeline
    if parsed and isinstance(parsed, dict) and parsed.get("intent") == "update" and contact:
        from scheduler.agents.fast_rescheduler_agent import create_fast_rescheduler_agent
        parsed_str = json.dumps(parsed, separators=(",", ":"))
        session = await create_fast_rescheduler_agent(
            state,
            contact_name=contact_name,
            parsed_json=parsed_str,
            conversation_context=conversation_context,
        )
        try:
            reply = await session.run("Process the calendar update.")
            reply = reply.strip()
            # The reply IS the text message to the contact. Since we are in Ghost Mode, this is all we need.
            return (reply, f"Fast Rescheduler Agent bypassed deep reasoning for speed.\n\nAction: {reply}")
        except Exception as e:
            logger.debug("Fast rescheduler failed, falling back to full pipeline: %s", e)
        finally:
            await session.close()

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
    
    if contact:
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

    # Inject this trace into the context so the Agent sees the "Thinking"
    parsed_context_dict = json.loads(parsed_str)
    parsed_context_dict["_reasoning_trace"] = reasoning_trace
    parsed_str = json.dumps(parsed_context_dict)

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


    # 5) Communicator (skip if no contact)
    if not contact:
        return (scheduler_reply, reasoning_trace)
    try:
        # Retrieve learned facts
        facts = state.memory_store.get_facts(contact.name)
        
        # Simple/Naive Learning: If user message contains "I prefer X" or "I hate Y", add to profile.
        # This is a basic implementation of the "Dynamic Persona" feature.
        lower_msg = user_message.lower()
        if "prefer" in lower_msg or "like" in lower_msg or "hate" in lower_msg or "avoid" in lower_msg:
             # Just store the raw sentence for now. A real system would use LLM extraction.
             contact.add_learned_preference(user_message)
             state.contact_store._save()
        
        # Pass the original user message to the communicator so it knows what was asked
        comm = await run_communicator(decision, contact, facts, original_request=user_message)
        
        # In Ghost Mode, the UI shows the conversation between the Owner and the Contact.
        # Therefore, the main reply shown in the chat window should be the draft message to the contact.
        chat_reply = comm.get("chat_reply", "").strip() or _clean_chat_reply(scheduler_reply)
        draft = comm.get("draft_message_to_requester", "").strip()
        
        if draft:
            state.request_store.update_decision_draft(decision.id, draft)
            # Return the draft directly to the chat panel so it looks like the user replied.
            # We DONT add it to notifications for THIS contact to avoid duplication, since the UI will append it directly.
            # We append the agent's internal chat_reply to the reasoning trace for visibility.
            reasoning_trace += f"\n\n--- Agent Internal Status ---\n{chat_reply}"
            return (draft, reasoning_trace)
        
        return (chat_reply, reasoning_trace)
    except Exception as e:
        logger.debug("Communicator failed, using Scheduler reply: %s", e)
        return (scheduler_reply, reasoning_trace)
