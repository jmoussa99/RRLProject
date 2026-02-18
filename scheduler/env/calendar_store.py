"""
Simulated calendar: in-memory appointments for testing.
No real Google/Microsoft API; all state is process-local.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional
import uuid
import json

from scheduler.env.persistence import load_json, save_json


@dataclass
class Appointment:
    id: str
    title: str
    start: datetime
    end: datetime
    location: Optional[str] = None
    activity_type: str = "meeting"  # work_meeting | social | medical | ...
    priority: str = "normal"       # low | normal | high
    participants: list[str] = field(default_factory=list)
    status: str = "confirmed"      # tentative | confirmed | cancelled
    source_request_id: Optional[str] = None

    def to_short_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "location": self.location,
            "type": self.activity_type,
            "priority": self.priority,
            "status": self.status,
        }
    
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "location": self.location,
            "activity_type": self.activity_type,
            "priority": self.priority,
            "participants": self.participants,
            "status": self.status,
            "source_request_id": self.source_request_id,
        }

    @classmethod
    def from_dict(cls, d: dict):
        return cls(
            id=d["id"],
            title=d["title"],
            start=datetime.fromisoformat(d["start"]),
            end=datetime.fromisoformat(d["end"]),
            location=d.get("location"),
            activity_type=d.get("activity_type", "meeting"),
            priority=d.get("priority", "normal"),
            participants=d.get("participants", []),
            status=d.get("status", "tentative"),
            source_request_id=d.get("source_request_id"),
        )


class CalendarStore:
    """In-memory calendar. Supports add, list, conflict check."""

    def __init__(self, on_save: Optional[Callable[[], None]] = None) -> None:
        self._appointments: list[Appointment] = []
        self._on_save = on_save
        self._load()

    def _load(self):
        data = load_json("calendar.json", default=[])
        self._appointments = [Appointment.from_dict(a) for a in data]

    def _save(self):
        save_json("calendar.json", [a.to_dict() for a in self._appointments])
        if self._on_save:
            self._on_save()

    def add(
        self,
        title: str,
        start: datetime,
        end: datetime,
        location: Optional[str] = None,
        activity_type: str = "meeting",
        priority: str = "normal",
        participants: Optional[list[str]] = None,
        status: str = "tentative",
        source_request_id: Optional[str] = None,
    ) -> Appointment:
        appt = Appointment(
            id=str(uuid.uuid4()),
            title=title,
            start=start,
            end=end,
            location=location,
            activity_type=activity_type,
            priority=priority,
            participants=participants or [],
            status=status,
            source_request_id=source_request_id,
        )
        self._appointments.append(appt)
        self._save()
        return appt

    def get(self, appt_id: str) -> Optional[Appointment]:
        for a in self._appointments:
            if a.id == appt_id:
                return a
        return None

    def list_between(
        self,
        start: datetime,
        end: datetime,
        include_cancelled: bool = False,
    ) -> list[Appointment]:
        out = []
        for a in self._appointments:
            if not include_cancelled and a.status == "cancelled":
                continue
            # overlap: a.start < end and a.end > start
            if a.start < end and a.end > start:
                out.append(a)
        return sorted(out, key=lambda x: x.start)

    def list_all(self, include_cancelled: bool = False) -> list[Appointment]:
        if include_cancelled:
            return sorted(self._appointments, key=lambda x: x.start)
        return sorted([a for a in self._appointments if a.status != "cancelled"], key=lambda x: x.start)

    def confirm(self, appt_id: str) -> bool:
        a = self.get(appt_id)
        if not a:
            return False
        a.status = "confirmed"
        self._save()
        return True

    def cancel(self, appt_id: str) -> bool:
        a = self.get(appt_id)
        if not a:
            return False
        a.status = "cancelled"
        self._save()
        return True

    def update(
        self,
        appt_id: str,
        title: Optional[str] = None,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        location: Optional[str] = None,
        description: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[Appointment]:
        a = self.get(appt_id)
        if not a:
            return None
        
        if title:
            a.title = title
        if start:
            a.start = start
        if end:
            a.end = end
        if location:
            a.location = location
        # Appointment dataclass assumes activity_type/priority/etc, skipping description if not in model
        # But user asked for location updates specifically.
        if status:
            a.status = status
        
        self._save()
        return a

    def overlaps(self, start: datetime, end: datetime, exclude_id: Optional[str] = None) -> list[Appointment]:
        return [
            a for a in self.list_between(start, end)
            if a.status != "cancelled" and (exclude_id is None or a.id != exclude_id)
        ]
