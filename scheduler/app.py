"""
Gradia UI for RRL-Scheduler: new request, calendar view, pending decisions (approve/reject), explanations.
Run from repo root: python -m RRLProject.scheduler.app
Or from RRLProject: python -m scheduler.app
"""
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
        p.meeting_mode,
        p.notes or "",
    ]


def save_prefs_ui(prefer_afternoon, buffer_mins, max_meetings, autonomous, location, work_start, work_end, lunch_start, lunch_end, mode):
    p = _state().prefs
    p.prefer_afternoon = prefer_afternoon
    p.default_buffer_minutes = int(buffer_mins)
    p.max_meetings_per_day = int(max_meetings) if max_meetings > 0 else None
    p.autonomous_scheduling = autonomous
    p.main_location = location
    
    # Handle optional times
    try:
        p.work_hours_start = time.fromisoformat(work_start) if work_start.strip() else None
        p.work_hours_end = time.fromisoformat(work_end) if work_end.strip() else None
        p.lunch_break_start = time.fromisoformat(lunch_start) if lunch_start.strip() else None
        p.lunch_break_end = time.fromisoformat(lunch_end) if lunch_end.strip() else None
    except ValueError:
        return "Error: Invalid time format (use HH:MM)."
        
    p.meeting_mode = mode
    p.save()
    return "Preferences saved."


def update_prefs_nl(text: str):
    """Update preferences from natural language. The full paragraph is stored and sent to the agent as context."""
    if not text.strip():
        return "Please enter instructions."
    
    try:
        p = _state().prefs
        # Always store the raw paragraph so the agent keeps it in context (get_preferences includes notes)
        p.notes = text.strip()
        p.save()  # Persist paragraph even if parsing below fails

        updates = parse_preference_update(text)
        changes = []
        if "prefer_afternoon" in updates:
            p.prefer_afternoon = updates["prefer_afternoon"]
            changes.append(f"Prefer Afternoon: {p.prefer_afternoon}")
        
        if "avoid_morning_before" in updates:
            p.avoid_morning_before = time.fromisoformat(updates["avoid_morning_before"])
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
            p.work_hours_start = time.fromisoformat(updates["work_hours_start"])
            changes.append(f"Work Start: {p.work_hours_start}")
        
        if "work_hours_end" in updates:
            p.work_hours_end = time.fromisoformat(updates["work_hours_end"])
            changes.append(f"Work End: {p.work_hours_end}")
            
        if "lunch_break_start" in updates:
            p.lunch_break_start = time.fromisoformat(updates["lunch_break_start"])
            changes.append(f"Lunch Start: {p.lunch_break_start}")
            
        if "lunch_break_end" in updates:
            p.lunch_break_end = time.fromisoformat(updates["lunch_break_end"])
            changes.append(f"Lunch End: {p.lunch_break_end}")
            
        if "meeting_mode" in updates:
            p.meeting_mode = updates["meeting_mode"]
            changes.append(f"Meeting Mode: {p.meeting_mode}")
            
        if "blackouts" in updates:
            for b in updates["blackouts"]:
                d1 = date.fromisoformat(b["start"])
                d2 = date.fromisoformat(b["end"])
                p.add_blackout(d1, d2, b.get("reason", "User blocked"), b.get("hard", True))
                changes.append(f"Added Blackout: {d1} to {d2}")

        p.save()  # Persist any structured updates
        if changes:
            return "Your paragraph is saved and will be kept in context for the agent.\n\nStructured updates:\n" + "\n".join(changes)
        return "Your paragraph is saved and will be kept in context for the agent."
        
    except Exception as e:
        return f"Error updating preferences: {e}"


def _calendar_html() -> str:
    """Render current calendar as simple HTML table."""
    state = _state()
    appts = state.calendar.list_all()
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


