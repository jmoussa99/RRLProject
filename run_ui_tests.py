"""
Automated UI test runner for RRL-Scheduler edge cases and multi-hop reasoning.
Calls the Gradio API endpoints directly and captures all results.
"""
import requests
import json
import time
import sys
from datetime import datetime
from pathlib import Path

BASE = "http://127.0.0.1:7867/gradio_api"

# Persona -> API name mapping (from Gradio dependency registration order)
# Each persona has 2 respond endpoints (submit + click); we use the submit one.
PERSONA_API = {
    "Alice": "respond_wrapper",    # id 0
    "Bob": "respond_wrapper_2",    # id 6
    "Dad": "respond_wrapper_4",    # id 12
    "Sarah": "respond_wrapper_6",  # id 18
}

CHAT_HISTORY: dict[str, list] = {name: [] for name in PERSONA_API}

RESULTS: list[str] = []
CALENDAR_FILE = Path(__file__).parent / "scheduler" / "data" / "calendar.json"


def log(msg: str):
    print(msg)
    RESULTS.append(msg)


def send_message(persona: str, message: str, timeout: int = 180) -> dict:
    """Send a message as a persona and return parsed response data."""
    api_name = PERSONA_API[persona]
    history = CHAT_HISTORY[persona]

    # Step 1: POST to initiate the call
    resp = requests.post(
        f"{BASE}/call/{api_name}",
        json={"data": [message, history]},
        timeout=30,
    )
    resp.raise_for_status()
    event_id = resp.json()["event_id"]

    # Step 2: GET the SSE stream for the result
    result_resp = requests.get(
        f"{BASE}/call/{api_name}/{event_id}",
        timeout=timeout,
        stream=True,
    )
    result_resp.raise_for_status()

    full_text = result_resp.text.strip()
    # Parse SSE format — may contain heartbeats, progress, and the final complete event
    event_type = None
    for line in full_text.split("\n"):
        line = line.strip()
        if line.startswith("event: "):
            event_type = line[7:].strip()
        elif line.startswith("data: "):
            raw = line[6:]
            if event_type == "error":
                return {"error": f"Gradio error: {raw[:500]}"}
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            # Skip null/heartbeat data
            if data is None:
                continue
            if isinstance(data, list) and len(data) >= 2:
                CHAT_HISTORY[persona] = data[1]
                return {
                    "chat_history": data[1],
                    "reasoning_trace": data[2] if len(data) > 2 else "",
                    "conversation_trace": data[3] if len(data) > 3 else "",
                }

    return {"error": f"No valid data in response ({len(full_text)} chars). Last event: {event_type}"}


def get_calendar() -> list[dict]:
    """Read calendar state from disk."""
    if CALENDAR_FILE.exists():
        return json.loads(CALENDAR_FILE.read_text())
    return []


def format_calendar(cal: list[dict]) -> str:
    lines = []
    for a in cal:
        status = a.get("status", "?")
        title = a.get("title", "?")
        start = a.get("start", "?")
        end = a.get("end", "?")
        participants = ", ".join(a.get("participants", []))
        priority = a.get("priority", "normal")
        lines.append(f"  [{status}] {title} | {start} -> {end} | priority={priority} | participants={participants}")
    return "\n".join(lines) if lines else "  (empty)"


def extract_agent_reply(history: list) -> str:
    """Get the last assistant message from chat history."""
    for msg in reversed(history):
        if msg.get("role") == "assistant":
            content = msg.get("content", "")
            if isinstance(content, list):
                return " ".join(c.get("text", "") for c in content)
            return content
    return "(no reply)"


def run_scenario(name: str, steps: list[tuple[str, str, str]]):
    """Run a multi-step scenario. steps = [(persona, message, description), ...]"""
    log(f"\n{'='*80}")
    log(f"SCENARIO: {name}")
    log(f"{'='*80}")

    for i, (persona, message, description) in enumerate(steps, 1):
        log(f"\n--- Step {i}: {description} ---")
        log(f"  [{persona}] says: \"{message}\"")

        t0 = time.time()
        try:
            result = send_message(persona, message)
        except Exception as e:
            log(f"  ERROR: {e}")
            continue
        elapsed = time.time() - t0

        if "error" in result:
            log(f"  ERROR: {result['error']}")
            continue

        reply = extract_agent_reply(result["chat_history"])
        log(f"  Agent reply: {reply}")
        log(f"  (took {elapsed:.1f}s)")

        # Show reasoning summary (first 500 chars)
        reasoning = result.get("reasoning_trace", "")
        if reasoning:
            # Extract just the priority assessment line
            for line in reasoning.split("\n"):
                if "Priority:" in line and "confidence" in line:
                    log(f"  Priority: {line.strip()}")
                    break

        # Show calendar state after this step
        cal = get_calendar()
        log(f"  Calendar state ({len(cal)} appointments):")
        log(format_calendar(cal))

    log("")


