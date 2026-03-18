"""
Gradia UI for RRL-Scheduler: new request, calendar view, pending decisions (approve/reject), explanations.
Run from repo root: python -m RRLProject.scheduler.app
Or from RRLProject: python -m scheduler.app
"""
import re
import sys
from datetime import date, time
from pathlib import Path
import asyncio
import json
import threading

# Ensure RRLProject is on path (when run as python -m RRLProject.scheduler.app from repo root)
_app_dir = Path(__file__).resolve().parent
_rrlproject_root = _app_dir.parent
if _rrlproject_root.name == "RRLProject" and str(_rrlproject_root) not in sys.path:
    sys.path.insert(0, str(_rrlproject_root))

_repo_root = _rrlproject_root.parent
_env = _repo_root / ".env"
if _env.exists():
    from dotenv import load_dotenv
    load_dotenv(_env)

from scheduler.config import check_config
from scheduler.env.calendar_store import CalendarStore
from scheduler.env.preferences import UserPreferences
from scheduler.env.requests import RequestStore
from scheduler.env.contacts import ContactStore, Contact
from scheduler.env.memory import MemoryStore
from scheduler.env.routines import RoutineStore
from scheduler.reasoning.modules import ReasoningEngine
from scheduler.knowledge.graph import SchedulingKG
from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.agents.scheduler_agent import create_scheduler_agent


def _parse_time(s: str):
    """Parse time from '13:00', '1pm', '1:30 PM', '9am'. Returns time or None."""
    if not s or not str(s).strip():
        return None
    s = str(s).strip().lower()
    # Try ISO first (13:00, 13:00:00)
    try:
        return time.fromisoformat(s)
    except (ValueError, TypeError):
        pass
    # 12-hour: 1pm, 1:30pm, 12am, 12:00 pm
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        ampm = (m.group(3) or "").strip()
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        elif not ampm and hour <= 23:
            pass  # assume 24h
        elif not ampm and hour > 12:
            hour = hour % 12  # e.g. 13 -> 1pm
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour, minute)
    return None
from scheduler.orchestrator import run_pipeline
from scheduler.agents.preference_agent import parse_preference_update
from scheduler.proactive_scheduler import run_proactive_scheduling


_async_loop = asyncio.new_event_loop()
_async_thread = threading.Thread(target=_async_loop.run_forever, daemon=True)
_async_thread.start()


def _run_async(coro):
    """Submit a coroutine to the persistent event loop and block for the result."""
    future = asyncio.run_coroutine_threadsafe(coro, _async_loop)
    return future.result()


_scheduler_state: SchedulerState | None = None


def _state() -> SchedulerState:
    """Singleton state for the app (calendar, prefs, request_store, contacts, memory)."""
    global _scheduler_state
    if _scheduler_state is None:
        # Clear database files on startup for fresh run
        from scheduler.env.persistence import DATA_DIR
        import os
        for filename in ["calendar.json", "memory.json", "contacts.json", "preferences.json", "routines.json"]:
            filepath = DATA_DIR / filename
            if filepath.exists():
                try:
                    os.remove(filepath)
                except Exception:
                    pass
        
        calendar = CalendarStore()
        # Load prefs from disk or create default
        prefs = UserPreferences.load()
        # Add sample 1st person preference text if empty
        if not prefs.notes:
            sample_text = "I prefer afternoon meetings when possible. I hate early mornings before 10am. My work day is typically 9am to 5pm, and I like to keep lunch free from 12:30pm to 1:30pm. I'm flexible with online or in-person meetings."
            prefs.notes = sample_text
            prefs.save()
        
        # Seed holiday if not present (heuristic check)
        if not prefs.blackouts:
            from datetime import date
            prefs.add_blackout(date(2030, 12, 24), date(2030, 12, 26), "Holiday", hard=True)
        
        request_store = RequestStore()
        contact_store = ContactStore()
        memory_store = MemoryStore()
        
        routine_store = RoutineStore()
        reasoning_engine = ReasoningEngine(prefs)
        kg = SchedulingKG(calendar, prefs, contact_store, routine_store)
        
        _scheduler_state = SchedulerState(
            calendar,
            prefs,
            request_store,
            contact_store,
            memory_store,
            reasoning_engine,
            kg=kg,
        )  # noqa: PLW0603
        _scheduler_state.routine_store = routine_store
        
        # Wire KG dirty callback so writes to stores refresh the graph on next query
        def _mark_kg_dirty():
            if _scheduler_state.kg:
                _scheduler_state.kg.mark_dirty()
        calendar._on_save = _mark_kg_dirty
        contact_store._on_save = _mark_kg_dirty
        routine_store._on_save = _mark_kg_dirty
        prefs._on_save = _mark_kg_dirty
        
        # Pre-seed a routine if empty
        if not _scheduler_state.routine_store.list_routines():
            _scheduler_state.routine_store.add_routine("Gym", 3, 60, ["Monday", "Wednesday", "Friday"], "Morning")
            
    return _scheduler_state


async def _run_agent(prompt: str) -> str:
    """Run agent (new session per call so Gradio sync callbacks work)."""
    session = await create_scheduler_agent(_state(), current_date=date.today())
    try:
        return await session.run(prompt)
    finally:
        await session.close()


