
import asyncio
from datetime import date
from scheduler.app import load_chat_history_from_mem, respond_to_message, _state
from scheduler.env.contacts import Contact

async def test_chat_tuples():
    print("Initializing state...")
    state = _state()
    
    # Setup dummy contact
    if not state.contact_store.get_contact_by_name("TestUserTuple"):
        state.contact_store.add_contact("TestUserTuple", "Friend", "Casual", "None")
        
    state.memory_store.log_interaction("TestUserTuple", "Hello", "respond", "Hi there")
    
    history = load_chat_history_from_mem("TestUserTuple")
    print(f"History: {history}")
    
    assert isinstance(history, list)
    assert len(history) > 0
    assert isinstance(history[0], list) or isinstance(history[0], tuple)
    assert len(history[0]) == 2
    assert history[0][0] == "Hello" # User message
    assert history[0][1] == "Hi there" # Bot message
    
    print("Verification passed! Format is [[user, bot], ...]")

if __name__ == "__main__":
    asyncio.run(test_chat_tuples())
