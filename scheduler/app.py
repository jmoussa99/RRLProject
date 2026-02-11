"""
Gradio UI for RRL-Scheduler: new request, calendar view, pending decisions (approve/reject), explanations.
Run from repo root: python -m RRLProject.scheduler.app
Or from RRLProject: python -m scheduler.app
"""
import sys
from datetime import date, time
from pathlib import Path
import asyncio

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
from scheduler.reasoning.modules import ReasoningEngine
from scheduler.tools.scheduler_tools import SchedulerState
from scheduler.agents.scheduler_agent import create_scheduler_agent
from scheduler.orchestrator import run_pipeline


_scheduler_state: SchedulerState | None = None


def _state() -> SchedulerState:
    """Singleton state for the app (calendar, prefs, request_store, contacts, memory)."""
    global _scheduler_state
    if _scheduler_state is None:
        calendar = CalendarStore()
        prefs = UserPreferences(prefer_afternoon=True, default_buffer_minutes=15)
        # Add basic blackout
        from datetime import date
        prefs.add_blackout(date(2030, 12, 24), date(2030, 12, 26), "Holiday", hard=True)
        
        request_store = RequestStore()
        contact_store = ContactStore()
        memory_store = MemoryStore()
        reasoning_engine = ReasoningEngine(prefs)
        
        _scheduler_state = SchedulerState(
            calendar, 
            prefs, 
            request_store,
            contact_store,
            memory_store,
            reasoning_engine
        )  # noqa: PLW0603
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
    return [p.prefer_afternoon, p.default_buffer_minutes, p.max_meetings_per_day or 0]


def save_prefs_ui(prefer_afternoon, buffer_mins, max_meetings):
    p = _state().prefs
    p.prefer_afternoon = prefer_afternoon
    p.default_buffer_minutes = int(buffer_mins)
    p.max_meetings_per_day = int(max_meetings) if max_meetings > 0 else None
    return "Preferences saved."


def _calendar_html() -> str:
    """Render current calendar as simple HTML table."""
    state = _state()
    appts = state.calendar.list_all()
    if not appts:
        return "<p>No appointments.</p>"
    rows = []
    for a in appts:
        rows.append(
            f"<tr><td>{a.start.strftime('%Y-%m-%d %H:%M')}</td><td>{a.end.strftime('%H:%M')}</td><td>{a.title}</td><td>{a.status}</td></tr>"
        )
    return "<table><tr><th>Start</th><th>End</th><th>Title</th><th>Status</th></tr>" + "".join(rows) + "</table>"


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
    """Load history from MemoryStore for the chatbot."""
    state = _state()
    # history in store is list of Interaction (request, decision/explanation)
    # We map request -> user_msg, explanation -> bot_msg
    interactions = state.memory_store.get_history(contact_name, limit=20)
    history = []
    # oldest first
    for i in reversed(interactions):
        history.append({"role": "user", "content": i.request_text})
        history.append({"role": "assistant", "content": i.explanation or i.decision_action})
    return history


