"""
Contact profiles and relationship management.

Supports LLM-powered inference of relationship, tone, and constraints
from a free-text description when adding a new contact.
"""
import logging
import json
from dataclasses import dataclass, asdict, field
from typing import Callable, Optional, List
import uuid

from scheduler.env.persistence import load_json, save_json

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

CLASSIFY_CONTACT_SYSTEM_PROMPT = """\
You are a contact-profile classifier for a scheduling assistant.

Given a person's name and a free-text description (from the user), infer the
most appropriate structured profile.

Return ONLY a JSON object with these keys:
  "relationship": a short label (e.g. "Boss", "Friend", "Colleague", "Client",
                   "Recruiter", "Doctor", "Family", "Vendor", etc.)
  "tone":         communication tone to use (e.g. "Formal", "Casual",
                   "Professional", "Friendly", "Urgent")
  "constraints":  a one-sentence summary of any scheduling constraints mentioned
                   or reasonably inferred (e.g. "Prefers mornings.",
                   "Only available weekdays.", "Flexible.").
                   If none are apparent, return "No specific constraints noted."
"""


@dataclass
class Contact:
    id: str
    name: str
    relationship: str   # e.g., "Boss", "Friend", "Recruiter"
    tone: str           # e.g., "Formal", "Casual", "Urgent"
    constraints: str    # Natural language constraints
    email: Optional[str] = None  # Used for meeting invites and email notifications
    history_summary: str = ""  # Summarized history for quick context
    learned_preferences: List[str] = field(default_factory=list)
    memory_stream: List[dict] = field(default_factory=list)  # Full history: [{ts, type, content}]

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "relationship": self.relationship,
            "tone": self.tone,
            "constraints": self.constraints,
            "email": self.email,
            "history_summary": self.history_summary,
            "learned_preferences": self.learned_preferences,
            "memory_stream": self.memory_stream,
        }

    @classmethod
    def from_dict(cls, d: dict):
        return cls(
            id=d["id"],
            name=d["name"],
            relationship=d["relationship"],
            tone=d["tone"],
            constraints=d["constraints"],
            email=d.get("email"),
            history_summary=d.get("history_summary", ""),
            learned_preferences=d.get("learned_preferences", []),
            memory_stream=d.get("memory_stream", [])
        )

    def add_memory(self, content: str, context_type: str = "interaction"):
        """Add a timestamped memory item."""
        from datetime import datetime
        entry = {
            "timestamp": datetime.now().isoformat(),
            "type": context_type, # e.g., 'fact', 'interaction', 'preference'
            "content": content
        }
        self.memory_stream.append(entry)


class ContactStore:
    """In-memory store for contacts."""

    def __init__(self, on_save: Optional[Callable[[], None]] = None):
        self._contacts: List[Contact] = []
        self._on_save = on_save
        self._load()
        
        # Pre-seed if empty (include placeholder emails for meeting-invite flow)
        if not self._contacts:
            self.add_contact("Alice", "Boss", "Formal", "Strict scheduling. Prefers mornings.", email="alice@example.com")
            self.add_contact("Bob", "Friend", "Casual", "Flexible. Loves lunch meetings.", email="bob@example.com")
            self.add_contact("Dad", "Family", "Casual", "Prefers weekends or evenings. Very flexible.", email="dad@example.com")
            self.add_contact("Sarah", "Colleague", "Professional", "Works 9-5 weekdays. Prefers video calls.", email="sarah@example.com")

    def _load(self):
        data = load_json("contacts.json", default=[])
        self._contacts = [Contact.from_dict(c) for c in data]

    def _save(self):
        save_json("contacts.json", [c.to_dict() for c in self._contacts])
        if self._on_save:
            self._on_save()

    def add_contact(
        self,
        name: str,
        relationship: str,
        tone: str,
        constraints: str,
        email: Optional[str] = None,
    ) -> Contact:
        # Check for existing contact with same name (deduplication)
        existing = self.get_contact_by_name(name)
        if existing:
            existing.relationship = relationship
            existing.tone = tone
            existing.constraints = constraints
            if email is not None:
                existing.email = email
            self._save()
            return existing

        c = Contact(
            id=str(uuid.uuid4()),
            name=name,
            relationship=relationship,
            tone=tone,
            constraints=constraints,
            email=email,
        )
        self._contacts.append(c)
        self._save()
        return c

    def add_contact_from_description(self, name: str, description: str) -> Contact:
        """Infer relationship / tone / constraints from a free-text description.

        Falls back to sensible defaults if the LLM is unavailable.
        """
        try:
            profile = self._classify_llm(name, description)
        except Exception:
            logger.debug("LLM contact classification unavailable, using defaults", exc_info=True)
            profile = {
                "relationship": "Contact",
                "tone": "Professional",
                "constraints": description or "No specific constraints noted.",
            }

        return self.add_contact(
            name=name,
            relationship=profile.get("relationship", "Contact"),
            tone=profile.get("tone", "Professional"),
            constraints=profile.get("constraints", "No specific constraints noted."),
        )

    @staticmethod
    def _classify_llm(name: str, description: str) -> dict:
        from scheduler.llm import llm_json

        user_prompt = f"Name: {name}\nDescription: {description}"
        return llm_json(CLASSIFY_CONTACT_SYSTEM_PROMPT, user_prompt)

    def get_contact_by_name(self, name: str) -> Optional[Contact]:
        for c in self._contacts:
            if c.name.lower() == name.lower():
                return c
        return None

    def list_contacts(self) -> List[Contact]:
        return self._contacts
