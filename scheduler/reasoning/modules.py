"""
Modular reasoning components for decision support.
"""
from typing import List, Dict, Any, Optional
from datetime import datetime
from scheduler.env.contacts import Contact
from scheduler.env.preferences import UserPreferences

class ReasoningEngine:
    """Orchestrates reasoning modules to evaluate scheduling options."""
    
    def __init__(self, prefs: UserPreferences):
        self.prefs = prefs

    def evaluate_priority(self, contact: Optional[Contact], request_text: str) -> str:
        """Determine priority based on relationship and urgency keywords."""
        if not contact:
            return "Medium (Unknown Sender)"
        
        priority = "Medium"
        reason = ""
        
        # Relationship-based priority
        if contact.relationship.lower() in ["boss", "executive", "vip"]:
            priority = "High"
            reason = f"Sender is {contact.relationship}"
        elif contact.relationship.lower() in ["recruiter"]:
            priority = "High"
            reason = "Job opportunity related"
        elif contact.relationship.lower() in ["friend", "peer"]:
            priority = "Low"
            reason = f"Sender is {contact.relationship}"

        # Text-based urgency overrides
        lower_text = request_text.lower()
        if "urgent" in lower_text or "asap" in lower_text or "emergency" in lower_text:
            priority = "Critical"
            reason += " + Detected urgency keywords"
        
        return f"{priority} ({reason.strip(' +')})"

    def check_constraints(self, contact: Optional[Contact], proposed_time: datetime) -> List[str]:
        """Check hard and soft constraints."""
        issues = []
        
        # Check global preferences
        if self.prefs.prefer_afternoon and proposed_time.hour < 12:
            issues.append("Soft: User prefers afternoon meetings.")
        
        # Check contact-specific constraints
        if contact and contact.constraints:
            # In a real system, we'd use NLP to check against the natural language constraint.
            # Here, we do a simple keyword check for demo purposes.
            if "morning" in contact.constraints.lower() and proposed_time.hour >= 12:
                issues.append(f"Soft: Contact '{contact.name}' prefers mornings.")

        return issues
