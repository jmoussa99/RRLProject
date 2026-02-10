"""
User preferences and blackout periods (simulated).
"""
from dataclasses import dataclass, field
from datetime import date, time
from typing import Optional


@dataclass
class Blackout:
    start_date: date
    end_date: date
    reason: str = ""
    hard: bool = True  # True = cannot schedule; False = prefer to avoid

    def contains(self, d: date) -> bool:
        return self.start_date <= d <= self.end_date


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

    def add_blackout(self, start_date: date, end_date: date, reason: str = "", hard: bool = True) -> None:
        self.blackouts.append(Blackout(start_date=start_date, end_date=end_date, reason=reason, hard=hard))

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
            "blackouts": [
                {"start": str(b.start_date), "end": str(b.end_date), "reason": b.reason, "hard": b.hard}
                for b in self.blackouts
            ],
        }
