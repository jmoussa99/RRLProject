"""
Incoming scheduling requests and pending decisions (simulated).
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
import uuid


@dataclass
class IncomingRequest:
    """A raw or parsed scheduling request."""
    id: str
    raw_text: str
    requester: str = ""
    proposed_start: Optional[datetime] = None
    proposed_end: Optional[datetime] = None
    duration_minutes: Optional[int] = None
    activity_type: str = "meeting"
    location: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "raw_text": self.raw_text,
            "requester": self.requester,
            "proposed_start": self.proposed_start.isoformat() if self.proposed_start else None,
            "proposed_end": self.proposed_end.isoformat() if self.proposed_end else None,
            "duration_minutes": self.duration_minutes,
            "activity_type": self.activity_type,
            "location": self.location,
        }


@dataclass
class PendingDecision:
    """A tentative scheduling decision awaiting user approval (grace period)."""
    id: str
    request_id: str
    action: str  # "schedule" | "reject" | "suggest_alternative"
    proposed_start: Optional[datetime] = None
    proposed_end: Optional[datetime] = None
    appointment_id: Optional[str] = None  # if schedule, link to CalendarStore
    explanation: str = ""
    draft_message_to_requester: str = ""
    created_at: datetime = field(default_factory=datetime.now)
    approved: Optional[bool] = None  # None = pending, True/False = user decided

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "request_id": self.request_id,
            "action": self.action,
            "proposed_start": self.proposed_start.isoformat() if self.proposed_start else None,
            "proposed_end": self.proposed_end.isoformat() if self.proposed_end else None,
            "appointment_id": self.appointment_id,
            "explanation": self.explanation,
            "draft_message_to_requester": self.draft_message_to_requester,
            "approved": self.approved,
        }





@dataclass
class Notification:
    """Outbound notification (e.g. reschedule notice)."""
    id: str
    recipient: str
    message: str
    created_at: datetime = field(default_factory=datetime.now)
    sent: bool = False

    def to_dict(self):
        return {
            "id": self.id,
            "recipient": self.recipient,
            "message": self.message,
            "created_at": self.created_at.isoformat(),
            "sent": self.sent
        }


class RequestStore:
    """In-memory store for incoming requests, pending decisions, and outbound notifications."""

    def __init__(self) -> None:
        self._requests: list[IncomingRequest] = []
        self._decisions: list[PendingDecision] = []
        self._notifications: list[Notification] = []

    def add_request(
        self,
        raw_text: str,
        requester: str = "",
        proposed_start: Optional[datetime] = None,
        proposed_end: Optional[datetime] = None,
        duration_minutes: Optional[int] = None,
        activity_type: str = "meeting",
        location: Optional[str] = None,
    ) -> IncomingRequest:
        r = IncomingRequest(
            id=str(uuid.uuid4()),
            raw_text=raw_text,
            requester=requester,
            proposed_start=proposed_start,
            proposed_end=proposed_end,
            duration_minutes=duration_minutes,
            activity_type=activity_type,
            location=location,
        )
        self._requests.append(r)
        return r

    def get_request(self, request_id: str) -> Optional[IncomingRequest]:
        for r in self._requests:
            if r.id == request_id:
                return r
        return None

    def add_pending_decision(
        self,
        request_id: str,
        action: str,
        proposed_start: Optional[datetime] = None,
        proposed_end: Optional[datetime] = None,
        appointment_id: Optional[str] = None,
        explanation: str = "",
        draft_message_to_requester: str = "",
    ) -> PendingDecision:
        d = PendingDecision(
            id=str(uuid.uuid4()),
            request_id=request_id,
            action=action,
            proposed_start=proposed_start,
            proposed_end=proposed_end,
            appointment_id=appointment_id,
            explanation=explanation,
            draft_message_to_requester=draft_message_to_requester,
        )
        self._decisions.append(d)
        return d

    def list_pending_decisions(self) -> list[PendingDecision]:
        return [d for d in self._decisions if d.approved is None]

    def get_decision(self, decision_id: str) -> Optional[PendingDecision]:
        for d in self._decisions:
            if d.id == decision_id:
                return d
        return None

    def approve_decision(self, decision_id: str) -> bool:
        d = self.get_decision(decision_id)
        if not d:
            return False
        d.approved = True
        return True

    def reject_decision(self, decision_id: str) -> bool:
        d = self.get_decision(decision_id)
        if not d:
            return False
        d.approved = False
        return True

    def update_decision_draft(self, decision_id: str, draft_message_to_requester: str) -> bool:
        """Update the draft message on a pending decision (e.g. after Communicator agent)."""
        d = self.get_decision(decision_id)
        if not d:
            return False
        d.draft_message_to_requester = draft_message_to_requester
        return True

    def update_decision_explanation(self, decision_id: str, explanation: str) -> bool:
        """Update the explanation on a pending decision (e.g. appending reasoning trace)."""
        d = self.get_decision(decision_id)
        if not d:
            return False
        d.explanation = explanation
        return True

    def get_latest_decision_for_request(self, request_id: str) -> Optional[PendingDecision]:
        """Return the most recently added pending decision for this request_id."""
        candidates = [d for d in self._decisions if d.request_id == request_id and d.approved is None]
        if not candidates:
            return None
        return max(candidates, key=lambda d: d.created_at)

    def add_notification(self, recipient: str, message: str) -> Notification:
        n = Notification(
            id=str(uuid.uuid4()),
            recipient=recipient,
            message=message
        )
        self._notifications.append(n)
        return n

    def list_notifications(self) -> list[Notification]:
        return self._notifications

    def list_notifications_for_contact(self, contact_name: str) -> list[Notification]:
        """Notifications sent to this contact (for showing in their chat thread as messages from the calendar owner)."""
        return [n for n in self._notifications if (n.recipient or "").strip().lower() == (contact_name or "").strip().lower()]

    def find_rejected_requests_for_slot(
        self,
        slot_start: datetime,
        slot_end: datetime,
    ) -> list[tuple[IncomingRequest, PendingDecision]]:
        """Find requests that were rejected and whose proposed time overlaps [slot_start, slot_end].

        Used for proactive rescheduling: when a slot frees up, previously
        rejected requests targeting that window can be automatically scheduled.
        """
        results = []
        for d in self._decisions:
            if d.approved is not False:
                continue
            if d.action not in ("reject", "suggest_alternative"):
                continue
            req = self.get_request(d.request_id)
            if not req or not req.proposed_start or not req.proposed_end:
                continue
            if req.proposed_start < slot_end and req.proposed_end > slot_start:
                results.append((req, d))
        return results