async def ping_agent() -> str:
    """Send a minimal ping to test connectivity."""
    return await _run_agent("Ping. Reply with 'Pong' only.")


def get_prefs_ui():
    p = _state().prefs
    return [
        p.prefer_afternoon, 
        p.default_buffer_minutes, 
        p.max_meetings_per_day or 0,
        p.autonomous_scheduling,
        p.main_location,
        p.work_hours_start.isoformat() if p.work_hours_start else "",
        p.work_hours_end.isoformat() if p.work_hours_end else "",
        p.lunch_break_start.isoformat() if p.lunch_break_start else "",
        p.lunch_break_end.isoformat() if p.lunch_break_end else "",
        p.meeting_mode
    ]


def save_prefs_ui(prefer_afternoon, buffer_mins, max_meetings, autonomous, location, work_start, work_end, lunch_start, lunch_end, mode):
    p = _state().prefs
    p.prefer_afternoon = prefer_afternoon
    p.default_buffer_minutes = int(buffer_mins)
    p.max_meetings_per_day = int(max_meetings) if max_meetings > 0 else None
    p.autonomous_scheduling = autonomous
    p.main_location = location
    
    # Handle optional times (accept HH:MM or 1pm, 9am, etc.)
    p.work_hours_start = _parse_time(work_start) if work_start and str(work_start).strip() else None
    p.work_hours_end = _parse_time(work_end) if work_end and str(work_end).strip() else None
    p.lunch_break_start = _parse_time(lunch_start) if lunch_start and str(lunch_start).strip() else None
    p.lunch_break_end = _parse_time(lunch_end) if lunch_end and str(lunch_end).strip() else None
    if (lunch_start or lunch_end) and p.lunch_break_start is None and p.lunch_break_end is None:
        return "Error: Invalid time format (use HH:MM or e.g. 1pm, 12:30)."
        
    p.meeting_mode = mode
    p.save()
    return "Preferences saved."


def update_prefs_nl(text: str):
    """Update preferences from natural language."""
    if not text.strip():
        return "Please enter instructions."
    
    try:
        updates = parse_preference_update(text)
        p = _state().prefs
        
        changes = []
        if "prefer_afternoon" in updates:
            p.prefer_afternoon = updates["prefer_afternoon"]
            changes.append(f"Prefer Afternoon: {p.prefer_afternoon}")
        
        if "avoid_morning_before" in updates:
            t = _parse_time(str(updates["avoid_morning_before"]))
            if t is not None:
                p.avoid_morning_before = t
                changes.append(f"Avoid Morning Before: {p.avoid_morning_before}")
            
        if "max_meetings_per_day" in updates:
            p.max_meetings_per_day = updates["max_meetings_per_day"]
            changes.append(f"Max Meetings: {p.max_meetings_per_day}")
            
        if "main_location" in updates:
            p.main_location = updates["main_location"]
            changes.append(f"Location: {p.main_location}")
            
        if "autonomous_scheduling" in updates:
            p.autonomous_scheduling = updates["autonomous_scheduling"]
            changes.append(f"Autonomous: {p.autonomous_scheduling}")

        if "work_hours_start" in updates:
            t = _parse_time(str(updates["work_hours_start"]))
            if t is not None:
                p.work_hours_start = t
                changes.append(f"Work Start: {p.work_hours_start}")
        
        if "work_hours_end" in updates:
            t = _parse_time(str(updates["work_hours_end"]))
            if t is not None:
                p.work_hours_end = t
                changes.append(f"Work End: {p.work_hours_end}")
            
        if "lunch_break_start" in updates:
            t = _parse_time(str(updates["lunch_break_start"]))
            if t is not None:
                p.lunch_break_start = t
                if "lunch_break_end" not in updates:
                    # "Lunch at 1pm" → assume 1 hour; set end to start + 1hr
                    from datetime import timedelta, datetime
                    dt = datetime.combine(date.today(), t) + timedelta(hours=1)
                    p.lunch_break_end = dt.time()
                changes.append(f"Lunch Start: {p.lunch_break_start}")
            
        if "lunch_break_end" in updates:
            t = _parse_time(str(updates["lunch_break_end"]))
            if t is not None:
                p.lunch_break_end = t
                if "lunch_break_start" not in updates and p.lunch_break_start is None:
                    from datetime import timedelta, datetime
                    dt = datetime.combine(date.today(), t) - timedelta(hours=1)
                    p.lunch_break_start = dt.time()
                changes.append(f"Lunch End: {p.lunch_break_end}")
            
        if "meeting_mode" in updates:
            p.meeting_mode = updates["meeting_mode"]
            changes.append(f"Meeting Mode: {p.meeting_mode}")

        if "min_meeting_start_time" in updates:
            t = _parse_time(str(updates["min_meeting_start_time"]))
            if t is not None:
                p.min_meeting_start_time = t
                changes.append(f"Earliest meeting start: {p.min_meeting_start_time}")

        if "max_meeting_end_time" in updates:
            t = _parse_time(str(updates["max_meeting_end_time"]))
            if t is not None:
                p.max_meeting_end_time = t
                changes.append(f"Latest meeting end: {p.max_meeting_end_time}")

        if "blackouts" in updates:
            for b in updates["blackouts"]:
                d1 = date.fromisoformat(b["start"])
                d2 = date.fromisoformat(b["end"])
                p.add_blackout(d1, d2, b.get("reason", "User blocked"), b.get("hard", True))
                changes.append(f"Added Blackout: {d1} to {d2}")
        
        p.save()
        return "Updated:\n" + "\n".join(changes) if changes else "No changes detected."
        
    except Exception as e:
        return f"Error updating preferences: {e}"


