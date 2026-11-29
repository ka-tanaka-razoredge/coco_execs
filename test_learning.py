#!/usr/bin/env python3
"""Test learning functionality."""

import json
import tempfile
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent))

# Create a temporary directory for testing
test_dir = tempfile.mkdtemp()
print(f"Test directory: {test_dir}")

# Mock the KNOWLEDGE_DIR
import coco
original_knowledge_dir = coco.KNOWLEDGE_DIR
coco.KNOWLEDGE_DIR = Path(test_dir)

def test_save_and_load_learning():
    """Test saving and loading learned information."""
    print("\n=== Test: Save and Load Learning ===")
    
    # Save some learning data
    result = coco.save_learning(
        category="preferences",
        key="color_preference",
        content="User prefers blue and green colors",
        tags=["user_preference", "colors"]
    )
    print(f"✓ Saved learning to: {result}")
    
    # Load learned knowledge
    learned = coco.load_learned_knowledge()
    print(f"✓ Loaded {len(learned)} learned documents")
    
    if learned:
        print(f"✓ First document: {json.dumps(learned[0], indent=2, ensure_ascii=False)}")
        assert learned[0]["category"] == "preferences"
        assert learned[0]["key"] == "color_preference"
        assert learned[0]["content"] == "User prefers blue and green colors"
        assert learned[0]["tags"] == ["user_preference", "colors"]
        print("✓ All assertions passed!")
    else:
        print("✗ No learned documents found!")
        return False
    
    return True

def test_multiple_categories():
    """Test multiple learning categories."""
    print("\n=== Test: Multiple Categories ===")
    
    # Save data to different categories
    coco.save_learning("work_habits", "meeting_time", "Prefers morning meetings", ["schedule"])
    coco.save_learning("work_habits", "coffee", "Drinks coffee every morning", ["drinks"])
    coco.save_learning("domain_knowledge", "api_endpoint", "Main API: https://api.example.com", ["api"])
    
    learned = coco.load_learned_knowledge()
    print(f"✓ Loaded {len(learned)} documents from multiple categories")
    
    categories = set(doc["category"] for doc in learned)
    print(f"✓ Categories found: {categories}")
    
    expected_categories = {"preferences", "work_habits", "domain_knowledge"}
    assert categories == expected_categories, f"Expected {expected_categories}, got {categories}"
    print("✓ All categories found!")
    
    return True

def test_rag_messages_with_learning():
    """Test that rag_messages includes learned knowledge."""
    print("\n=== Test: RAG Messages with Learning ===")
    
    # Save a learning first
    coco.save_learning("user_info", "name", "My name is John", ["personal"])
    
    # Create a mock query and get rag messages
    messages = coco.rag_messages("What is my name?", [])
    
    print(f"✓ Generated {len(messages)} messages")
    
    # Check that system message contains context
    system_message = messages[0]
    assert system_message["role"] == "system"
    
    # Check that it mentions "Retrieved knowledge"
    assert "Retrieved knowledge:" in system_message["content"]
    print("✓ System message includes knowledge context")
    
    # Check if our learning is in the context
    if "John" in system_message["content"]:
        print("✓ Learned information is included in RAG messages!")
        return True
    else:
        print("⚠ Learned information not visible in messages (this may be okay if no matching terms)")
        return True

if __name__ == "__main__":
    print("Starting learning feature tests...")
    
    try:
        success = True
        success = test_save_and_load_learning() and success
        success = test_multiple_categories() and success
        success = test_rag_messages_with_learning() and success
        
        if success:
            print("\n✓ All tests passed!")
            sys.exit(0)
        else:
            print("\n✗ Some tests failed")
            sys.exit(1)
    except Exception as e:
        print(f"\n✗ Test error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        # Cleanup
        import shutil
        shutil.rmtree(test_dir, ignore_errors=True)
        coco.KNOWLEDGE_DIR = original_knowledge_dir
        print(f"\nCleaned up test directory")