def load_chat_history_from_mem(contact_name: str) -> list[list[str]]:
    """Load history from MemoryStore + outbound notifications so the chat shows full thread.
    When the agent reschedules and notifies this contact, that message appears here as the calendar owner (assistant) talking to them — so roleplayed contacts see what was 'sent' to them and can reply."""
    state = _state()
    # Events: (timestamp, role, content). 'user' = contact wrote to owner; 'assistant' = owner (or agent as owner) wrote to contact
    events = []
    interactions = state.memory_store.get_history(contact_name, limit=30)
    for i in interactions:
        try:
            t = i.timestamp.timestamp() if hasattr(i.timestamp, "timestamp") else 0
        except Exception:
            t = 0
        events.append((t, "user", i.request_text))
        events.append((t + 0.001, "assistant", i.explanation or i.decision_action or ""))
    for n in state.request_store.list_notifications_for_contact(contact_name):
        try:
            t = n.created_at.timestamp() if hasattr(n.created_at, "timestamp") else 0
        except Exception:
            t = 0
        events.append((t, "assistant", n.message))
    events.sort(key=lambda x: x[0])
    history = [{"role": r, "content": c} for _, r, c in events[-60:]]  # last 60 messages
    return history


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


async def respond_to_message(message: str, chat_history: list[dict[str, str]], contact_name: str) -> tuple[str, list[dict[str, str]]]:
    """Handle user message in chat."""
    if not message.strip():
        return "", chat_history

    state = _state()
    contact = state.contact_store.get_contact_by_name(contact_name)
    today = date.today()

    # Learn facts from this interaction (Simple heuristic or LLM call could go here)
    # For now, we assume the pipeline might handle it or we add a separate 'Fact Extractor'.
    # For this iteration, we'll let the system learn implicitly via 'patterns'.

    # Run 3-agent pipeline with recent conversation so agent can adjust when e.g. contact says "that doesn't work"
    try:
        response_text, reasoning_trace = await run_pipeline(
            state,
            user_message=message,
            contact_name=contact_name,
            contact=contact,
            current_date=today,
            conversation_context=chat_history[-14:] if chat_history else None,  # last ~7 exchanges
        )
    except Exception as e:
        response_text = f"Error: {e}"
        reasoning_trace = "Error."

    # Log interaction (with per-message reasoning for System & Memory trace)
    state.memory_store.log_interaction(
        contact_name=contact_name,
        request_text=message,
        decision_action="respond",
        explanation=response_text,
        reasoning_trace=reasoning_trace,
    )

    chat_history.append({"role": "user", "content": message})
    chat_history.append({"role": "assistant", "content": response_text})
    return "", chat_history


def get_calendar_view() -> str:
    return _calendar_html()


def get_pending_view() -> str:
    return _pending_html()


def approve_decision(decision_id: str) -> str:
    state = _state()
    if state.request_store.approve_decision(decision_id):
        appt_id = next((d.appointment_id for d in state.request_store._decisions if d.id == decision_id), None)
        if appt_id:
            state.calendar.confirm(appt_id)
        return f"Approved decision {decision_id[:8]}…"
    return f"Decision {decision_id} not found."


def reject_decision(decision_id: str) -> str:
    state = _state()
    if state.request_store.reject_decision(decision_id):
        return f"Rejected decision {decision_id[:8]}…"
    return f"Decision {decision_id} not found."


