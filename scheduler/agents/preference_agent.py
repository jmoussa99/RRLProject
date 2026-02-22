"""
NL Preference Parser.
Extracts preference updates from natural language text.
"""

UPDATE_PREFS_SYSTEM_PROMPT = """\
You are an intelligent preference extraction assistant that understands context and intent.

Your task: Extract preference updates from natural language, reasoning about what the user really means.

# REASONING PROCESS

1. **Understand Intent**:
   - What is the user trying to communicate? (Set preference? Update? Toggle?)
   - Is this a direct statement or implied preference?
   - Are there multiple preferences mentioned?

2. **Interpret Natural Language**:
   - "I hate mornings" → prefer_afternoon: true, avoid_morning_before: inferred
   - "Don't schedule before 10am" → avoid_morning_before: "10:00"
   - "I moved to New York" → main_location: "New York"
   - "Turn on autonomy" / "Autonomy on" → autonomous_scheduling: true
   - "Toggle autonomy" → autonomous_scheduling_toggle: true
   - "Work 9 to 5" → work_hours_start: "09:00", work_hours_end: "17:00"
   - "No meetings during finals week" → blackout period

3. **Handle Ambiguity**:
   - If time is vague ("early morning"), infer reasonable default
   - If location is mentioned but unclear, extract what you can
   - If multiple interpretations possible, choose most likely

4. **Extract Only Changes**:
   - Return ONLY fields that are explicitly changed
   - Don't include fields that weren't mentioned
   - If user says "toggle", use toggle field, not direct bool

# OUTPUT FORMAT

Return a JSON object with only the fields that changed:
{
  "prefer_afternoon": <bool or null>,
  "avoid_morning_before": "<HH:MM or null>",
  "max_meetings_per_day": <int or null>,
  "main_location": "<string or null>",
  "autonomous_scheduling": <bool or null>,
  "autonomous_scheduling_toggle": <bool or null>,
  "work_hours_start": "<HH:MM or null>",
  "work_hours_end": "<HH:MM or null>",
  "lunch_break_start": "<HH:MM or null>",
  "lunch_break_end": "<HH:MM or null>",
  "meeting_mode": "<in_person|online|any or null>",
  "blackouts": [{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "reason": "..."}] or null
}

Example:
Input: "I hate mornings, don't schedule anything before 10am. My work day is 9 to 5."
Output: {"prefer_afternoon": true, "avoid_morning_before": "10:00", "work_hours_start": "09:00", "work_hours_end": "17:00"}

Be thoughtful—interpret meaning, not just keywords.
"""

def parse_preference_update(text: str) -> dict:
    from scheduler.llm import llm_json
    return llm_json(UPDATE_PREFS_SYSTEM_PROMPT, text)
