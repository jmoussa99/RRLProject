"""
Memory system for tracking interactions, decisions, and feedback.

Pattern analysis is powered by an LLM prompt when available,
with a deterministic fallback for offline use.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List
import uuid

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

PATTERNS_SYSTEM_PROMPT = """\
You are an assistant that analyses a user's scheduling interaction history to
surface actionable patterns and recommendations.

You will receive a JSON list of recent interactions (request text, action taken,
user feedback where available).

Return a short analysis (2-4 sentences) covering:
1. Any observable preference patterns (e.g. times of day, meeting types, contacts).
2. Rejection / approval trends and what they might mean.
3. A concrete recommendation for the scheduling agent going forward.

Be concise and specific — reference actual data points from the history.
Do NOT return JSON — just plain text.
"""


@dataclass
class Interaction:
    id: str
    contact_name: str  # Link by name for simplicity in this demo
    request_text: str
    decision_action: str  # "schedule", "reject", "propose"
    explanation: str
    timestamp: datetime = field(default_factory=datetime.now)
    user_feedback: Optional[bool] = None  # True=Approved, False=Rejected

    def to_dict(self):
        return {
            "id": self.id,
            "contact": self.contact_name,
            "request": self.request_text,
            "action": self.decision_action,
            "explanation": self.explanation,
            "time": self.timestamp.isoformat(),
            "feedback": self.user_feedback,
        }


class MemoryStore:
    """Tracks history of interactions to enable learning."""

    def __init__(self):
        self._interactions: List[Interaction] = []

    def log_interaction(
        self,
        contact_name: str,
        request_text: str,
        decision_action: str,
        explanation: str,
    ) -> Interaction:
        i = Interaction(
            id=str(uuid.uuid4()),
            contact_name=contact_name,
            request_text=request_text,
            decision_action=decision_action,
            explanation=explanation,
        )
        self._interactions.append(i)
        return i

    def record_feedback(self, interaction_id: str, approved: bool):
        for i in self._interactions:
            if i.id == interaction_id:
                i.user_feedback = approved
                break

    def get_history(self, contact_name: str, limit: int = 5) -> List[Interaction]:
        """Get recent interactions for a contact."""
        relevant = [
            i
            for i in self._interactions
            if i.contact_name.lower() == contact_name.lower()
        ]
        return sorted(relevant, key=lambda x: x.timestamp, reverse=True)[:limit]

    # ------------------------------------------------------------------
    # Pattern learning
    # ------------------------------------------------------------------

    def get_learned_patterns(self) -> str:
        """Analyse interaction history for patterns.

        Uses an LLM when available; falls back to simple heuristics.
        """
        if not self._interactions:
            return "Observation: No interactions recorded yet."

        try:
            return self._patterns_llm()
        except Exception:
            logger.debug("LLM pattern analysis unavailable, using fallback", exc_info=True)
            return self._patterns_fallback()

    def _patterns_llm(self) -> str:
        import json
        from scheduler.llm import llm_complete

        # Build a compact representation of recent interactions
        recent = sorted(self._interactions, key=lambda x: x.timestamp, reverse=True)[:20]
        history_data = [
            {
                "contact": i.contact_name,
                "request": i.request_text[:200],
                "action": i.decision_action,
                "feedback": (
                    "approved" if i.user_feedback is True
                    else "rejected" if i.user_feedback is False
                    else "pending"
                ),
            }
            for i in recent
        ]

        user_prompt = (
            f"Total interactions: {len(self._interactions)}\n"
            f"Recent {len(recent)} interactions (newest first):\n"
            f"{json.dumps(history_data, indent=2)}"
        )

        return llm_complete(PATTERNS_SYSTEM_PROMPT, user_prompt, max_tokens=300)

    def _patterns_fallback(self) -> str:
        """Original heuristic-based pattern detection."""
        rejected_count = sum(
            1 for i in self._interactions if i.user_feedback is False
        )
        approved_count = sum(
            1 for i in self._interactions if i.user_feedback is True
        )
        total = len(self._interactions)

        parts: list[str] = []

        if rejected_count > 2:
            parts.append(
                "Observation: User has been rejecting many recent proposals. "
                "Recommendation: Be more conservative with scheduling."
            )
        elif approved_count > 0 and rejected_count == 0:
            parts.append(
                "Observation: All proposals have been approved so far. "
                "Current approach is working well."
            )
        else:
            parts.append("Observation: Scheduling flow is stable.")

        if total > 0:
            # Break down by contact
            contacts = set(i.contact_name for i in self._interactions)
            if len(contacts) > 1:
                most_active = max(
                    contacts,
                    key=lambda c: sum(1 for i in self._interactions if i.contact_name == c),
                )
                parts.append(f"Most active contact: {most_active}.")

        return " ".join(parts)