async def respond_to_message(message: str, chat_history: list[dict[str, str]], contact_name: str) -> tuple[str, list[dict[str, str]]]:
    """Handle user message in chat."""
    if not message.strip():
        return "", chat_history

    state = _state()
    contact = state.contact_store.get_contact_by_name(contact_name)
    today = date.today()

    # Run 3-agent pipeline (Parser → Scheduler → Communicator) with token-optimized flow; fallback to single agent on parse failure
    try:
        response_text = await run_pipeline(
            state,
            user_message=message,
            contact_name=contact_name,
            contact=contact,
            current_date=today,
        )
    except Exception as e:
        response_text = f"Error: {e}"

    # Log interaction
    state.memory_store.log_interaction(
        contact_name=contact_name,
        request_text=message,
        decision_action="respond", 
        explanation=response_text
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
    return asyncio.run(ping_agent())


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
                gr.Markdown("### External Event Simulation")
                event_text = gr.Textbox(
                    label="Paste event text",
                    placeholder="e.g., Your flight AA123 to NYC departs Friday 3pm…",
                    lines=3,
                )
                event_btn = gr.Button("Parse & Schedule Event")
                event_out = gr.Textbox(label="Event Result", interactive=False)

                def sim_event(raw_text: str):
                    return _parse_external_event(raw_text)
                event_btn.click(fn=sim_event, inputs=[event_text], outputs=[event_out])

                gr.Markdown("---")
                gr.Markdown("### Add Contact (AI-assisted)")
                new_contact_name = gr.Textbox(label="Name", placeholder="e.g., Carol")
                new_contact_desc = gr.Textbox(
                    label="Describe this person",
                    placeholder="e.g., My manager at Acme Corp, prefers early mornings",
                    lines=2,
                )
                add_contact_btn = gr.Button("Add Contact")
                add_contact_out = gr.Textbox(label="Result", interactive=False)

                def add_contact_handler(name: str, desc: str):
                    if not name.strip():
                        return "Please enter a name."
                    c = state.contact_store.add_contact_from_description(name.strip(), desc.strip())
                    # Refresh dropdown choices
                    return (
                        f"Added {c.name} — Role: {c.relationship}, "
                        f"Tone: {c.tone}, Constraints: {c.constraints}"
                    )

                add_contact_btn.click(
                    fn=add_contact_handler,
                    inputs=[new_contact_name, new_contact_desc],
                    outputs=[add_contact_out],
                )

            with gr.Column(scale=3):
                chatbot = gr.Chatbot(height=500)
                msg = gr.Textbox(label="Message", placeholder="e.g., Are you free for lunch tomorrow?")
                with gr.Row():
                    send_btn = gr.Button("Send")
                    clear_btn = gr.Button("Clear Chat")

                # Chat logic
                # Note: Gradio Chatbot expects list of messages [{"role": "user", "content": "x"}, ...] OR list of list for older versions.
                # My load_chat_history returns list of list [[req, resp]]. 
                # Let's stick to list of list format for compatibility if "type='messages'" is not strictly required or use type="tuples".
                # Actually, standard Gr Chatbot uses tuples [[user, bot]] by default.
                
                # Check gradio version installed? Assuming recent.
                # Let's use type="tuples" explicitly to match my history format.
                
                def respond_wrapper(message, chat_history, contact_name):
                    return asyncio.run(respond_to_message(message, chat_history, contact_name))

                msg.submit(respond_wrapper, [msg, chatbot, contact_dropdown], [msg, chatbot])
                send_btn.click(respond_wrapper, [msg, chatbot, contact_dropdown], [msg, chatbot])
                
                # Update chat history when contact changes
                def change_contact(name):
                    return load_chat_history_from_mem(name)
                
                contact_dropdown.change(fn=change_contact, inputs=[contact_dropdown], outputs=[chatbot])
                # Initialize info
                demo.load(fn=update_contact_info, inputs=[contact_dropdown], outputs=[info_md])
                demo.load(fn=change_contact, inputs=[contact_dropdown], outputs=[chatbot])

        with gr.Tab("System & Memory"):
            gr.Markdown("### Internal Reasoning State")
            refresh_sys = gr.Button("Refresh System State")
            
            with gr.Row():
                with gr.Column():
                    gr.Markdown("**Learned Patterns**")
                    patterns = gr.Textbox(label="Memory Analysis", lines=5)
                with gr.Column():
                    gr.Markdown("**Recent Decisions**")
                    decisions = gr.JSON(label="Last 5 Decisions")
            
            def get_system_state():
                return (
                    state.memory_store.get_learned_patterns(),
                    [d.to_dict() for d in state.request_store.list_pending_decisions()[-5:]]
                )
            
            refresh_sys.click(fn=get_system_state, outputs=[patterns, decisions])

        with gr.Tab("Preferences"):
            pref_afternoon = gr.Checkbox(label="Prefer Afternoon")
            pref_buffer = gr.Number(label="Default Buffer (minutes)")
            pref_max_mtgs = gr.Number(label="Max Meetings per Day (0 = no limit)")
            pref_msg = gr.Textbox(label="Status", interactive=False)
            
            demo.load(fn=get_prefs_ui, outputs=[pref_afternoon, pref_buffer, pref_max_mtgs])
            gr.Button("Save Preferences").click(
                fn=save_prefs_ui,
                inputs=[pref_afternoon, pref_buffer, pref_max_mtgs],
                outputs=[pref_msg]
            )

        with gr.Tab("Calendar"):
            calendar_html = gr.HTML(get_calendar_view())
            gr.Button("Refresh").click(fn=get_calendar_view, outputs=[calendar_html])

    demo.launch(server_name="127.0.0.1", server_port=7867, theme=gr.themes.Soft())


if __name__ == "__main__":
    run_ui()
