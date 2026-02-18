"""
Knowledge graph layer over calendar, contacts, preferences, and routines.
Syncs instance data from stores into an RDFLib graph; supports SPARQL SELECT.
Ontology (schema) is loaded once; instance data is rebuilt when dirty.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, XSD

logger = logging.getLogger(__name__)

SCHED = Namespace("http://example.org/scheduling#")
# Instance namespaces (same URI base, path-style for instances)
def _appt_uri(appt_id: str) -> URIRef:
    return URIRef(f"http://example.org/scheduling/appt/{appt_id}")


def _contact_uri(contact_id: str) -> URIRef:
    return URIRef(f"http://example.org/scheduling/contact/{contact_id}")


def _blackout_uri(index: int) -> URIRef:
    return URIRef(f"http://example.org/scheduling/blackout/{index}")


def _user_uri() -> URIRef:
    return URIRef("http://example.org/scheduling/user")


def _routine_uri(routine_id: str) -> URIRef:
    return URIRef(f"http://example.org/scheduling/routine/{routine_id}")


# Map activity_type string to ontology class URI
_ACTIVITY_TYPE_MAP = {
    "meeting": SCHED.Meeting,
    "work_meeting": SCHED.WorkMeeting,
    "social": SCHED.Social,
    "medical": SCHED.Medical,
    "routine": SCHED.Routine,
    "other": SCHED.Other,
}

# Map priority string to ontology class URI
_PRIORITY_MAP = {
    "critical": SCHED.Critical,
    "high": SCHED.High,
    "medium": SCHED.Medium,
    "low": SCHED.Low,
    "normal": SCHED.Medium,
}

# Map relationship string to ontology class URI (capitalize for Boss, Friend, etc.)
_RELATIONSHIP_MAP = {
    "boss": SCHED.Boss,
    "colleague": SCHED.Colleague,
    "client": SCHED.Client,
    "recruiter": SCHED.Recruiter,
    "friend": SCHED.Friend,
    "family": SCHED.Family,
    "doctor": SCHED.Doctor,
    "vendor": SCHED.Vendor,
}


class SchedulingKG:
    """RDF graph over scheduling stores. Rebuilds instance data when dirty."""

    def __init__(
        self,
        calendar: Any,
        prefs: Any,
        contacts: Any,
        routines: Any,
        ontology_path: Optional[Path] = None,
    ):
        self.g = Graph()
        self._calendar = calendar
        self._prefs = prefs
        self._contacts = contacts
        self._routines = routines
        self._dirty = True
        self._instance_subjects: set[URIRef] = set()

        if ontology_path is None:
            ontology_path = Path(__file__).parent / "ontology.ttl"
        self.g.parse(str(ontology_path), format="turtle")

    def _clear_instances(self) -> None:
        for s in self._instance_subjects:
            self.g.remove((s, None, None))
        self._instance_subjects.clear()

    def _ensure_fresh(self) -> None:
        if self._dirty:
            self._clear_instances()
            self._sync_appointments()
            self._sync_contacts()
            self._sync_preferences()
            self._sync_blackouts()
            self._sync_routines()
            self._dirty = False

    def mark_dirty(self) -> None:
        self._dirty = True

    def _sync_appointments(self) -> None:
        for a in self._calendar.list_all(include_cancelled=True):
            subj = _appt_uri(a.id)
            self._instance_subjects.add(subj)
            self.g.add((subj, RDF.type, SCHED.Appointment))
            self.g.add((subj, SCHED.hasTitle, Literal(a.title, datatype=XSD.string)))
            self.g.add((subj, SCHED.hasStart, Literal(a.start.isoformat(), datatype=XSD.dateTime)))
            self.g.add((subj, SCHED.hasEnd, Literal(a.end.isoformat(), datatype=XSD.dateTime)))
            if a.location:
                self.g.add((subj, SCHED.hasLocation, Literal(a.location, datatype=XSD.string)))
            act_type = _ACTIVITY_TYPE_MAP.get(
                (a.activity_type or "meeting").lower().replace(" ", "_"), SCHED.Meeting
            )
            self.g.add((subj, SCHED.hasActivityType, act_type))
            prio = _PRIORITY_MAP.get((a.priority or "normal").lower(), SCHED.Medium)
            self.g.add((subj, SCHED.hasPriority, prio))
            self.g.add((subj, SCHED.hasStatus, Literal(a.status or "tentative", datatype=XSD.string)))
            for p in a.participants or []:
                contact = self._contacts.get_contact_by_name(p) if hasattr(self._contacts, "get_contact_by_name") else None
                if contact:
                    self.g.add((subj, SCHED.hasParticipant, _contact_uri(contact.id)))
                else:
                    # Participant not in contact store: still add a placeholder by name (no Contact node)
                    pass

    def _sync_contacts(self) -> None:
        for c in self._contacts.list_contacts():
            subj = _contact_uri(c.id)
            self._instance_subjects.add(subj)
            self.g.add((subj, RDF.type, SCHED.Contact))
            self.g.add((subj, SCHED.hasName, Literal(c.name, datatype=XSD.string)))
            rel = _RELATIONSHIP_MAP.get(c.relationship.lower().replace(" ", "_"), SCHED.Professional)
            self.g.add((subj, SCHED.hasRelationship, rel))
            self.g.add((subj, SCHED.hasTone, Literal(c.tone or "", datatype=XSD.string)))
            self.g.add((subj, SCHED.hasConstraintText, Literal(c.constraints or "", datatype=XSD.string)))

    def _sync_preferences(self) -> None:
        p = self._prefs
        subj = _user_uri()
        self._instance_subjects.add(subj)
        self.g.add((subj, RDF.type, SCHED.UserPreference))
        self.g.add((subj, SCHED.prefersAfternoon, Literal(p.prefer_afternoon, datatype=XSD.boolean)))
        self.g.add((subj, SCHED.bufferMinutes, Literal(p.default_buffer_minutes, datatype=XSD.integer)))
        self.g.add((subj, SCHED.mainLocation, Literal(p.main_location or "", datatype=XSD.string)))
        if p.max_meetings_per_day is not None:
            self.g.add((subj, SCHED.maxMeetingsPerDay, Literal(p.max_meetings_per_day, datatype=XSD.integer)))
        self.g.add((subj, SCHED.defaultDurationMinutes, Literal(p.default_duration_minutes, datatype=XSD.integer)))
        if p.work_hours_start:
            self.g.add((subj, SCHED.workHoursStart, Literal(p.work_hours_start.isoformat(), datatype=XSD.string)))
        if p.work_hours_end:
            self.g.add((subj, SCHED.workHoursEnd, Literal(p.work_hours_end.isoformat(), datatype=XSD.string)))
        self.g.add((subj, SCHED.meetingMode, Literal(p.meeting_mode or "any", datatype=XSD.string)))

    def _sync_blackouts(self) -> None:
        for i, b in enumerate(self._prefs.blackouts):
            subj = _blackout_uri(i)
            self._instance_subjects.add(subj)
            self.g.add((subj, RDF.type, SCHED.Blackout))
            self.g.add((subj, SCHED.coversStart, Literal(b.start_date.isoformat(), datatype=XSD.date)))
            self.g.add((subj, SCHED.coversEnd, Literal(b.end_date.isoformat(), datatype=XSD.date)))
            self.g.add((subj, SCHED.hasBlackoutReason, Literal(b.reason or "", datatype=XSD.string)))
            self.g.add((subj, SCHED.isHardBlackout, Literal(b.hard, datatype=XSD.boolean)))
            self.g.add((_user_uri(), SCHED.hasBlackout, subj))

    def _sync_routines(self) -> None:
        for r in self._routines.list_routines():
            subj = _routine_uri(r.id)
            self._instance_subjects.add(subj)
            self.g.add((subj, RDF.type, SCHED.RoutineSpec))
            self.g.add((subj, SCHED.routineName, Literal(r.name, datatype=XSD.string)))
            self.g.add((subj, SCHED.frequencyPerWeek, Literal(r.frequency_per_week, datatype=XSD.integer)))
            self.g.add((subj, SCHED.durationMinutes, Literal(r.duration_minutes, datatype=XSD.integer)))
            for d in r.preferred_days or []:
                self.g.add((subj, SCHED.preferredDay, Literal(d, datatype=XSD.string)))
            if r.preferred_time_range:
                self.g.add((subj, SCHED.preferredTimeRange, Literal(r.preferred_time_range, datatype=XSD.string)))

    def query(self, sparql: str) -> list[dict[str, Any]]:
        """Execute SPARQL SELECT and return bindings as list of dicts (JSON-serializable)."""
        self._ensure_fresh()
        try:
            results = self.g.query(sparql)
        except Exception as e:
            logger.debug("SPARQL query failed: %s", e)
            raise
        out = []
        for row in results:
            row_dict = {}
            for v in results.vars:
                val = row.get(v)
                if val is None:
                    row_dict[str(v)] = None
                elif isinstance(val, Literal):
                    row_dict[str(v)] = val.value
                elif isinstance(val, URIRef):
                    row_dict[str(v)] = str(val)
                else:
                    row_dict[str(v)] = str(val)
            out.append(row_dict)
        return out

    def describe(self, uri: str) -> dict[str, list[dict[str, str]]]:
        """Return all triples about a subject (CBD-style). Result: { 'subject': uri, 'predicates': [ {p, o} ] }."""
        self._ensure_fresh()
        subj = URIRef(uri)
        preds = []
        for (_, p, o) in self.g.triples((subj, None, None)):
            preds.append({"p": str(p), "o": str(o) if not isinstance(o, Literal) else str(o.value)})
        return {"subject": uri, "predicates": preds}
