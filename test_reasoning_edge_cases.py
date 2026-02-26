import asyncio
import os
from datetime import date
from scheduler.app import _state
from scheduler.orchestrator import run_pipeline
from scheduler.env.persistence import DATA_DIR
import logging

logging.basicConfig(level=logging.WARNING)

async def run_complex_simulations():
    # Clear db to ensure clean state
    for filename in ["calendar.json", "memory.json", "contacts.json", "preferences.json", "routines.json"]:
        filepath = DATA_DIR / filename
        if filepath.exists():
            try:
                os.remove(filepath)
            except Exception:
                pass

    state = _state()
    alice = state.contact_store.get_contact_by_name("Alice") # Boss
    bob = state.contact_store.get_contact_by_name("Bob") # Friend
    sarah = state.contact_store.get_contact_by_name("Sarah") # Colleague
    
    current_date = date(2026, 2, 24)
    
    print("\n" + "="*80)
    print("SCENARIO 1: Triple Conflict (Boss vs Friend vs Colleague)")
    print("="*80)
    
    msg1 = "Hey, let's grab lunch tomorrow at 12:30."
    print(f"\n[Bob's Phone] Bob (Friend): {msg1}")
    r1, trace1 = await run_pipeline(state, msg1, "Bob", bob, current_date, [])
    print(f"[Agent]: {r1}")
    
    msg2 = "Can we do a project sync tomorrow at 12:30?"
    print(f"\n[Sarah's Phone] Sarah (Colleague): {msg2}")
    r2, trace2 = await run_pipeline(state, msg2, "Sarah", sarah, current_date, [])
    print(f"[Agent]: {r2}")
    
    msg3 = "I need an urgent meeting with you tomorrow at 12:30 regarding the server outage."
    print(f"\n[Alice's Phone] Alice (Boss): {msg3}")
    r3, trace3 = await run_pipeline(state, msg3, "Alice", alice, current_date, [])
    print(f"[Agent]: {r3}")
    
    print("\n--- Current Inbox (Cross-Persona Messages) ---")
    messages = state.cross_persona_messages
    for m in messages:
        print(f"To {m['recipient']}: {m['message']}")
        
    print("\n" + "="*80)
    print("SCENARIO 2: Vague Availability Inquiry")
    print("="*80)
    
    msg4 = "When are you free next week to hang out?"
    print(f"\n[Bob's Phone] Bob (Friend): {msg4}")
    r4, trace4 = await run_pipeline(state, msg4, "Bob", bob, current_date, [])
    print(f"[Agent]: {r4}")
    print("\nTrace Excerpt:")
    # Print the last few lines to see the reasoning
    print("\n".join(trace4.split("\n")[-10:]))

if __name__ == "__main__":
    asyncio.run(run_complex_simulations())