def list_pending_ids() -> list[tuple[str, str]]:
    """Return list of (decision_id, short_label) for dropdown/buttons."""
    state = _state()
    pending = state.request_store.list_pending_decisions()
    return [(d.id, f"{d.action} – {d.explanation[:50]}…") for d in pending]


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
    default_contact = contact_names[0] if contact_names else "Unknown"

    with gr.Blocks(title="RRL-Scheduler Agent") as demo:
        gr.Markdown("# RRL-Scheduler – Advanced Agentic System")
        gr.Markdown("Agentic scheduling with persona-based chat, memory, and reasoning.")

        with gr.Row():
            with gr.Column(scale=1):
                gr.Markdown("### 1. Select Persona")
                contact_dropdown = gr.Dropdown(
                    choices=contact_names, 
                    value=default_contact, 
                    label="Chatting with:", 
                    interactive=True
                )
                
                info_md = gr.Markdown(value="Loading...")
                
                def update_contact_info(name):
                    c = state.contact_store.get_contact_by_name(name)
                    if c:
                        return f"**Role:** {c.relationship}\n\n**Tone:** {c.tone}\n\n**Constraints:** {c.constraints}"
                    return "Contact not found."
                
                contact_dropdown.change(fn=update_contact_info, inputs=[contact_dropdown], outputs=[info_md])
                
                gr.Markdown("---")
                gr.Markdown("### Quick Actions")
                with gr.Accordion("Parse External Event", open=False):
                    event_text = gr.Textbox(
                        label="Paste event text",
                        placeholder="e.g., Your flight AA123 to NYC departs Friday 3pm…",
                        lines=2,
                    )
                    event_btn = gr.Button("Parse & Schedule")
                    event_out = gr.Textbox(label="Result", interactive=False)
                    event_btn.click(fn=_parse_external_event, inputs=[event_text], outputs=[event_out])

                with gr.Accordion("Add Contact", open=False):
                    new_contact_name = gr.Textbox(label="Name")
                    new_contact_desc = gr.Textbox(label="Description", lines=2)
                    add_contact_btn = gr.Button("Add")
                    add_contact_out = gr.Textbox(label="Result", interactive=False)

                    def add_contact_handler(name: str, desc: str):
                        if not name.strip():
                            return "Please enter a name."
                        c = state.contact_store.add_contact_from_description(name.strip(), desc.strip())
                        return f"Added {c.name} — Role: {c.relationship}, Tone: {c.tone}"

                    add_contact_btn.click(
                        fn=add_contact_handler,
                        inputs=[new_contact_name, new_contact_desc],
                        outputs=[add_contact_out],
                    )

                # New Proactive Section
                gr.Markdown("---")
                gr.Markdown("### Autonomous Features")
                with gr.Accordion("Proactive Routines", open=False):
                    routines_btn = gr.Button("Check & Schedule Routines")
                    routines_out = gr.Textbox(label="Output", interactive=False)
                    routines_btn.click(fn=check_routines_handler, outputs=[routines_out])

                with gr.Accordion("Notifications Queue", open=False):
                    notes_btn = gr.Button("Refresh Notifications")
                    notes_out = gr.Textbox(label="Pending Notifications", interactive=False)
                    notes_btn.click(fn=list_notifications, outputs=[notes_out])

            with gr.Column(scale=3):
                chatbot = gr.Chatbot(height=500)
                msg = gr.Textbox(label="Message", placeholder="e.g., Are you free for lunch tomorrow?")
                with gr.Row():
                    send_btn = gr.Button("Send")
                    clear_btn = gr.Button("Clear Chat")

                # Chat logic
                def respond_wrapper(message, chat_history, contact_name):
                    return _run_async(respond_to_message(message, chat_history, contact_name))

                msg.submit(respond_wrapper, [msg, chatbot, contact_dropdown], [msg, chatbot])
                send_btn.click(respond_wrapper, [msg, chatbot, contact_dropdown], [msg, chatbot])
                
                # Clear chat button handler
                def clear_chat_handler(contact_name):
                    """Clear chat history for the current contact and reset input."""
                    state = _state()
                    # Clear memory for this contact - remove all interactions for this contact
                    state.memory_store._interactions = [
                        i for i in state.memory_store._interactions 
                        if i.contact_name.lower() != contact_name.lower()
                    ]
                    state.memory_store._save()
                    # Clear notifications for this contact
                    state.request_store._notifications = [
                        n for n in state.request_store._notifications
                        if (n.recipient or "").strip().lower() != contact_name.lower()
                    ]
                    return [], ""  # Return empty chat history and empty message
                
                clear_btn.click(fn=clear_chat_handler, inputs=[contact_dropdown], outputs=[chatbot, msg])
                
                # Update chat history when contact changes
                def change_contact(name):
                    return load_chat_history_from_mem(name)
                
                contact_dropdown.change(fn=change_contact, inputs=[contact_dropdown], outputs=[chatbot])
                # Initialize info
                demo.load(fn=update_contact_info, inputs=[contact_dropdown], outputs=[info_md])
                demo.load(fn=change_contact, inputs=[contact_dropdown], outputs=[chatbot])

        with gr.Tab("System & Memory"):
            gr.Markdown("### Message trace")
            gr.Markdown("Per-message reasoning for the selected contact. Click Refresh to update.")
            message_trace_out = gr.Textbox(label="Conversation trace", lines=12, interactive=False)
            gr.Markdown("---")
            gr.Markdown("### Internal Reasoning State")
            refresh_sys = gr.Button("Refresh System State")
            with gr.Row():
                with gr.Column():
                    gr.Markdown("**Reasoning Trace (Chain of Thought)**")
                    reasoning_trace = gr.JSON(label="Latest Decision Logic")
                with gr.Column():
                    gr.Markdown("**Learned Patterns & History**")
                    patterns = gr.Textbox(label="Memory Analysis", lines=10)
            def get_system_state(contact_name):
                msg_trace = get_message_trace(contact_name)
                latest_decision = state.request_store.list_pending_decisions()
                trace = {"info": "No recent decisions"}
                if latest_decision:
                    d = latest_decision[-1]
                    explanation_text = d.explanation
                    system_trace_text = "N/A"
                    if "[System Trace]:" in d.explanation:
                        parts = d.explanation.split("[System Trace]:")
                        explanation_text = parts[0].strip()
                        system_trace_text = parts[1].strip()
                    trace = {
                        "id": d.id,
                        "action": d.action,
                        "final_explanation": explanation_text,
                        "system_trace_raw": system_trace_text,
                        "priority_override": "Yes" if "Priority Override" in d.explanation else "No",
                    }
                return (msg_trace, trace, state.memory_store.get_learned_patterns())
            refresh_sys.click(
                fn=get_system_state,
                inputs=[contact_dropdown],
                outputs=[message_trace_out, reasoning_trace, patterns],
            )

        with gr.Tab("Preferences"):
            gr.Markdown("### Describe your preferences (the agent keeps this in context)")
            gr.Markdown(
                "Enter a paragraph in your own words. This text is stored and given to the agent so it can "
                "reason about your preferences when scheduling. You can also set manual controls below."
            )
            pref_input = gr.Textbox(
                label="Your preferences in natural language",
                placeholder="e.g., I work 9–5 with lunch 12–1. I prefer afternoon meetings and avoid anything before 10am. I'm flexible with online or in-person.",
                lines=5,
            )
            pref_update_btn = gr.Button("Save and keep in context")
            pref_update_out = gr.Textbox(label="Result", interactive=False)

            pref_notes_display = gr.Textbox(
                label="Currently in context for the agent",
                value=lambda: _state().prefs.notes or "No preferences set yet.",
                interactive=False,
                lines=4,
            )

            def update_prefs_and_refresh(text):
                result = update_prefs_nl(text)
                new_notes = _state().prefs.notes or "No preferences set yet."
                return result, new_notes

            pref_update_btn.click(fn=update_prefs_and_refresh, inputs=[pref_input], outputs=[pref_update_out, pref_notes_display])

            gr.Markdown("---")
            gr.Markdown("### Manual overrides (optional)")
            with gr.Row():
                pref_afternoon = gr.Checkbox(label="Prefer Afternoon")
                pref_autonomous = gr.Checkbox(label="Autonomous Scheduling")
            
            with gr.Row():
                pref_buffer = gr.Number(label="Buffer (mins)")
                pref_max_mtgs = gr.Number(label="Max Mtgs/Day")
                pref_location = gr.Textbox(label="Main Location")
            
            with gr.Row():
                pref_work_start = gr.Textbox(label="Work Start (HH:MM)")
                pref_work_end = gr.Textbox(label="Work End (HH:MM)")
                pref_lunch_start = gr.Textbox(label="Lunch Start (HH:MM)")
                pref_lunch_end = gr.Textbox(label="Lunch End (HH:MM)")
            
            pref_mode = gr.Dropdown(choices=["any", "in_person", "online"], label="Meeting Mode")
            
            pref_save_msg = gr.Textbox(label="Status", interactive=False)
            
            # Load initial (including current notes so user can edit the paragraph)
            demo.load(
                fn=get_prefs_ui,
                outputs=[
                    pref_afternoon, pref_buffer, pref_max_mtgs, pref_autonomous, pref_location,
                    pref_work_start, pref_work_end, pref_lunch_start, pref_lunch_end, pref_mode,
                    pref_input,
                ],
            )
            
            gr.Button("Save Manual Preferences").click(
                fn=save_prefs_ui,
                inputs=[
                    pref_afternoon, pref_buffer, pref_max_mtgs, pref_autonomous, pref_location,
                    pref_work_start, pref_work_end, pref_lunch_start, pref_lunch_end, pref_mode
                ],
                outputs=[pref_save_msg]
            )

        with gr.Tab("Calendar"):
            gr.Markdown("### Calendar & Feedback")
            gr.Markdown("Review appointments. Give feedback so the agent learns your preferences.")
            calendar_html = gr.HTML(get_calendar_view())
            gr.Button("Refresh Calendar").click(fn=get_calendar_view, outputs=[calendar_html])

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

    demo.launch(server_name="127.0.0.1", server_port=7867, theme=gr.themes.Soft())


if __name__ == "__main__":
    run_ui()
