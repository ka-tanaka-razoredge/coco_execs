#!/usr/bin/env python3
"""Quick test of web search functionality."""
import sys
sys.path.insert(0, '.')

from tools.web_search import search_web, get_search_engine

def test_basic_import():
    """Test that imports work."""
    print("✓ Imports successful")

def test_engine_detection():
    """Test engine detection."""
    engine = get_search_engine()
    print(f"✓ Available engines: {engine.available_engines}")
    assert "duckduckgo" in engine.available_engines, "DuckDuckGo should always be available"

def test_basic_search():
    """Test basic search functionality."""
    print("Testing search_web() with simple query...")
    try:
        result = search_web("Python 2024", max_results=2)
        
        if "error" in result:
            print(f"⚠ Search returned error: {result['error']}")
            return False
        
        results = result.get("results", [])
        print(f"✓ Search successful, got {len(results)} results")
        
        for idx, r in enumerate(results, 1):
            print(f"  {idx}. {r.get('title', 'N/A')[:60]}...")
            print(f"     URL: {r.get('href', 'N/A')}")
        
        return True
    except Exception as e:
        print(f"✗ Search failed with exception: {e}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    print("=" * 60)
    print("Coco Web Search - Functionality Test")
    print("=" * 60)
    
    test_basic_import()
    test_engine_detection()
    success = test_basic_search()
    
    print("=" * 60)
    if success:
        print("✓ All tests passed!")
        sys.exit(0)
    else:
        print("✗ Some tests failed")
        sys.exit(1)
