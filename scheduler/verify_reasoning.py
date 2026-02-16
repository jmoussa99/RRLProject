"""
Verify Reasoning and Learning.
"""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from scheduler.app import _state
from scheduler.env.contacts import Contact

def verify():
    print("Initializing state...")
    state = _state()
    
    # 1. Test Priority Logic
    print("\n--- Testing Priority Logic ---")
    
    # Create Boss
    boss = state.contact_store.get_contact_by_name("Alice_Boss")
    if not boss:
        boss = state.contact_store.add_contact("Alice_Boss", "Boss", "Formal", "Strict.")
        
    # Create Friend
    friend = state.contact_store.get_contact_by_name("Bob_Friend")
    if not friend:
        friend = state.contact_store.add_contact("Bob_Friend", "Friend", "Casual", "Flexible.")
        
    engine = state.reasoning_engine
    
    # Evaluate Boss Request
    p_boss = engine.evaluate_priority(boss, "Need a sync ASAP")
    print(f"Boss Priority: {p_boss}")
    if "Critical" not in p_boss and "High" not in p_boss:
        print("FAILURE: Boss should be High/Critical")
    
    # Evaluate Friend Request
    p_friend = engine.evaluate_priority(friend, "Wanna grab coffee?")
    print(f"Friend Priority: {p_friend}")
    if "Low" not in p_friend and "Medium" not in p_friend:
         print("FAILURE: Friend should be Low/Medium")
         
    # 2. Test Dynamic Learning & Contextual Reasoning
    print("\n--- Testing Dynamic Learning & Contextual Reasoning ---")
    
    # Simulate extraction (this logic is in Orchestrator, but we test the store update here)
    msg = "I prefer coffee over tea."
    boss.add_memory(msg, "interaction")
    state.contact_store._save()
    
    # Reload and check
    state.contact_store._load()
    boss_reloaded = state.contact_store.get_contact_by_name("Alice_Boss")
    print(f"Memory Stream for Boss: {len(boss_reloaded.memory_stream)} items")
    
    # Test Priority with Memory Context
    # We can't easily Mock LLM here without complex setup, but we can verify the method runs without error
    # and returns a string. The actual 'reasoning' depends on the real LLM or fallback.
    try:
        p_boss_dynamic = engine.evaluate_priority(boss_reloaded, "Let's meet for coffee.")
        print(f"Boss Priority (Contextual): {p_boss_dynamic}")
    except Exception as e:
        print(f"FAILURE: Priority evaluation crashed: {e}")

if __name__ == "__main__":
    verify()
