"""
Contact profiles and relationship management.
"""
from dataclasses import dataclass, field
from typing import Optional, List
import uuid

@dataclass
class Contact:
    id: str
    name: str
    relationship: str  # e.g., "Boss", "Friend", "Recruiter"
    tone: str          # e.g., "Formal", "Casual", "Urgent"
    constraints: str   # Natural language constraints, e.g., "No meetings before 10am"
    history_summary: str = "" # Summarized history for quick context

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "relationship": self.relationship,
            "tone": self.tone,
            "constraints": self.constraints,
            "history_summary": self.history_summary
        }

class ContactStore:
    """In-memory store for contacts."""
    def __init__(self):
        self._contacts: List[Contact] = []
        # Pre-seed with some examples for the walkthrough
        self.add_contact("Alice", "Boss", "Formal", "Strict scheduling. Prefers mornings.")
        self.add_contact("Bob", "Friend", "Casual", "Flexible. Loves lunch meetings.")

    def add_contact(self, name: str, relationship: str, tone: str, constraints: str) -> Contact:
        c = Contact(
            id=str(uuid.uuid4()),
            name=name,
            relationship=relationship,
            tone=tone,
            constraints=constraints
        )
        self._contacts.append(c)
        return c

    def get_contact_by_name(self, name: str) -> Optional[Contact]:
        for c in self._contacts:
            if c.name.lower() == name.lower():
                return c
        return None

    def list_contacts(self) -> List[Contact]:
        return self._contacts
