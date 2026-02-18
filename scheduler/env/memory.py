"""
Memory system for tracking interactions, decisions, and feedback.

Pattern analysis is powered by an LLM prompt when available,
with a deterministic fallback for offline use.
"""
import logging
import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional, List
import uuid

from scheduler.env.persistence import load_json, save_json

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
    decision_action: str  # "schedule", "reject", "propose", "outbound_reschedule"
    explanation: str
    timestamp: datetime = field(default_factory=datetime.now)
    user_feedback: Optional[bool] = None  # True=Approved, False=Rejected
    reasoning_trace: Optional[str] = None  # Per-response reasoning for UI trace

    def to_dict(self):
        return {
            "id": self.id,
            "contact": self.contact_name,
            "request": self.request_text,
            "action": self.decision_action,
            "explanation": self.explanation,
            "time": self.timestamp.isoformat(),
            "feedback": self.user_feedback,
            "reasoning_trace": self.reasoning_trace,
        }
    
    @classmethod
    def from_dict(cls, d: dict):
        return cls(
            id=d["id"],
            contact_name=d["contact"],
            request_text=d["request"],
            decision_action=d["action"],
            explanation=d["explanation"],
            timestamp=datetime.fromisoformat(d["time"]),
            user_feedback=d.get("feedback"),
            reasoning_trace=d.get("reasoning_trace"),
        )


class MemoryStore:
    """Tracks history of interactions to enable learning."""

    def __init__(self):
        self._interactions: List[Interaction] = []
        self._facts: dict[str, List[str]] = {} # contact_name -> list of facts
        self._load()

    def _load(self):
        data = load_json("memory.json", default={"interactions": [], "facts": {}})
        self._interactions = [Interaction.from_dict(i) for i in data.get("interactions", [])]
        self._facts = data.get("facts", {})

    def _save(self):
        data = {
            "interactions": [i.to_dict() for i in self._interactions],
            "facts": self._facts
        }
        save_json("memory.json", data)

    def log_interaction(
        self,
        contact_name: str,
        request_text: str,
        decision_action: str,
        explanation: str,
        reasoning_trace: Optional[str] = None,
    ) -> Interaction:
        i = Interaction(
            id=str(uuid.uuid4()),
            contact_name=contact_name,
            request_text=request_text,
            decision_action=decision_action,
            explanation=explanation,
            reasoning_trace=reasoning_trace,
        )
        self._interactions.append(i)
        self._save()
        return i

    def record_feedback(self, interaction_id: str, approved: bool):
        for i in self._interactions:
            if i.id == interaction_id:
                i.user_feedback = approved
                self._save()
                break
    
    def add_fact(self, contact_name: str, fact: str):
        """Add a learned fact about a contact."""
        if contact_name not in self._facts:
            self._facts[contact_name] = []
        if fact not in self._facts[contact_name]:
            self._facts[contact_name].append(fact)
            self._save()

    def get_facts(self, contact_name: str) -> List[str]:
        return self._facts.get(contact_name, [])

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