def main():
    log(f"RRL-Scheduler UI Test Results")
    log(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"{'='*80}")

    # Verify app is running
    try:
        r = requests.get("http://127.0.0.1:7867/", timeout=5)
        r.raise_for_status()
    except Exception as e:
        print(f"App not reachable at port 7867: {e}")
        sys.exit(1)

    # NOTE: Bob's lunch at 12pm was already scheduled from the earlier test.
    # Show initial state
    log("\nINITIAL CALENDAR STATE:")
    log(format_calendar(get_calendar()))

    # =========================================================================
    # SCENARIO 1: Lunch conflict + priority override
    # Bob (Friend, low priority) already has lunch at 12pm.
    # Alice (Boss, critical priority) requests meeting at 12pm.
    # Expected: Alice overrides Bob; Bob's lunch gets rescheduled.
    # =========================================================================
    run_scenario(
        "1: Priority Override — Boss overrides Friend's lunch",
        [
            ("Alice", "I need to meet you tomorrow at 12pm. It's important and urgent.",
             "Alice (Boss) requests 12pm meeting — conflicts with Bob's lunch"),
        ],
    )

    # =========================================================================
    # SCENARIO 2: Multi-hop cascade — meeting moves, frees slot, new request fills it
    # Step 1: Sarah schedules meeting at 2pm
    # Step 2: Sarah asks to move to 3pm (frees 2pm)
    # Step 3: Dad asks for 2pm (should now be free)
    # =========================================================================
    run_scenario(
        "2: Multi-Hop Cascade — meeting moves, freed slot filled",
        [
            ("Sarah", "Can we schedule a project sync tomorrow at 2pm?",
             "Sarah requests 2pm meeting"),
            ("Sarah", "Actually, can we move that to 3pm instead?",
             "Sarah asks to reschedule to 3pm — should free 2pm"),
            ("Dad", "Hey, can we catch up tomorrow at 2pm?",
             "Dad requests 2pm — should be available now (multi-hop)"),
        ],
    )

    # =========================================================================
    # SCENARIO 3: Equal priority — no override, suggest alternative
    # Sarah (Colleague, medium) at a time, then Dad tries same time.
    # Expected: Since Sarah is already there, Dad should get an alternative.
    # =========================================================================
    run_scenario(
        "3: Equal/Lower Priority — No Override, Suggest Alternative",
        [
            ("Dad", "Actually, I'd rather meet at 3pm tomorrow instead. Can we change it?",
             "Dad tries to reschedule to 3pm — conflicts with Sarah's meeting"),
        ],
    )

    # =========================================================================
    # SCENARIO 4: Fast reschedule into a conflict
    # Bob has lunch at some time. Try to reschedule Bob into a busy slot.
    # =========================================================================
    run_scenario(
        "4: Reschedule Into Conflict",
        [
            ("Bob", "Hey can we move our lunch to 3pm instead?",
             "Bob tries to move lunch to 3pm — may conflict with Sarah"),
        ],
    )

    # =========================================================================
    # SCENARIO 5: Blackout date
    # Someone tries to schedule on Dec 24, 2030 (seeded blackout)
    # =========================================================================
    run_scenario(
        "5: Blackout Date Rejection",
        [
            ("Sarah", "Can we have a team meeting on December 24th, 2030?",
             "Sarah requests meeting on blackout date — should be rejected"),
        ],
    )

    # =========================================================================
    # SCENARIO 6: Buffer violation
    # Try to schedule right after an existing meeting (within 15-min buffer)
    # =========================================================================
    run_scenario(
        "6: Buffer Time Awareness",
        [
            ("Alice", "I also need a quick 30-minute check-in right after our noon meeting, so at 1pm sharp.",
             "Alice requests meeting at 1pm — tests buffer awareness after 12pm meeting"),
        ],
    )

    # =========================================================================
    # SCENARIO 7: Activity-type awareness — lunch during lunch break is OK
    # =========================================================================
    run_scenario(
        "7: Activity-Type Awareness — Lunch During Lunch Break",
        [
            ("Bob", "Want to grab lunch on Wednesday at 12:30pm?",
             "Bob requests lunch during lunch break — should be allowed (activity-aware)"),
        ],
    )

    # =========================================================================
    # FINAL CALENDAR STATE
    # =========================================================================
    log(f"\n{'='*80}")
    log("FINAL CALENDAR STATE")
    log(f"{'='*80}")
    cal = get_calendar()
    log(f"Total appointments: {len(cal)}")
    log(format_calendar(cal))

    # =========================================================================
    # SUMMARY
    # =========================================================================
    log(f"\n{'='*80}")
    log("TEST SUMMARY")
    log(f"{'='*80}")
    log("""
Expected behaviors tested:
  1. Priority Override: Boss (Alice) should override Friend (Bob) lunch at 12pm
  2. Multi-Hop Cascade: Sarah moves 2→3pm, Dad fills freed 2pm slot
  3. Equal Priority Conflict: Dad can't override Sarah at 3pm, gets alternative
  4. Reschedule Into Conflict: Bob moving lunch to 3pm should detect Sarah's conflict
  5. Blackout Date: Dec 24 2030 should be rejected (hard blackout)
  6. Buffer Awareness: Meeting at 1pm after 12pm meeting tests 15-min buffer
  7. Activity-Type: Lunch during lunch break should be allowed
""")

    # Write results
    output_path = Path(__file__).parent / "test_results.txt"
    output_path.write_text("\n".join(RESULTS))
    print(f"\nResults written to: {output_path}")


if __name__ == "__main__":
    main()