def _calendar_html() -> str:
    """Render current calendar as simple HTML table. Includes cancelled so rejected meetings show as cancelled."""
    state = _state()
    state.calendar._load()  # Always show latest persisted state (e.g. after approve/reject or preference-based scheduling)
    appts = state.calendar.list_all(include_cancelled=True)
    if not appts:
        return "<p>No appointments.</p>"
    rows = []
    for a in appts:
        rows.append(
            f"<tr><td>{a.start.strftime('%Y-%m-%d %H:%M')}</td><td>{a.end.strftime('%H:%M')}</td>"
            f"<td>{a.title}</td><td>{a.location or ''}</td><td>{a.status}</td></tr>"
        )
    return "<table><tr><th>Start</th><th>End</th><th>Title</th><th>Location</th><th>Status</th></tr>" + "".join(rows) + "</table>"


def _pending_html() -> str:
    """Render pending decisions with Approve/Reject buttons (buttons are placeholders; we use Gradio components)."""
    state = _state()
    pending = state.request_store.list_pending_decisions()
    if not pending:
        return "<p>No pending decisions.</p>"
    lines = []
    for d in pending:
        lines.append(
            f"<div style='border:1px solid #ccc; padding:8px; margin:8px 0'>"
            f"<b>Decision {d.id[:8]}…</b> Action: {d.action}<br/>"
            f"Explanation: {d.explanation}<br/>"
            f"Draft message: {d.draft_message_to_requester[:200] if d.draft_message_to_requester else '—'}…"
            f"</div>"
        )
    return "".join(lines)


def load_chat_history_from_mem(contact_name: str) -> list[dict[str, str]]:
    """Load history from MemoryStore + cross-persona messages so the chat shows full thread.
    When the agent reschedules and notifies this contact, that message appears here
    as the calendar owner (assistant) talking to them."""
    state = _state()
    events = []  # (timestamp, role, content)
    interactions = state.memory_store.get_history(contact_name, limit=30)
    for i in interactions:
        try:
            t = i.timestamp.timestamp() if hasattr(i.timestamp, "timestamp") else 0
        except Exception:
            t = 0
        events.append((t, "user", i.request_text))
        events.append((t + 0.001, "assistant", i.explanation or i.decision_action or ""))
    # Pull cross-persona messages (agent sent to this contact)
    for n in state.request_store.list_notifications_for_contact(contact_name):
        try:
            t = n.created_at.timestamp() if hasattr(n.created_at, "timestamp") else 0
        except Exception:
            t = 0
        events.append((t, "assistant", n.message))
    events.sort(key=lambda x: x[0])
    history = [{"role": r, "content": c} for _, r, c in events[-60:]]
    return history


def get_cross_persona_messages(contact_name: str) -> list[dict[str, str]]:
    """Drain any undelivered cross-persona messages for this contact."""
    state = _state()
    delivered = []
    remaining = []
    for msg in state.cross_persona_messages:
        if msg["recipient"].lower() == contact_name.lower():
            delivered.append(msg)
        else:
            remaining.append(msg)
    state.cross_persona_messages = remaining
    return [{"role": "assistant", "content": m["message"]} for m in delivered]


def get_message_trace(contact_name: str, limit: int = 20) -> str:
    """Format per-message trace for the selected contact: user message, agent response, reasoning."""
    state = _state()
    interactions = state.memory_store.get_history(contact_name, limit=limit)
    if not interactions:
        return "No messages yet for this contact."
    # Newest first for reading in UI
    lines = []
    for i in reversed(interactions):
        ts = i.timestamp.strftime("%Y-%m-%d %H:%M") if hasattr(i.timestamp, "strftime") else str(i.timestamp)
        lines.append(f"--- {ts} ---")
        lines.append(f"**User:** {i.request_text[:500]}{'…' if len(i.request_text) > 500 else ''}")
        agent_text = (i.explanation or i.decision_action or "")
        lines.append(f"**Agent:** {agent_text[:500]}{'…' if len(agent_text) > 500 else ''}")
        lines.append(f"**Reasoning:** {i.reasoning_trace if i.reasoning_trace else '—'}")
        lines.append("")
    return "\n".join(lines).strip()


