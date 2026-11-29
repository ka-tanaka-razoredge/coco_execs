# tools/web_search.py
"""
Web Search Tool - DuckDuckGo
Simple web search using DuckDuckGo (no API key required).

Google Custom Search API was deprecated for new projects as of 2026-01-20,
so we use DuckDuckGo as the primary search engine.
"""
import logging
from typing import Dict, List, Any
from duckduckgo_search import DDGS

logger = logging.getLogger(__name__)


class WebSearch:
    """Simple web search using DuckDuckGo."""
    
    # Timeout for search (seconds)
    TIMEOUT = 10
    
    def search(self, query: str, max_results: int = 5) -> List[Dict[str, Any]]:
        """
        Search using DuckDuckGo.
        
        Args:
            query: Search query string
            max_results: Maximum number of results to return (default: 5)
            
        Returns:
            List of search results with title, href, and body
        """
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=max_results))
                
                formatted_results = [
                    {
                        "title": r.get("title"),
                        "href": r.get("href"),
                        "body": r.get("body")
                    }
                    for r in results
                ]
                
                logger.info(f"DuckDuckGo search succeeded for query: {query} ({len(formatted_results)} results)")
                return formatted_results
                
        except Exception as e:
            logger.error(f"DuckDuckGo search failed: {str(e)}")
            return []


def web_search(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """
    Standalone function for web search.
    
    Args:
        query: Search query string
        max_results: Maximum number of results to return
        
    Returns:
        List of search results
    """
    searcher = WebSearch()
    return searcher.search(query, max_results)


def search_web(query: str, max_results: int = 5) -> Dict[str, Any]:
    """
    Alias function for web search (maintains compatibility with coco.py).
    
    Args:
        query: Search query string
        max_results: Maximum number of results to return
        
    Returns:
        Dictionary with 'results' key containing list of search results
    """
    results = web_search(query, max_results)
    return {"results": results}
