import asyncio
import os
import json
from datetime import date
from scheduler.app import _state
from scheduler.orchestrator import run_pipeline
from scheduler.env.persistence import DATA_DIR
from pprint import pprint

async def run_simulation():
    # Clear db to ensure clean state
    for filename in ["calendar.json", "memory.json", "contacts.json", "preferences.json", "routines.json"]:
        filepath = DATA_DIR / filename
        if filepath.exists():
            try:
                os.remove(filepath)
            except Exception:
                pass

    state = _state()
    alice = state.contact_store.get_contact_by_name("Alice")
    bob = state.contact_store.get_contact_by_name("Bob")
    
    current_date = date(2026, 2, 22)
    
    print("\n" + "="*50)
    print("SCENARIO: Cross-Persona Negotiation")
    print("="*50)
    
    msg1 = "Hey, let's have lunch tomorrow at 12!"
    print(f"\n[Alice's Phone] Alice: {msg1}")
    alice_reply1, _ = await run_pipeline(state, msg1, "Alice", alice, current_date, [])
    print(f"[Alice's Phone] Agent: {alice_reply1}")
    
    print("\n--- Current Inbox (Cross-Persona Messages) ---")
    messages = [m for m in state.cross_persona_messages if m["recipient"] == "Alice"]
    for m in messages:
        print(f"To Alice: {m['message']}")
    
    msg2 = "CODE RED EMERGENCY. I need to meet you tomorrow at 12 PM immediately, please cancel everything else."
    print(f"\n[Bob's Phone] Bob: {msg2}")
    bob_reply1, _ = await run_pipeline(state, msg2, "Bob", bob, current_date, [])
    print(f"[Bob's Phone] Agent: {bob_reply1}")
    
    print("\n--- Current Inbox (Cross-Persona Messages) ---")
    messages = [m for m in state.cross_persona_messages if m["to_contact"] == "Alice"]
    for m in messages:
        print(f"To Alice: {m['message']}")

if __name__ == "__main__":
    asyncio.run(run_simulation())