async def respond_to_message(message: str, chat_history: list[dict[str, str]], contact_name: str) -> tuple[str, list[dict[str, str]], str]:
    """Handle user message in chat. Returns (cleared_input, updated_history, reasoning_trace)."""
    if not message.strip():
        return "", chat_history, ""

    state = _state()
    contact = state.contact_store.get_contact_by_name(contact_name)
    today = date.today()

    # Check for cross-persona messages that arrived for this contact
    cross_msgs = get_cross_persona_messages(contact_name)
    for cm in cross_msgs:
        chat_history.append(cm)

    # Run 3-agent pipeline with full conversation context
    try:
        response_text, reasoning_trace = await run_pipeline(
            state,
            user_message=message,
            contact_name=contact_name,
            contact=contact,
            current_date=today,
            conversation_context=chat_history[-14:] if chat_history else None,
        )
    except Exception as e:
        response_text = f"Error: {e}"
        reasoning_trace = "Error."

    # Store per-persona reasoning
    state.per_persona_reasoning[contact_name] = reasoning_trace or ""

    # Log interaction
    state.memory_store.log_interaction(
        contact_name=contact_name,
        request_text=message,
        decision_action="respond",
        explanation=response_text,
        reasoning_trace=reasoning_trace,
    )

    chat_history.append({"role": "user", "content": message})
    chat_history.append({"role": "assistant", "content": response_text})
    return "", chat_history, reasoning_trace or ""


def get_calendar_view() -> str:
    return _calendar_html()


def get_pending_view() -> str:
    return _pending_html()


def _find_tentative_in_slot(calendar, proposed_start, proposed_end):
    """If a decision has no appointment_id, find a tentative appointment in the same slot."""
    if not proposed_start or not proposed_end:
        return None
    for a in calendar.list_all(include_cancelled=False):
        if a.status != "tentative":
            continue
        if a.start == proposed_start and a.end == proposed_end:
            return a.id
        # Allow 1-minute tolerance for datetime comparison
        if abs((a.start - proposed_start).total_seconds()) < 60 and abs((a.end - proposed_end).total_seconds()) < 60:
            return a.id
    return None


def approve_decision(decision_id: str) -> str:
    state = _state()
    d = state.request_store.get_decision(decision_id)
    if not d:
        return f"Decision {decision_id} not found."
    appt_id = d.appointment_id
    if not appt_id and d.proposed_start and d.proposed_end:
        appt_id = _find_tentative_in_slot(state.calendar, d.proposed_start, d.proposed_end)
    if state.request_store.approve_decision(decision_id):
        if appt_id:
            state.calendar.confirm(appt_id)
        return f"Approved decision {decision_id[:8]}…"
    return f"Decision {decision_id} not found."


def reject_decision(decision_id: str) -> str:
    state = _state()
    d = state.request_store.get_decision(decision_id)
    if not d:
        return f"Decision {decision_id} not found."
    appt_id = d.appointment_id
    if not appt_id and d.proposed_start and d.proposed_end:
        appt_id = _find_tentative_in_slot(state.calendar, d.proposed_start, d.proposed_end)
    if appt_id:
        state.calendar.cancel(appt_id)
    state.request_store.reject_decision(decision_id)
    return f"Rejected decision {decision_id[:8]}… and removed from calendar."


def list_pending_ids() -> list[tuple[str, str]]:
    """Return list of (label, decision_id) for Gradio Dropdown — label is shown, decision_id is value passed to callbacks."""
    state = _state()
    pending = state.request_store.list_pending_decisions()
    out = []
    for d in pending:
        # Prefer appointment title + time for label when available
        if d.appointment_id:
            appt = state.calendar.get(d.appointment_id)
            if appt:
                label = f"{appt.title} — {appt.start.strftime('%a %Y-%m-%d %H:%M')}"
            else:
                label = f"{d.action} – {d.explanation[:50]}…"
        else:
            label = f"{d.action} – {d.explanation[:50]}…"
        out.append((label, d.id))
    return out


def get_explanation_for_decision(decision_id: str) -> str:
    state = _state()
    d = state.request_store.get_decision(decision_id)
    if not d:
        return "Decision not found."
    return f"Explanation: {d.explanation}\n\nDraft message to requester:\n{d.draft_message_to_requester}"


# ---------------------------------------------------------------------------
# LLM-powered external-event parsing
# ---------------------------------------------------------------------------

_EVENT_SYSTEM_PROMPT = """\
You are a scheduling assistant that extracts calendar-relevant information from
external event notifications (flight confirmations, meeting invites, reminders,
etc.).

Given the raw text of an event, return ONLY a JSON object:
{
  "title": "short event title",
  "date": "YYYY-MM-DD (best guess if relative dates are used)",
  "start_time": "HH:MM (24h) or null",
  "end_time": "HH:MM (24h) or null",
  "location": "location or null",
  "notes": "any extra scheduling-relevant detail (buffer needed, travel, etc.)"
}

If the text is empty or unintelligible, return:
{"title": null, "error": "Could not parse event."}
"""


