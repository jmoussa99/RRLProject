import asyncio
from datetime import date
from scheduler.app import _state
from scheduler.orchestrator import run_pipeline

async def test_reschedule():
    state = _state()
    sarah = state.contact_store.get_contact_by_name("Sarah")

    msg1 = "Meet tom at 11?"
    print(f"\n--- USER: {msg1} ---")
    reply1, trace1 = await run_pipeline(state, msg1, "Sarah", sarah, date(2026, 2, 22), [])
    print(f"\n--- REPLY 1 ---\n{reply1}")
    print(f"\n--- TRACE 1 ---\n{trace1}")
    
    # Simulate history
    history = [
        {"role": "user", "content": msg1},
        {"role": "assistant", "content": reply1}
    ]

    print("\n--- INTERMEDIATE CALENDAR ---")
    for app in state.calendar.list_all():
        print(app)

    msg2 = "No wait change it to 1130"
    print(f"\n--- USER: {msg2} ---")
    reply2, trace2 = await run_pipeline(state, msg2, "Sarah", sarah, date(2026, 2, 22), history)
    print(f"\n--- REPLY 2 ---\n{reply2}")
    print(f"\n--- TRACE 2 ---\n{trace2}")
    
if __name__ == "__main__":
    asyncio.run(test_reschedule())
