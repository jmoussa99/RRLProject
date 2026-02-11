"""
Build natural-language explanations for scheduling decisions (PDF: transparency, NLG).

Uses an LLM to produce contextual, persona-aware explanations.
Falls back to template-based output when the LLM is unavailable.
"""
import logging
from datetime import datetime

from scheduler.env.calendar_store import CalendarStore
from scheduler.env.preferences import UserPreferences
from scheduler.reasoning.constraints import conflicting_appointments, respects_blackout

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

EXPLANATION_SYSTEM_PROMPT = """\
You are a scheduling assistant that explains slot suitability in 1-3 concise
sentences.  Be natural and helpful — not robotic.

You will receive structured facts about a proposed time slot (conflicts,
blackouts, preference matches).  Synthesise them into a brief, clear
explanation that a busy professional would appreciate.

Do NOT return JSON — just plain text.
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def explain_why_slot(
    calendar: CalendarStore,
    prefs: UserPreferences,
    start: datetime,
    end: datetime,
    activity_type: str = "meeting",
) -> str:
    """Produce a short explanation for why this slot was chosen or is valid."""
    # Gather the raw facts first (always needed, even for LLM path).
    facts = _gather_facts(calendar, prefs, start, end, activity_type)

    try:
        return _explain_llm(facts, start, end, activity_type)
    except Exception:
        logger.debug("LLM explanation unavailable, using fallback", exc_info=True)
        return _explain_fallback(facts, prefs, start)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _gather_facts(
    calendar: CalendarStore,
    prefs: UserPreferences,
    start: datetime,
    end: datetime,
    activity_type: str,
) -> dict:
    """Collect structured facts about the slot."""
    conflicts = conflicting_appointments(calendar, start, end)
    blackout_ok, blackout_msg = respects_blackout(prefs, start)
    return {
        "conflicts": conflicts,
        "blackout_ok": blackout_ok,
        "blackout_msg": blackout_msg,
        "prefer_afternoon": prefs.prefer_afternoon,
        "is_morning": start.hour < 12,
        "activity_type": activity_type,
    }


def _explain_llm(facts: dict, start: datetime, end: datetime, activity_type: str) -> str:
    from scheduler.llm import llm_complete

    bullet_points: list[str] = []

    if facts["conflicts"]:
        titles = [c["title"] for c in facts["conflicts"]]
        bullet_points.append(f"Conflicts with: {', '.join(titles)}")
    else:
        bullet_points.append("No conflicts with existing appointments")

    if not facts["blackout_ok"]:
        bullet_points.append(f"Blackout issue: {facts['blackout_msg']}")

    if facts["prefer_afternoon"]:
        if facts["is_morning"]:
            bullet_points.append("User prefers afternoon, but this slot is in the morning")
        else:
            bullet_points.append("Matches user's afternoon preference")

    user_prompt = (
        f"Proposed slot: {start.strftime('%A %Y-%m-%d %H:%M')} – "
        f"{end.strftime('%H:%M')} ({activity_type})\n\n"
        f"Facts:\n" + "\n".join(f"- {bp}" for bp in bullet_points)
    )

    return llm_complete(EXPLANATION_SYSTEM_PROMPT, user_prompt, max_tokens=200)


def _explain_fallback(facts: dict, prefs: UserPreferences, start: datetime) -> str:
    """Original template-based explanation."""
    parts: list[str] = []

    if facts["conflicts"]:
        titles = [c["title"] for c in facts["conflicts"]]
        parts.append(f"Conflict with existing: {titles}.")
    else:
        parts.append("No conflict with existing appointments.")

    if not facts["blackout_ok"]:
        parts.append(facts["blackout_msg"])

    if prefs.prefer_afternoon and start.hour < 12:
        parts.append("Note: you prefer afternoon; this is morning.")
    elif prefs.prefer_afternoon:
        parts.append("Matches your preference for afternoon.")

    return " ".join(parts)