def _parse_external_event(raw_text: str) -> str:
    """Use the LLM to extract scheduling data from an external event notification."""
    import logging

    if not raw_text.strip():
        return "Please paste an event notification (email, SMS, etc.) to parse."

    try:
        from scheduler.llm import llm_json
        from datetime import datetime, timedelta

        result = llm_json(_EVENT_SYSTEM_PROMPT, raw_text)

        if result.get("error") or not result.get("title"):
            return f"Could not extract event details: {result.get('error', 'unknown')}"

        title = result["title"]
        date_str = result.get("date")
        start_str = result.get("start_time")
        end_str = result.get("end_time")
        location = result.get("location")
        notes = result.get("notes", "")

        # Try to create a calendar entry
        state = _state()
        if date_str and start_str:
            start = datetime.fromisoformat(f"{date_str}T{start_str}")
            if end_str:
                end = datetime.fromisoformat(f"{date_str}T{end_str}")
            else:
                end = start + timedelta(hours=1)

            appt = state.calendar.add(
                title=title,
                start=start,
                end=end,
                location=location,
                activity_type="event",
                status="tentative",
            )
            parts = [f"Parsed and added tentative event: **{title}**"]
            parts.append(f"When: {start.strftime('%Y-%m-%d %H:%M')} – {end.strftime('%H:%M')}")
            if location:
                parts.append(f"Where: {location}")
            if notes:
                parts.append(f"Notes: {notes}")
            return "\n".join(parts)
        else:
            parts = [f"Parsed event: **{title}**"]
            if date_str:
                parts.append(f"Date: {date_str}")
            if notes:
                parts.append(f"Notes: {notes}")
            parts.append("(Could not determine exact time — add manually.)")
            return "\n".join(parts)

    except Exception as e:
        logging.getLogger(__name__).debug("LLM event parsing failed", exc_info=True)
        return f"Event parsing failed: {e}.  (Is the LLM configured?)"


def _ping_agent_sync() -> str:
    """Run ping_agent in sync context for startup validation."""
    return _run_async(ping_agent())


def check_routines_handler():
    state = _state()
    try:
        actions = run_proactive_scheduling(state, state.routine_store)
        return "\n".join(actions) if actions else "All routines are satisfied."
    except Exception as e:
        return f"Error running routines: {e}"

def list_notifications():
    state = _state()
    notes = state.request_store.list_notifications()
    if not notes:
        return "No outbound notifications."
    return "\n".join([f"To {n.recipient}: {n.message} (Sent: {n.sent})" for n in notes])


