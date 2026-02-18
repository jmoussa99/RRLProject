"""
Proactive recurring routines management.
"""
from dataclasses import dataclass, field
from typing import Callable, List, Optional
import uuid
import logging

from scheduler.env.persistence import load_json, save_json

logger = logging.getLogger(__name__)

@dataclass
class Routine:
    id: str
    name: str # e.g. "Gym", "Date Night"
    frequency_per_week: int # e.g. 3
    duration_minutes: int # e.g. 60
    preferred_days: List[str] = field(default_factory=list) # ["Monday", "Wednesday", "Friday"]
    preferred_time_range: Optional[str] = None # "Morning", "Evening", "Any"
    
    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "frequency": self.frequency_per_week,
            "duration": self.duration_minutes,
            "days": self.preferred_days,
            "time_range": self.preferred_time_range
        }
    
    @classmethod
    def from_dict(cls, d: dict):
        return cls(
            id=d["id"],
            name=d["name"],
            frequency_per_week=d["frequency"],
            duration_minutes=d["duration"],
            preferred_days=d.get("days", []),
            preferred_time_range=d.get("time_range")
        )

class RoutineStore:
    def __init__(self, on_save: Optional[Callable[[], None]] = None):
        self._routines: List[Routine] = []
        self._on_save = on_save
        self._load()
        
    def _load(self):
        data = load_json("routines.json", default=[])
        self._routines = [Routine.from_dict(r) for r in data]
        
    def _save(self):
        save_json("routines.json", [r.to_dict() for r in self._routines])
        if self._on_save:
            self._on_save()
        
    def add_routine(self, name: str, frequency: int, duration: int, days: List[str] = None, time_range: str = None) -> Routine:
        r = Routine(
            id=str(uuid.uuid4()),
            name=name,
            frequency_per_week=frequency,
            duration_minutes=duration,
            preferred_days=days or [],
            preferred_time_range=time_range
        )
        self._routines.append(r)
        self._save()
        return r

    def list_routines(self) -> List[Routine]:
        return self._routines

    def delete_routine(self, routine_id: str) -> bool:
        initial_len = len(self._routines)
        self._routines = [r for r in self._routines if r.id != routine_id]
        if len(self._routines) < initial_len:
            self._save()
            return True
        return False
