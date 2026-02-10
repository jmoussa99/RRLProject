
import asyncio
from datetime import date
from scheduler.app import load_chat_history_from_mem, respond_to_message, _state
from scheduler.env.contacts import Contact

async def test_chat_gradio6():
    print("Initializing state...")
    state = _state()
    
    # Setup dummy contact
    if not state.contact_store.get_contact_by_name("TestUserGradio6"):
        state.contact_store.add_contact("TestUserGradio6", "Friend", "Casual", "None")
        
    state.memory_store.log_interaction("TestUserGradio6", "Hello", "respond", "Hi there")
    
    history = load_chat_history_from_mem("TestUserGradio6")
    print(f"History: {history}")
    
    assert isinstance(history, list)
    assert len(history) > 0
    assert isinstance(history[0], dict)
    assert "role" in history[0]
    assert "content" in history[0]
    assert history[0]["role"] == "user"
    assert history[0]["content"] == "Hello"
    
    print("Verification passed! Format is [{'role': 'user', 'content': ...}, ...]")

if __name__ == "__main__":
    asyncio.run(test_chat_gradio6())
