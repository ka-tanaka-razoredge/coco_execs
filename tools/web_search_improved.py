# tools/web_search_improved.py
"""
Improved Web Search with multiple search engine support.
Supports DuckDuckGo, Google Custom Search, and Bing Search APIs.
"""
import os
import logging
from typing import Optional, Dict, List, Any
from duckduckgo_search import DDGS
import requests

logger = logging.getLogger(__name__)

class MultiEngineWebSearch:
    """Multi-engine web search with fallback support."""
    
    # Search engine configurations
    GOOGLE_CSE_ID = os.environ.get("GOOGLE_CSE_ID")
    GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY")
    BING_API_KEY = os.environ.get("BING_API_KEY")
    
    # Timeout for each search engine (seconds)
    TIMEOUT = 10
    
    # Result quality score weights
    ENGINE_WEIGHTS = {
        "google": 1.0,
        "bing": 0.95,
        "duckduckgo": 0.85,
    }
    
    def __init__(self):
        self.available_engines = self._detect_available_engines()
    
    def _detect_available_engines(self) -> List[str]:
        """Detect which search engines are available based on API keys."""
        engines = []
        
        # DuckDuckGo is always available (no API key needed)
        engines.append("duckduckgo")
        
        # Check for Google Custom Search
        if self.GOOGLE_CSE_ID and self.GOOGLE_API_KEY:
            engines.append("google")
        
        # Check for Bing Search
        if self.BING_API_KEY:
            engines.append("bing")
        
        logger.info(f"Available search engines: {engines}")
        return engines
    
    def _search_duckduckgo(self, query: str, max_results: int = 5) -> Dict[str, Any]:
        """Search using DuckDuckGo."""
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=max_results))
                return {
                    "engine": "duckduckgo",
                    "success": True,
                    "results": [
                        {
                            "title": r.get("title"),
                            "href": r.get("href"),
                            "body": r.get("body")
                        }
                        for r in results
                    ],
                    "count": len(results)
                }
        except Exception as e:
            logger.warning(f"DuckDuckGo search failed: {str(e)}")
            return {
                "engine": "duckduckgo",
                "success": False,
                "error": str(e),
                "results": []
            }
    
    def _search_google(self, query: str, max_results: int = 5) -> Dict[str, Any]:
        """Search using Google Custom Search."""
        if not self.GOOGLE_CSE_ID or not self.GOOGLE_API_KEY:
            return {
                "engine": "google",
                "success": False,
                "error": "Google Custom Search not configured",
                "results": []
            }
        
        try:
            url = "https://www.googleapis.com/customsearch/v1"
            params = {
                "q": query,
                "cx": self.GOOGLE_CSE_ID,
                "key": self.GOOGLE_API_KEY,
                "num": max_results
            }
            response = requests.get(url, params=params, timeout=self.TIMEOUT)
            response.raise_for_status()
            data = response.json()
            
            results = []
            for item in data.get("items", []):
                results.append({
                    "title": item.get("title"),
                    "href": item.get("link"),
                    "body": item.get("snippet")
                })
            
            return {
                "engine": "google",
                "success": True,
                "results": results,
                "count": len(results)
            }
        except Exception as e:
            logger.warning(f"Google search failed: {str(e)}")
            return {
                "engine": "google",
                "success": False,
                "error": str(e),
                "results": []
            }
    
    def _search_bing(self, query: str, max_results: int = 5) -> Dict[str, Any]:
        """Search using Bing Search API."""
        if not self.BING_API_KEY:
            return {
                "engine": "bing",
                "success": False,
                "error": "Bing Search API key not configured",
                "results": []
            }
        
        try:
            url = "https://api.bing.microsoft.com/v7.0/search"
            headers = {"Ocp-Apim-Subscription-Key": self.BING_API_KEY}
            params = {
                "q": query,
                "count": max_results,
                "mkt": "en-US"
            }
            response = requests.get(url, headers=headers, params=params, timeout=self.TIMEOUT)
            response.raise_for_status()
            data = response.json()
            
            results = []
            for item in data.get("webPages", {}).get("value", []):
                results.append({
                    "title": item.get("name"),
                    "href": item.get("url"),
                    "body": item.get("snippet")
                })
            
            return {
                "engine": "bing",
                "success": True,
                "results": results,
                "count": len(results)
            }
        except Exception as e:
            logger.warning(f"Bing search failed: {str(e)}")
            return {
                "engine": "bing",
                "success": False,
                "error": str(e),
                "results": []
            }
    
    def _deduplicate_results(self, all_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Deduplicate results based on URL."""
        seen_urls = set()
        deduplicated = []
        
        for result in all_results:
            url = result.get("href", "").lower()
            if url and url not in seen_urls:
                seen_urls.add(url)
                deduplicated.append(result)
        
        return deduplicated
    
    def _rank_results(self, engine_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Rank results by engine reliability and position."""
        ranked = []
        
        for engine_result in engine_results:
            engine = engine_result["engine"]
            weight = self.ENGINE_WEIGHTS.get(engine, 0.5)
            
            for idx, result in enumerate(engine_result.get("results", [])):
                # Score = engine weight / (1 + position) to prefer top results
                score = weight / (1 + idx)
                ranked.append({
                    **result,
                    "_score": score,
                    "_engine": engine
                })
        
        # Sort by score (descending)
        ranked.sort(key=lambda x: x["_score"], reverse=True)
        
        # Remove scoring metadata
        return [
            {k: v for k, v in result.items() if not k.startswith("_")}
            for result in ranked
        ]
    
    def search(self, query: str, max_results: int = 5, engines: Optional[List[str]] = None) -> Dict[str, Any]:
        """
        Search across multiple engines with fallback.
        
        Args:
            query: Search query string
            max_results: Maximum results per engine
            engines: Specific engines to use (defaults to all available)
        
        Returns:
            Dictionary with merged results and metadata
        """
        if not engines:
            engines = self.available_engines
        
        engine_results = []
        
        # Try each engine in order
        for engine in engines:
            if engine not in self.available_engines:
                logger.warning(f"Engine {engine} not available, skipping")
                continue
            
            if engine == "google":
                result = self._search_google(query, max_results)
            elif engine == "bing":
                result = self._search_bing(query, max_results)
            elif engine == "duckduckgo":
                result = self._search_duckduckgo(query, max_results)
            else:
                logger.warning(f"Unknown engine: {engine}")
                continue
            
            if result["success"]:
                engine_results.append(result)
            else:
                logger.warning(f"Search from {engine} failed: {result.get('error')}")
        
        # If all searches failed, return error
        if not engine_results:
            return {
                "results": [],
                "error": "All search engines failed",
                "engines_tried": engines
            }
        
        # Collect all results from successful engines
        all_results = []
        for engine_result in engine_results:
            all_results.extend(engine_result["results"])
        
        # Deduplicate and rank
        deduplicated = self._deduplicate_results(all_results)
        ranked = self._rank_results(engine_results)
        
        # Limit to requested number of results
        final_results = ranked[:max_results]
        
        return {
            "results": final_results,
            "count": len(final_results),
            "total_from_engines": len(all_results),
            "engines_used": [r["engine"] for r in engine_results],
            "engines_tried": engines
        }


# Global instance
_search_engine = None

def get_search_engine() -> MultiEngineWebSearch:
    """Get or create the global search engine instance."""
    global _search_engine
    if _search_engine is None:
        _search_engine = MultiEngineWebSearch()
    return _search_engine


def search_web(query: str, max_results: int = 5) -> Dict[str, Any]:
    """
    Search the web using multiple search engines.
    
    This function provides backward compatibility with the original search_web API
    while supporting multiple search engines.
    """
    engine = get_search_engine()
    result = engine.search(query, max_results)
    
    if "error" in result:
        return {"error": result["error"]}
    
    return {"results": result["results"]}
