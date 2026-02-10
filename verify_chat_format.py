
import asyncio
from datetime import date
from scheduler.app import load_chat_history_from_mem, respond_to_message, _state
from scheduler.env.memory import MemoryStore
from scheduler.env.contacts import ContactStore, Contact

async def test_chat():
    print("Initializing state...")
    state = _state()
    
    # Setup dummy contact
    if not state.contact_store.get_contact_by_name("TestUser"):
        state.contact_store.add_contact("TestUser", "Friend", "Casual", "None")
        
    # Test loading history (should be empty first)
    history = load_chat_history_from_mem("TestUser")
    print(f"Initial history type: {type(history)}")
    if history:
        print(f"Sample item keys: {history[0].keys()}")
    
    # Test respond_to_message
    # We mock the agent run to avoid actual Azure calls if possible, or just let it fail/mock it.
    # Actually, respond_to_message calls create_scheduler_agent which tries to use Azure credentials.
    # For this format test, we might hit credential errors if not logged in, but we want to check the *input/output format* logic.
    
    # We can inspect the function signature/logic by just calling it if we mock the agent.
    # But simpler: let's just check if load_chat_history_from_mem returns the right format interactions exists.
    
    state.memory_store.log_interaction("TestUser", "Hello", "respond", "Hi there")
    history_after = load_chat_history_from_mem("TestUser")
    print(f"History after log: {history_after}")
    
    assert isinstance(history_after, list)
    assert len(history_after) == 2 # user + assistant
    assert "role" in history_after[0]
    assert "content" in history_after[0]
    assert history_after[0]["role"] == "user"
    assert history_after[1]["role"] == "assistant"
    
    print("Verification passed!")

if __name__ == "__main__":
    asyncio.run(test_chat())
