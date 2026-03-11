"""
User preferences and blackout periods (simulated).
"""
from dataclasses import dataclass, field, asdict
from datetime import date, time
from typing import Optional
from scheduler.env.persistence import load_json, save_json

@dataclass
class Blackout:
    start_date: date
    end_date: date
    reason: str = ""
    hard: bool = True  # True = cannot schedule; False = prefer to avoid

    def contains(self, d: date) -> bool:
        return self.start_date <= d <= self.end_date

    def to_dict(self):
        return {
            "start": str(self.start_date),
            "end": str(self.end_date),
            "reason": self.reason,
            "hard": self.hard
        }
    
    @classmethod
    def from_dict(cls, d: dict):
        return cls(
            start_date=date.fromisoformat(d["start"]),
            end_date=date.fromisoformat(d["end"]),
            reason=d["reason"],
            hard=d["hard"]
        )


@dataclass
class UserPreferences:
    """User preferences for scheduling (simulated)."""

    # Time-of-day preferences by activity type
    prefer_afternoon: bool = True
    avoid_morning_before: Optional[time] = None  # e.g. 10:00
    default_buffer_minutes: int = 15
    max_meetings_per_day: Optional[int] = None  # None = no limit

    # Activity-type defaults
    default_duration_minutes: int = 60
    preferred_activity_types: list[str] = field(default_factory=lambda: ["work_meeting", "social"])

    # Blackouts
    blackouts: list[Blackout] = field(default_factory=list)
    
    # NEW: Context & Autonomy
    autonomous_scheduling: bool = False # If True, agent confirms high-confidence slots automatically
    main_location: str = "Home"         # Default location for "Travel" calc

    # Detailed Preferences
    work_hours_start: Optional[time] = None   # e.g., 09:00
    work_hours_end: Optional[time] = None     # e.g., 17:00
    lunch_break_start: Optional[time] = None  # e.g., 13:00
    lunch_break_end: Optional[time] = None    # e.g., 14:00
    meeting_mode: str = "any"                 # in_person | online | any
    notes: str = ""                           # Sample 1st person preference text

    # Custom constraints (user-defined hard limits)
    min_meeting_start_time: Optional[time] = None  # e.g. 09:00 — no meetings before this
    max_meeting_end_time: Optional[time] = None    # e.g. 18:00 — no meetings ending after this

    def __post_init__(self):
        # Load if not populated via constructor logic in app.py (singleton pattern there)
        # But app.py instantiates this. We should probably add a load method or handled in app.py.
        # For simplicity, we'll adding save/load helper methods here.
        pass

    def add_blackout(self, start_date: date, end_date: date, reason: str = "", hard: bool = True) -> None:
        self.blackouts.append(Blackout(start_date=start_date, end_date=end_date, reason=reason, hard=hard))
        self.save()

    def is_blacked_out(self, d: date, hard_only: bool = False) -> tuple[bool, str]:
        """Returns (is_blacked_out, reason)."""
        for b in self.blackouts:
            if b.contains(d):
                if hard_only and not b.hard:
                    continue
                return True, b.reason or "blackout"
        return False, ""

    def to_dict(self) -> dict:
        return {
            "prefer_afternoon": self.prefer_afternoon,
            "avoid_morning_before": self.avoid_morning_before.isoformat() if self.avoid_morning_before else None,
            "default_buffer_minutes": self.default_buffer_minutes,
            "max_meetings_per_day": self.max_meetings_per_day,
            "default_duration_minutes": self.default_duration_minutes,
            "blackouts": [b.to_dict() for b in self.blackouts],
            "autonomous_scheduling": self.autonomous_scheduling,
            "main_location": self.main_location,
            "work_hours_start": self.work_hours_start.isoformat() if self.work_hours_start else None,
            "work_hours_end": self.work_hours_end.isoformat() if self.work_hours_end else None,
            "lunch_break_start": self.lunch_break_start.isoformat() if self.lunch_break_start else None,
            "lunch_break_end": self.lunch_break_end.isoformat() if self.lunch_break_end else None,
            "meeting_mode": self.meeting_mode,
            "notes": getattr(self, "notes", ""),
            "min_meeting_start_time": self.min_meeting_start_time.isoformat() if getattr(self, "min_meeting_start_time", None) else None,
            "max_meeting_end_time": self.max_meeting_end_time.isoformat() if getattr(self, "max_meeting_end_time", None) else None,
        }
    
    def save(self):
        save_json("preferences.json", self.to_dict())
        if getattr(self, "_on_save", None):
            self._on_save()

    @classmethod
    def load(cls) -> "UserPreferences":
        data = load_json("preferences.json")
        if not data:
             return cls()
        
        # reconstruct
        p = cls(
            prefer_afternoon=data.get("prefer_afternoon", True),
            default_buffer_minutes=data.get("default_buffer_minutes", 15),
            max_meetings_per_day=data.get("max_meetings_per_day"),
            default_duration_minutes=data.get("default_duration_minutes", 60),
            autonomous_scheduling=data.get("autonomous_scheduling", False),
            main_location=data.get("main_location", "Home"),
            meeting_mode=data.get("meeting_mode", "any"),
            notes=data.get("notes", ""),
        )
        if data.get("work_hours_start"):
            p.work_hours_start = time.fromisoformat(data["work_hours_start"])
        if data.get("work_hours_end"):
            p.work_hours_end = time.fromisoformat(data["work_hours_end"])
        if data.get("lunch_break_start"):
            p.lunch_break_start = time.fromisoformat(data["lunch_break_start"])
        if data.get("lunch_break_end"):
            p.lunch_break_end = time.fromisoformat(data["lunch_break_end"])
        if data.get("avoid_morning_before"):
            p.avoid_morning_before = time.fromisoformat(data["avoid_morning_before"])
        if data.get("min_meeting_start_time"):
            p.min_meeting_start_time = time.fromisoformat(data["min_meeting_start_time"])
        if data.get("max_meeting_end_time"):
            p.max_meeting_end_time = time.fromisoformat(data["max_meeting_end_time"])

        p.blackouts = [Blackout.from_dict(b) for b in data.get("blackouts", [])]
        return p
