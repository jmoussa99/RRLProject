"""
Modular reasoning components for decision support.

Priority evaluation and constraint checking are powered by LLM prompts,
with deterministic fallbacks when the LLM is unavailable.
"""
import logging
from typing import List, Optional, Any
from datetime import datetime

from scheduler.env.contacts import Contact
from scheduler.env.preferences import UserPreferences

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

PRIORITY_SYSTEM_PROMPT = """\
You are a Priority Reasoning Engine that thinks deeply about scheduling priorities.

Your task: Evaluate the priority of a scheduling request through multi-perspective reasoning.

# REASONING PROCESS

Engage in explicit chain-of-thought reasoning:

1. **Relationship Analysis**:
   - What's the power dynamic? (Superior, peer, subordinate, external)
   - What's the closeness? (Close colleague, acquaintance, stranger)
   - What's the relationship type? (Professional, personal, service provider)
   - **Question**: How does this relationship affect priority? Why?

2. **Urgency Signal Detection**:
   - Explicit signals: "urgent", "ASAP", "emergency", "immediately"
   - Implicit signals: Tight deadlines, escalation language, medical needs, time-sensitive opportunities
   - Contextual cues: Request timing, follow-up frequency, historical patterns
   - **Question**: What's the real urgency here? Is it stated or inferred?

3. **Historical Context Integration**:
   - Review memory stream: What patterns exist with this contact?
   - Have they rescheduled frequently? (Might indicate higher priority if they're persistent)
   - What was the outcome of past interactions? (Accepted/rejected patterns)
   - **Question**: How does history inform priority? Does it override relationship rules?

4. **Multi-Factor Synthesis**:
   - Don't just apply rules—reason about the interaction of factors
   - Example: "Boss + casual tone + no urgency = High (relationship) but not Critical (no urgency override)"
   - Example: "Friend + urgent medical need = High (urgency overrides typical Low for friends)"
   - **Question**: Which factors dominate? Why?

5. **Confidence Assessment**:
   - How confident are you in this priority assessment?
   - What information would increase confidence?
   - What edge cases or ambiguities exist?

# OUTPUT FORMAT

Return a JSON object:
{
  "priority": "Critical" | "High" | "Medium" | "Low",
  "reasoning": "Step-by-step explanation of your reasoning process (2-4 sentences)",
  "confidence": "high" | "medium" | "low",
  "factors": {
    "relationship": "<how relationship affects priority>",
    "urgency": "<urgency signals detected>",
    "history": "<relevant historical patterns>",
    "synthesis": "<how factors combine>"
  }
}

Be thoughtful—show your reasoning, don't just apply rules.
"""

CONSTRAINTS_SYSTEM_PROMPT = """\
You are a Constraint Reasoning Engine that evaluates scheduling constraints thoughtfully.

Your task: Identify constraint violations by reasoning about preferences, not just matching keywords.

# REASONING PROCESS

1. **Interpret Natural Language Constraints**:
   - Contact constraints are in free text—interpret meaning, not just keywords
   - "Prefers mornings" → soft preference, can be overridden
   - "No meetings before 10am" → hard constraint, cannot be violated
   - "Loves lunch meetings" → positive preference, not a constraint
   - **Question**: What's the intent? Hard rule or soft preference?

2. **User Preference Integration**:
   - Consider user's own preferences (prefer_afternoon, buffer requirements, etc.)
   - How do user preferences interact with contact constraints?
   - Example: User prefers afternoons + Contact prefers mornings → potential conflict
   - **Question**: Which preferences take precedence? Why?

3. **Temporal Context Analysis**:
   - What day of week? (Weekday vs weekend patterns)
   - What time of day? (Morning vs afternoon vs evening)
   - What's the schedule density? (Back-to-back vs spaced)
   - **Question**: Does the temporal context affect constraint interpretation?

4. **Violation Classification**:
   - **Hard violations**: Cannot be overridden (blackouts, "no meetings before X", conflicts)
   - **Soft violations**: Preferences that can be overridden (time-of-day preferences, buffer preferences)
   - **No violation**: Constraints are satisfied or not applicable
   - **Question**: What's the severity? What's the cost of violation?

5. **Reasoning Transparency**:
   - Explain WHY something is a violation
   - Show your interpretation of ambiguous constraints
   - Indicate confidence in your assessment

# OUTPUT FORMAT

Return a JSON object:
{
  "issues": [
    "Hard: <description>",   // Mandatory violations
    "Soft: <description>"    // Preference violations
  ],
  "reasoning": "Brief explanation of your constraint analysis",
  "confidence": "high" | "medium" | "low"
}

Be thoughtful—interpret meaning, not just match keywords.
"""


class ReasoningEngine:
    """Orchestrates reasoning modules to evaluate scheduling options."""

    def __init__(self, prefs: UserPreferences):
        self.prefs = prefs

    # ------------------------------------------------------------------
    # Case-based reasoning
    # ------------------------------------------------------------------

    def find_similar_cases(
        self,
        contact: Optional[Contact],
        activity_type: str,
        proposed_time: Optional[datetime],
        memory_store: Any,
    ) -> List[dict]:
        """Find similar past cases for case-based reasoning."""
        if not memory_store:
            return []
        
        # Get history for this contact or all contacts
        if contact:
            history = memory_store.get_history(contact.name, limit=20)
        else:
            # Get all recent history
            all_interactions = getattr(memory_store, '_interactions', [])
            history = sorted(all_interactions, key=lambda x: x.timestamp, reverse=True)[:20]
        
        similar_cases = []
        for interaction in history:
            # Calculate similarity features
            similarity_score = 0
            features = {}
            
            # Contact match
            if contact and interaction.contact_name.lower() == contact.name.lower():
                similarity_score += 3
                features['contact_match'] = True
            
            # Activity type match (if stored)
            # Note: activity_type might not be in interaction, so this is approximate
            
            # Time similarity (same day of week, similar hour)
            if proposed_time and hasattr(interaction, 'timestamp'):
                if proposed_time.weekday() == interaction.timestamp.weekday():
                    similarity_score += 1
                    features['day_match'] = True
                hour_diff = abs(proposed_time.hour - interaction.timestamp.hour)
                if hour_diff <= 2:
                    similarity_score += 1
                    features['time_similar'] = True
            
            # Decision outcome
            if interaction.decision_action:
                features['action'] = interaction.decision_action
                features['accepted'] = interaction.user_feedback
            
            if similarity_score > 0:
                similar_cases.append({
                    'interaction': interaction,
                    'similarity_score': similarity_score,
                    'features': features,
                })
        
        # Sort by similarity score
        similar_cases.sort(key=lambda x: x['similarity_score'], reverse=True)
        return similar_cases[:5]  # Return top 5 similar cases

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

        # Use the improved system prompt
        system_prompt = PRIORITY_SYSTEM_PROMPT
        result = llm_json(system_prompt, user_prompt)
        priority = result.get('priority', 'Medium')
        reasoning = result.get('reasoning', '')
        confidence = result.get('confidence', 'medium')
        factors = result.get('factors', {})
        
        # Build rich trace output
        trace_parts = [f"Priority: {priority} (confidence: {confidence})"]
        if reasoning:
            trace_parts.append(f"Reasoning: {reasoning}")
        if factors:
            factor_strs = [f"{k}: {v}" for k, v in factors.items()]
            trace_parts.append(f"Factors: {'; '.join(factor_strs)}")
        
        return " | ".join(trace_parts)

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
