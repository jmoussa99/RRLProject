"""
Modular reasoning components for decision support.

Priority evaluation and constraint checking are powered by LLM prompts,
with deterministic fallbacks when the LLM is unavailable.
"""
import logging
from typing import List, Optional
from datetime import datetime

from scheduler.env.contacts import Contact
from scheduler.env.preferences import UserPreferences

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

PRIORITY_SYSTEM_PROMPT = """\
You are a scheduling-priority evaluator.
Given a contact's profile and the text of a scheduling request, assess the
priority of this request.

Return ONLY a JSON object with two keys:
  "priority": one of "Critical", "High", "Medium", or "Low"
  "reason":   a short (≤ 20-word) explanation

Rules of thumb (adapt as needed):
- Superiors, executives, VIPs → High unless urgency signals push to Critical.
- Recruiters / career opportunities → High.
- Peers, friends → Low unless the text signals urgency.
- Unknown senders → Medium.
- Urgency signals include words like "urgent", "ASAP", "emergency", but also
  contextual cues such as tight deadlines, escalation language, or medical needs.
"""

CONSTRAINTS_SYSTEM_PROMPT = """\
You are a scheduling-constraint checker.
Given a user's preferences, a contact's profile (with free-text constraints),
and a proposed meeting time, identify any constraint violations.

Return ONLY a JSON object:
{
  "issues": [          // list of strings; empty if no issues
    "Soft: <description>",   // for soft/preference violations
    "Hard: <description>"    // for hard/mandatory violations
  ]
}

Interpret the contact's natural-language constraints carefully.  For example:
- "Prefers mornings" + afternoon slot → Soft violation.
- "No meetings before 10 am" + 9 am slot → Hard violation.
- "Loves lunch meetings" + noon slot → no violation (it's a match).
Combine with the user's own preferences (e.g. prefer_afternoon).
"""


class ReasoningEngine:
    """Orchestrates reasoning modules to evaluate scheduling options."""

    def __init__(self, prefs: UserPreferences):
        self.prefs = prefs

    # ------------------------------------------------------------------
    # Priority evaluation
    # ------------------------------------------------------------------

    def evaluate_priority(self, contact: Optional[Contact], request_text: str) -> str:
        """Determine priority via LLM; falls back to rule-based logic."""
        try:
            return self._evaluate_priority_llm(contact, request_text)
        except Exception:
            logger.debug("LLM priority evaluation unavailable, using fallback", exc_info=True)
            return self._evaluate_priority_fallback(contact, request_text)

    def _evaluate_priority_llm(self, contact: Optional[Contact], request_text: str) -> str:
        from scheduler.llm import llm_json

        # Build rich context from memory stream if available
        memory_context = ""
        if contact and contact.memory_stream:
            # Get last 5 relevant memories
            recent = contact.memory_stream[-5:]
            memory_context = "\n".join([f"- [{m['type']}] {m['content']}" for m in recent])

        if contact:
            user_prompt = (
                f"Request: \"{request_text}\"\n"
                f"Contact: {contact.name} ({contact.relationship})\n"
                f"Tone: {contact.tone}\n"
                f"Known Constraints: {contact.constraints}\n"
                f"Learned Context:\n{memory_context}\n"
            )
        else:
            user_prompt = (
                f"Request: \"{request_text}\"\n"
                f"Contact: Unknown\n"
            )

        # Dynamic System Prompt
        system_prompt = """You are a Priority Reasoning Engine.
Determine the priority (Critical, High, Medium, Low) based on:
1. Relationship (closeness/power dynamic).
2. Urgency signals in text.
3. Historical context (e.g., if they previously rescheduled, maybe higher priority).

Return JSON: {"priority": "...", "reasoning": "Step-by-step logic..."}
"""
        result = llm_json(system_prompt, user_prompt)
        return f"{result.get('priority', 'Medium')} | {result.get('reasoning', '')}"

    @staticmethod
    def _evaluate_priority_fallback(contact: Optional[Contact], request_text: str) -> str:
        """Original deterministic logic (keyword + relationship mapping)."""
        if not contact:
            return "Medium (Unknown Sender)"

        priority = "Medium"
        reason = ""

        if contact.relationship.lower() in ["boss", "executive", "vip"]:
            priority = "Critical" # Boss is critical
            reason = f"Sender is {contact.relationship} (Priority Override)"
        elif contact.relationship.lower() in ["recruiter"]:
            priority = "High"
            reason = "Job opportunity related"
        elif contact.relationship.lower() in ["friend", "peer"]:
            priority = "Low"
            reason = f"Sender is {contact.relationship}"

        lower_text = request_text.lower()
        if "urgent" in lower_text or "asap" in lower_text or "emergency" in lower_text:
            priority = "Critical"
            reason += " + Detected urgency keywords"

        return f"{priority} ({reason.strip(' +')})"

    # ------------------------------------------------------------------
    # Constraint checking
    # ------------------------------------------------------------------

    def check_constraints(self, contact: Optional[Contact], proposed_time: datetime) -> List[str]:
        """Check constraints via LLM; falls back to rule-based logic."""
        try:
            return self._check_constraints_llm(contact, proposed_time)
        except Exception:
            logger.debug("LLM constraint check unavailable, using fallback", exc_info=True)
            return self._check_constraints_fallback(contact, proposed_time)

    def _check_constraints_llm(self, contact: Optional[Contact], proposed_time: datetime) -> List[str]:
        from scheduler.llm import llm_json

        user_prompt = (
            f"User preferences:\n"
            f"  prefer_afternoon: {self.prefs.prefer_afternoon}\n"
            f"  default_buffer_minutes: {self.prefs.default_buffer_minutes}\n"
            f"  max_meetings_per_day: {self.prefs.max_meetings_per_day}\n\n"
        )
        if contact:
            user_prompt += (
                f"Contact: {contact.name}\n"
                f"Relationship: {contact.relationship}\n"
                f"Constraints (free text): \"{contact.constraints}\"\n\n"
            )
        else:
            user_prompt += "Contact: Unknown\n\n"

        user_prompt += f"Proposed meeting time: {proposed_time.strftime('%A %Y-%m-%d %H:%M')}"

        result = llm_json(CONSTRAINTS_SYSTEM_PROMPT, user_prompt)
        issues = result.get("issues", [])
        # Ensure we always return a list of strings
        return [str(i) for i in issues]

    def _check_constraints_fallback(self, contact: Optional[Contact], proposed_time: datetime) -> List[str]:
        """Original deterministic logic (keyword check)."""
        issues: List[str] = []

        if self.prefs.prefer_afternoon and proposed_time.hour < 12:
            issues.append("Soft: User prefers afternoon meetings.")

        if contact and contact.constraints:
            if "morning" in contact.constraints.lower() and proposed_time.hour >= 12:
                issues.append(f"Soft: Contact '{contact.name}' prefers mornings.")

        return issues
