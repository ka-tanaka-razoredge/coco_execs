# tools/test_web_search_improved.py
"""
Test suite for improved web search with multiple engines.
"""
import unittest
from unittest.mock import patch, MagicMock
from web_search_improved import MultiEngineWebSearch, search_web


class TestMultiEngineWebSearch(unittest.TestCase):
    """Test cases for MultiEngineWebSearch."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.searcher = MultiEngineWebSearch()
    
    def test_duckduckgo_search(self):
        """Test DuckDuckGo search functionality."""
        result = self.searcher._search_duckduckgo("Python programming", max_results=3)
        
        self.assertTrue(result["success"])
        self.assertEqual(result["engine"], "duckduckgo")
        self.assertLessEqual(len(result["results"]), 3)
        
        # Check result structure
        for item in result["results"]:
            self.assertIn("title", item)
            self.assertIn("href", item)
            self.assertIn("body", item)
    
    def test_duckduckgo_search_error_handling(self):
        """Test DuckDuckGo search error handling."""
        with patch('web_search_improved.DDGS') as mock_ddgs:
            mock_ddgs.side_effect = Exception("Network error")
            
            result = self.searcher._search_duckduckgo("test query")
            
            self.assertFalse(result["success"])
            self.assertEqual(result["engine"], "duckduckgo")
            self.assertIn("error", result)
    
    def test_deduplication(self):
        """Test result deduplication."""
        results = [
            {"title": "Result 1", "href": "http://example.com/1", "body": "Body 1"},
            {"title": "Result 2", "href": "http://example.com/2", "body": "Body 2"},
            {"title": "Result 1 Duplicate", "href": "http://example.com/1", "body": "Different body"},
            {"title": "Result 3", "href": "HTTP://EXAMPLE.COM/3", "body": "Body 3"},  # Case-insensitive
        ]
        
        deduplicated = self.searcher._deduplicate_results(results)
        
        self.assertEqual(len(deduplicated), 3)
        urls = [r["href"].lower() for r in deduplicated]
        self.assertEqual(len(urls), len(set(urls)))  # All unique
    
    def test_result_ranking(self):
        """Test result ranking by engine weight."""
        engine_results = [
            {
                "engine": "google",
                "results": [
                    {"title": "Google Result 1", "href": "http://google.com/1", "body": "Body 1"},
                    {"title": "Google Result 2", "href": "http://google.com/2", "body": "Body 2"},
                ]
            },
            {
                "engine": "duckduckgo",
                "results": [
                    {"title": "DDG Result 1", "href": "http://ddg.com/1", "body": "Body 1"},
                ]
            }
        ]
        
        ranked = self.searcher._rank_results(engine_results)
        
        self.assertEqual(len(ranked), 3)
        # Google results should be ranked higher than DDG
        self.assertTrue(ranked[0]["href"].startswith("http://google.com"))
    
    def test_search_with_no_engines(self):
        """Test search when all engines fail."""
        with patch.object(self.searcher, '_search_duckduckgo') as mock_ddg:
            mock_ddg.return_value = {
                "engine": "duckduckgo",
                "success": False,
                "error": "Network error",
                "results": []
            }
            
            result = self.searcher.search("test query", engines=["duckduckgo"])
            
            self.assertIn("error", result)
            self.assertIn("All search engines failed", result["error"])
    
    def test_search_backward_compatibility(self):
        """Test backward compatibility of search_web function."""
        result = search_web("Python", max_results=3)
        
        self.assertIn("results", result)
        self.assertIsInstance(result["results"], list)
        self.assertLessEqual(len(result["results"]), 3)
        
        # Check result structure
        for item in result["results"]:
            self.assertIn("title", item)
            self.assertIn("href", item)
            self.assertIn("body", item)


class TestMultiEngineIntegration(unittest.TestCase):
    """Integration tests for multi-engine search."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.searcher = MultiEngineWebSearch()
    
    def test_available_engines_detection(self):
        """Test that available engines are detected correctly."""
        # DuckDuckGo should always be available
        self.assertIn("duckduckgo", self.searcher.available_engines)
    
    def test_search_query_handling(self):
        """Test various search query formats."""
        test_queries = [
            "simple query",
            "multi word search query",
            "特殊文字を含む日本語クエリ",
            "query with numbers 2024",
        ]
        
        for query in test_queries:
            result = self.searcher.search(query, max_results=1)
            # At least one engine should work
            self.assertTrue(
                len(result.get("results", [])) > 0 or "error" in result
            )


if __name__ == "__main__":
    unittest.main()