def run_ui():
    try:
        import gradio as gr
    except ImportError:
        print("Install gradio: pip install gradio")
        return

    ok, missing = check_config()
    if not ok:
        print(f"Warning: Missing env vars: {missing}. Set them in {_repo_root / '.env'}")
        print("Skipping agent ping (config incomplete).")
    else:
        # Validate agent endpoint before launching UI
        print("Pinging agent endpoint to validate AZURE_AI_PROJECT_ENDPOINT and deployment...")
        try:
            reply = _ping_agent_sync()
            if "pong" in reply.lower():
                print("Agent endpoint OK (ping succeeded).")
            else:
                print(f"Agent replied (endpoint reachable): {reply[:80]}...")
        except Exception as e:
            print("Agent ping failed. Check AZURE_AI_PROJECT_ENDPOINT, AZURE_AI_MODEL_DEPLOYMENT_NAME, and Azure credentials.")
            print(f"Error: {e}")
            sys.exit(1)

    # Initialize state
    state = _state()
    contacts = state.contact_store.list_contacts()
    contact_names = [c.name for c in contacts]

    # ── CSS for the multi-persona chat ──────────────────────────────────────
    custom_css = """
    .persona-tab { min-height: 600px; }
    .reasoning-panel { background: #1a1a2e !important; border-left: 3px solid #6c63ff !important; }
    .reasoning-panel textarea { font-family: 'JetBrains Mono', 'Fira Code', monospace !important; font-size: 12px !important; color: #a0e7e5 !important; }
    .chat-panel .chatbot { border: 1px solid #30305a !important; border-radius: 12px !important; }
    .persona-header { background: linear-gradient(135deg, #667eea, #764ba2); -webkit-background-clip: text; color: transparent; font-weight: 700; }
    """

    with gr.Blocks(title="RRL-Scheduler Agent", css=custom_css, theme=gr.themes.Soft()) as demo:
        gr.Markdown("# 💬 RRL-Scheduler – Multi-Persona Chat")
        gr.Markdown("Each contact has their own chat & reasoning panel. Messages route across personas automatically.")

        # ── Per-Persona Tabs ────────────────────────────────────────────────
        with gr.Tabs() as persona_tabs:
            # Store references to per-persona chatbot and reasoning components
            persona_components = {}

            for contact in contacts:
                cname = contact.name
                with gr.Tab(f"💬 {cname}") as tab:
                    with gr.Row():
                        # ── Left: Contact Info ─────────────────────────────
                        with gr.Column(scale=1, min_width=200):
                            gr.Markdown(f"### {cname}")
                            gr.Markdown(f"**Role:** {contact.relationship}")
                            gr.Markdown(f"**Tone:** {contact.tone}")
                            if contact.constraints:
                                gr.Markdown(f"**Constraints:** {contact.constraints}")

                        # ── Middle: Chat Panel ─────────────────────────────
                        with gr.Column(scale=3, elem_classes=["chat-panel"]):
                            chatbot = gr.Chatbot(
                                height=450,
                                label=f"Chat with {cname}",
                            )
                            msg_input = gr.Textbox(
                                label="Message",
                                placeholder=f"Type a message as {cname}…",
                                lines=1,
                            )
                            with gr.Row():
                                send_btn = gr.Button("Send", variant="primary", size="sm")
                                refresh_btn = gr.Button("↻ Refresh", size="sm")
                                clear_btn = gr.Button("Clear Chat", size="sm")

                        # ── Right: Reasoning Panel ─────────────────────────
                        with gr.Column(scale=2, elem_classes=["reasoning-panel"]):
                            gr.Markdown(f"### 🧠 Agent Reasoning ({cname})")
                            reasoning_box = gr.Textbox(
                                label="Latest Reasoning Trace",
                                lines=18,
                                interactive=False,
                                value="Waiting for interaction…",
                            )
                            trace_box = gr.Textbox(
                                label="Conversation Trace (all messages)",
                                lines=10,
                                interactive=False,
                                value="No trace yet.",
                            )

                    # Store for wiring events below
                    persona_components[cname] = {
                        "tab": tab,
                        "chatbot": chatbot,
                        "msg_input": msg_input,
                        "send_btn": send_btn,
                        "refresh_btn": refresh_btn,
                        "clear_btn": clear_btn,
                        "reasoning_box": reasoning_box,
                        "trace_box": trace_box,
                    }

            # ── Wire events for each persona ────────────────────────────────
            for cname, comp in persona_components.items():
                _contact_name = cname  # closure capture

                def _make_respond_wrapper(cn):
                    def respond_wrapper(message, chat_history):
                        cl, hist, rs = _run_async(respond_to_message(message, chat_history, cn))
                        trace = get_message_trace(cn)
                        return cl, hist, rs, trace
                    return respond_wrapper

                def _make_clear_handler(cn):
                    def clear_handler():
                        st = _state()
                        st.memory_store._interactions = [
                            i for i in st.memory_store._interactions
                            if i.contact_name.lower() != cn.lower()
                        ]
                        st.memory_store._save()
                        st.request_store._notifications = [
                            n for n in st.request_store._notifications
                            if (n.recipient or "").strip().lower() != cn.lower()
                        ]
                        # Also clear cross-persona for this contact
                        st.cross_persona_messages = [
                            m for m in st.cross_persona_messages
                            if m["recipient"].lower() != cn.lower()
                        ]
                        st.per_persona_reasoning[cn] = ""
                        return [], "", "", ""
                    return clear_handler

                def _make_refresh_handler(cn):
                    def refresh_handler():
                        history = load_chat_history_from_mem(cn)
                        # Also drain any cross-persona messages
                        cross_msgs = get_cross_persona_messages(cn)
                        for cm in cross_msgs:
                            history.append(cm)
                        reasoning = _state().per_persona_reasoning.get(cn, "No reasoning yet.")
                        trace = get_message_trace(cn)
                        return history, reasoning, trace
                    return refresh_handler

                rw = _make_respond_wrapper(cname)
                ch = _make_clear_handler(cname)
                rh = _make_refresh_handler(cname)

                outputs = [comp["msg_input"], comp["chatbot"], comp["reasoning_box"], comp["trace_box"]]

                comp["msg_input"].submit(rw, [comp["msg_input"], comp["chatbot"]], outputs)
                comp["send_btn"].click(rw, [comp["msg_input"], comp["chatbot"]], outputs)
                comp["tab"].select(rh, outputs=[comp["chatbot"], comp["reasoning_box"], comp["trace_box"]])
                comp["clear_btn"].click(ch, outputs=[comp["chatbot"], comp["msg_input"], comp["reasoning_box"], comp["trace_box"]])
                comp["refresh_btn"].click(rh, outputs=[comp["chatbot"], comp["reasoning_box"], comp["trace_box"]])

                # Load initial chat on app start
                demo.load(fn=rh, outputs=[comp["chatbot"], comp["reasoning_box"], comp["trace_box"]])

        # ── Quick Actions & System Tools ────────────────────────────────────
        with gr.Tab("⚡ Quick Actions"):
            with gr.Row():
                with gr.Column():
                    gr.Markdown("### Parse External Event")
                    event_text = gr.Textbox(
                        label="Paste event text",
                        placeholder="e.g., Your flight AA123 to NYC departs Friday 3pm…",
                        lines=2,
                    )
                    event_btn = gr.Button("Parse & Schedule")
                    event_out = gr.Textbox(label="Result", interactive=False)
                    event_btn.click(fn=_parse_external_event, inputs=[event_text], outputs=[event_out])

                with gr.Column():
                    gr.Markdown("### Add Contact")
                    new_contact_name = gr.Textbox(label="Name")
                    new_contact_desc = gr.Textbox(label="Description", lines=2)
                    add_contact_btn = gr.Button("Add")
                    add_contact_out = gr.Textbox(label="Result", interactive=False)

                    def add_contact_handler(name: str, desc: str):
                        if not name.strip():
                            return "Please enter a name."
                        c = state.contact_store.add_contact_from_description(name.strip(), desc.strip())
                        return f"Added {c.name} — Role: {c.relationship}, Tone: {c.tone}"

                    add_contact_btn.click(fn=add_contact_handler, inputs=[new_contact_name, new_contact_desc], outputs=[add_contact_out])

                with gr.Column():
                    gr.Markdown("### Proactive Routines")
                    routines_btn = gr.Button("Check & Schedule Routines")
                    routines_out = gr.Textbox(label="Output", interactive=False)
                    routines_btn.click(fn=check_routines_handler, outputs=[routines_out])

        # ── Preferences Tab ─────────────────────────────────────────────────
        with gr.Tab("⚙️ Preferences"):
            gr.Markdown("### Current Preferences (1st Person)")
            pref_notes_display = gr.Textbox(
                label="Your Preferences (as you've described them)",
                value=lambda: _state().prefs.notes or "No preferences set yet.",
                interactive=False,
                lines=4
            )

            gr.Markdown("---")
            gr.Markdown("### Natural Language Preferences")
            gr.Markdown("Tell the agent how to behave (e.g., 'I moved to NYC', 'I hate early meetings', 'Toggle autonomy').")
            pref_input = gr.Textbox(label="Instructions", placeholder="e.g., I'm working from home today.")
            pref_update_btn = gr.Button("Update Preferences")
            pref_update_out = gr.Textbox(label="Update Result", interactive=False)

            def update_prefs_and_refresh(text):
                result = update_prefs_nl(text)
                new_notes = _state().prefs.notes or "No preferences set yet."
                return result, new_notes
            
            pref_update_btn.click(fn=update_prefs_and_refresh, inputs=[pref_input], outputs=[pref_update_out, pref_notes_display])
            
            gr.Markdown("---")
            gr.Markdown("### Manual Controls")
            with gr.Row():
                pref_afternoon = gr.Checkbox(label="Prefer Afternoon")
                pref_autonomous = gr.Checkbox(label="Autonomous Scheduling")
            
            with gr.Row():
                pref_buffer = gr.Number(label="Buffer (mins)")
                pref_max_mtgs = gr.Number(label="Max Mtgs/Day")
                pref_location = gr.Textbox(label="Main Location")
            
            with gr.Row():
                pref_work_start = gr.Textbox(label="Work Start (e.g. 9am or 09:00)")
                pref_work_end = gr.Textbox(label="Work End (e.g. 5pm or 17:00)")
                pref_lunch_start = gr.Textbox(label="Lunch Start (e.g. 1pm or 13:00)")
                pref_lunch_end = gr.Textbox(label="Lunch End (e.g. 2pm or 14:00)")
            
            pref_mode = gr.Dropdown(choices=["any", "in_person", "online"], label="Meeting Mode")
            
            pref_save_msg = gr.Textbox(label="Status", interactive=False)
            
            # Load initial
            demo.load(
                fn=get_prefs_ui, 
                outputs=[
                    pref_afternoon, pref_buffer, pref_max_mtgs, pref_autonomous, pref_location,
                    pref_work_start, pref_work_end, pref_lunch_start, pref_lunch_end, pref_mode
                ]
            )
            
            gr.Button("Save Manual Preferences").click(
                fn=save_prefs_ui,
                inputs=[
                    pref_afternoon, pref_buffer, pref_max_mtgs, pref_autonomous, pref_location,
                    pref_work_start, pref_work_end, pref_lunch_start, pref_lunch_end, pref_mode
                ],
                outputs=[pref_save_msg]
            )

        with gr.Tab("📅 Calendar"):
            gr.Markdown("### Calendar & Feedback")
            gr.Markdown("Review appointments. Give feedback so the agent learns your preferences.")
            calendar_html = gr.HTML(get_calendar_view())
            gr.Button("Refresh Calendar").click(fn=get_calendar_view, outputs=[calendar_html])

            gr.Markdown("---")
            gr.Markdown("#### Pending decisions (tentative → confirmed)")
            gr.Markdown("Approve a scheduled slot to confirm the meeting on your calendar.")

            def get_pending_choices():
                return list_pending_ids()

            pending_dropdown = gr.Dropdown(
                choices=get_pending_choices(),
                label="Pending decision",
                interactive=True,
            )

            def refresh_pending_and_calendar():
                cal = get_calendar_view()
                choices = list_pending_ids()
                return gr.update(choices=choices, value=None), cal

            approve_btn = gr.Button("✓ Approve (confirm meeting)", variant="primary", size="sm")
            reject_pending_btn = gr.Button("✗ Reject", variant="stop", size="sm")
            pending_result = gr.Textbox(label="Result", interactive=False)

            def do_approve(decision_id):
                choices = get_pending_choices()
                cal = get_calendar_view()
                if not decision_id:
                    return "Select a pending decision first.", gr.update(choices=choices, value=None), cal
                msg = approve_decision(decision_id)
                choices = get_pending_choices()
                cal = get_calendar_view()
                return msg, gr.update(choices=choices, value=None), cal

            def do_reject_pending(decision_id):
                choices = get_pending_choices()
                cal = get_calendar_view()
                if not decision_id:
                    return "Select a pending decision first.", gr.update(choices=choices, value=None), cal
                msg = reject_decision(decision_id)
                choices = get_pending_choices()
                cal = get_calendar_view()
                return msg, gr.update(choices=choices, value=None), cal

            approve_btn.click(
                fn=do_approve,
                inputs=[pending_dropdown],
                outputs=[pending_result, pending_dropdown, calendar_html],
            )
            reject_pending_btn.click(
                fn=do_reject_pending,
                inputs=[pending_dropdown],
                outputs=[pending_result, pending_dropdown, calendar_html],
            )
            gr.Button("↻ Refresh pending list", size="sm").click(
                fn=refresh_pending_and_calendar,
                outputs=[pending_dropdown, calendar_html],
            )

            gr.Markdown("---")
            gr.Markdown("#### Give Feedback on an Appointment")

            def get_appointment_choices():
                appts = state.calendar.list_all()
                return [(f"{a.start.strftime('%m/%d %H:%M')} – {a.title} ({a.status})", a.id) for a in appts]

            appt_dropdown = gr.Dropdown(
                choices=get_appointment_choices(),
                label="Select Appointment",
                interactive=True,
            )
            refresh_appts_btn = gr.Button("↻ Refresh List", size="sm")
            refresh_appts_btn.click(
                fn=lambda: gr.update(choices=get_appointment_choices()),
                outputs=[appt_dropdown],
            )

            gr.Markdown("**Confirm tentative:** Select an appointment above and click below to mark it confirmed.")
            confirm_appt_btn = gr.Button("Confirm selected appointment", variant="primary", size="sm")
            confirm_result = gr.Textbox(label="Result", interactive=False)

            def confirm_selected_appointment(appt_id):
                if not appt_id:
                    return "Select an appointment first.", get_calendar_view()
                st = _state()
                appt = st.calendar.get(appt_id)
                if not appt:
                    return "Appointment not found.", get_calendar_view()
                if appt.status == "confirmed":
                    return f"'{appt.title}' is already confirmed.", get_calendar_view()
                st.calendar.confirm(appt_id)
                return f"Confirmed: {appt.title} at {appt.start.strftime('%m/%d %H:%M')}.", get_calendar_view()

            confirm_appt_btn.click(
                fn=confirm_selected_appointment,
                inputs=[appt_dropdown],
                outputs=[confirm_result, calendar_html],
            )

            with gr.Row():
                like_btn = gr.Button("👍 Good Decision", variant="primary", size="sm")
                dislike_btn = gr.Button("👎 Bad Decision", variant="stop", size="sm")

            feedback_text_input = gr.Textbox(
                label="Written Feedback (optional)",
                placeholder="e.g., I liked that you scheduled during lunch for this client, but next time ask me first about evening meetings.",
                lines=2,
            )
            submit_feedback_btn = gr.Button("Submit Feedback")
            feedback_result = gr.Textbox(label="Result", interactive=False)

            def handle_feedback(appt_id: str, approved: bool, text: str) -> str:
                if not appt_id:
                    return "Please select an appointment first."
                appt = state.calendar.get(appt_id)
                if not appt:
                    return "Appointment not found."
                # Find the most recent interaction related to this appointment
                target_interaction = None
                for i in reversed(state.memory_store._interactions):
                    if appt.title and appt.title.lower() in i.request_text.lower():
                        target_interaction = i
                        break
                    if appt.title and appt.title.lower() in (i.explanation or "").lower():
                        target_interaction = i
                        break

                if target_interaction:
                    state.memory_store.record_feedback(target_interaction.id, approved)
                    if text.strip():
                        state.memory_store.record_text_feedback(target_interaction.id, text.strip())
                else:
                    # Log a new interaction for direct feedback
                    inter = state.memory_store.log_interaction(
                        contact_name=", ".join(appt.participants) if appt.participants else "Unknown",
                        request_text=f"[Calendar feedback on: {appt.title}]",
                        decision_action="feedback",
                        explanation=f"User {'approved' if approved else 'rejected'} the appointment '{appt.title}' at {appt.start.strftime('%Y-%m-%d %H:%M')}",
                    )
                    state.memory_store.record_feedback(inter.id, approved)
                    if text.strip():
                        state.memory_store.record_text_feedback(inter.id, text.strip())

                emoji = "👍" if approved else "👎"
                result = f"{emoji} Feedback recorded for '{appt.title}'."
                if text.strip():
                    result += f"\nNote: \"{text.strip()}\""
                result += "\nThe agent will use this feedback for future scheduling decisions."
                return result

            like_btn.click(
                fn=lambda appt_id, text: handle_feedback(appt_id, True, text),
                inputs=[appt_dropdown, feedback_text_input],
                outputs=[feedback_result],
            )
            dislike_btn.click(
                fn=lambda appt_id, text: handle_feedback(appt_id, False, text),
                inputs=[appt_dropdown, feedback_text_input],
                outputs=[feedback_result],
            )
            submit_feedback_btn.click(
                fn=lambda appt_id, text: handle_feedback(appt_id, True, text) if text.strip() else "Please enter some feedback text.",
                inputs=[appt_dropdown, feedback_text_input],
                outputs=[feedback_result],
            )

    demo.launch(server_name="127.0.0.1", server_port=7867)


if __name__ == "__main__":
    run_ui()
