"""
Memory system for tracking interactions, decisions, and feedback.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List, Dict
import uuid

@dataclass
class Interaction:
    id: str
    contact_name: str  # Link by name for simplicity in this demo
    request_text: str
    decision_action: str # "schedule", "reject", "propose"
    explanation: str
    timestamp: datetime = field(default_factory=datetime.now)
    user_feedback: Optional[bool] = None # True=Approved, False=Rejected

    def to_dict(self):
        return {
            "id": self.id,
            "contact": self.contact_name,
            "request": self.request_text,
            "action": self.decision_action,
            "explanation": self.explanation,
            "time": self.timestamp.isoformat(),
            "feedback": self.user_feedback
        }

class MemoryStore:
    """Tracks history of interactions to enable learning."""
    def __init__(self):
        self._interactions: List[Interaction] = []

    def log_interaction(self, contact_name: str, request_text: str, decision_action: str, explanation: str) -> Interaction:
        i = Interaction(
            id=str(uuid.uuid4()),
            contact_name=contact_name,
            request_text=request_text,
            decision_action=decision_action,
            explanation=explanation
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
        relevant = [i for i in self._interactions if i.contact_name.lower() == contact_name.lower()]
        return sorted(relevant, key=lambda x: x.timestamp, reverse=True)[:limit]

    def get_learned_patterns(self) -> str:
        """Simulate extracting learned patterns from history."""
        # In a real system, this would analyze the _interactions list.
        # For this demo, we'll return a static summary or simple derivation.
        rejected_count = sum(1 for i in self._interactions if i.user_feedback is False)
        if rejected_count > 2:
            return "Observation: User has been rejecting many recent proposals. Recommendation: Be more conservative with scheduling."
        return "Observation: Scheduling flow is stable."
