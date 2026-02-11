"""
Contact profiles and relationship management.

Supports LLM-powered inference of relationship, tone, and constraints
from a free-text description when adding a new contact.
"""
import logging
from dataclasses import dataclass
from typing import Optional, List
import uuid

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
    history_summary: str = ""  # Summarized history for quick context

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "relationship": self.relationship,
            "tone": self.tone,
            "constraints": self.constraints,
            "history_summary": self.history_summary,
        }


class ContactStore:
    """In-memory store for contacts."""

    def __init__(self):
        self._contacts: List[Contact] = []
        # Pre-seed with some examples for the walkthrough
        self.add_contact("Alice", "Boss", "Formal", "Strict scheduling. Prefers mornings.")
        self.add_contact("Bob", "Friend", "Casual", "Flexible. Loves lunch meetings.")

    def add_contact(
        self,
        name: str,
        relationship: str,
        tone: str,
        constraints: str,
    ) -> Contact:
        c = Contact(
            id=str(uuid.uuid4()),
            name=name,
            relationship=relationship,
            tone=tone,
            constraints=constraints,
        )
        self._contacts.append(c)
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
