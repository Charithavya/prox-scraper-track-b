"""
Redis-based caching system with TTL and distributed locking.
Prevents redundant scraping and handles concurrent requests.
"""

import json
import hashlib
from typing import Optional, List, Dict, Any
from datetime import datetime
import redis.asyncio as redis

from src.config import settings
from src.models.schemas import ScrapedProduct, Retailer


class CacheManager:
    """
    Manages caching of search results and products using Redis.
    Features:
    - Query result caching with TTL
    - Product-level deduplication
    - Distributed locks for concurrent scraping prevention
    """
    
    def __init__(self):
        self.redis = redis.from_url(settings.redis_url, decode_responses=True)
        self.ttl = settings.cache_ttl  # Default TTL from config
        
    def _generate_query_key(self, query: str, retailer: Retailer, zip_code: str) -> str:
        """Generate unique cache key for a search query."""
        normalized = f"{query.lower().strip()}:{retailer.value}:{zip_code}"
        hash_value = hashlib.md5(normalized.encode()).hexdigest()
        return f"search:{retailer.value}:{hash_value}"
    
    def _generate_product_key(self, retailer: Retailer, product_url: str) -> str:
        """Generate cache key for individual product."""
        hash_value = hashlib.md5(product_url.encode()).hexdigest()
        return f"product:{retailer.value}:{hash_value}"
    
    def _generate_lock_key(self, query: str, retailer: Retailer, zip_code: str) -> str:
        """Generate distributed lock key."""
        normalized = f"{query.lower().strip()}:{retailer.value}:{zip_code}"
        hash_value = hashlib.md5(normalized.encode()).hexdigest()
        return f"lock:{retailer.value}:{hash_value}"
    
    async def get_cached_search(self, query: str, retailer: Retailer, 
                                zip_code: str) -> Optional[List[Dict]]:
        """
        Retrieve cached search results if they exist and haven't expired.
        
        Returns:
            List of product dicts if cache hit, None if cache miss
        """
        key = self._generate_query_key(query, retailer, zip_code)
        cached = await self.redis.get(key)
        
        if cached:
            try:
                data = json.loads(cached)
                print(f"Cache HIT for '{query}' at {retailer.value}")
                return data
            except json.JSONDecodeError:
                # Corrupted cache, delete it
                await self.redis.delete(key)
        
        return None
    
    async def cache_search_results(self, query: str, retailer: Retailer, 
                                   zip_code: str, products: List[ScrapedProduct],
                                   ttl: Optional[int] = None):
        """
        Cache search results with TTL (Time To Live).
        
        Args:
            ttl: Seconds to keep cache (default: from settings)
        """
        key = self._generate_query_key(query, retailer, zip_code)
        ttl = ttl or self.ttl
        
        # Convert products to dicts for JSON serialization
        data = []
        for p in products:
            p_dict = p.model_dump()
            # Convert datetime to string for JSON
            p_dict['scraped_at'] = p.scraped_at.isoformat()
            data.append(p_dict)
        
        await self.redis.setex(key, ttl, json.dumps(data))
        print(f"💾 Cached {len(products)} products for '{query}' (TTL: {ttl}s)")
    
    async def is_product_cached(self, retailer: Retailer, product_url: str) -> bool:
        """Check if individual product was recently scraped."""
        key = self._generate_product_key(retailer, product_url)
        exists = await self.redis.exists(key)
        return bool(exists)
    
    async def cache_product(self, retailer: Retailer, product_url: str, 
                           data: Dict[str, Any], ttl: Optional[int] = None):
        """Cache individual product data."""
        key = self._generate_product_key(retailer, product_url)
        await self.redis.setex(key, ttl or self.ttl, json.dumps(data))
    
    # ==========================================
    # DISTRIBUTED LOCKING (Critical for scale)
    # ==========================================
    
    async def acquire_scrape_lock(self, query: str, retailer: Retailer, 
                                  zip_code: str, expire_seconds: int = 300) -> bool:
        """
        Acquire distributed lock to prevent duplicate simultaneous scraping.
        
        When 100 users search "tide pods" at once, only the first gets the lock.
        Others wait and use the cached result.
        
        Args:
            expire_seconds: Lock auto-expires after this time (safety)
            
        Returns:
            True if lock acquired, False if another process holds it
        """
        key = self._generate_lock_key(query, retailer, zip_code)
        
        # NX = Only set if not exists, EX = Set expiry
        acquired = await self.redis.set(key, "1", nx=True, ex=expire_seconds)
        
        if acquired:
            print(f"Acquired lock for '{query}' at {retailer.value}")
        else:
            print(f"Lock exists for '{query}' at {retailer.value}, waiting...")
            
        return acquired
    
    async def release_scrape_lock(self, query: str, retailer: Retailer, zip_code: str):
        """Release distributed lock after scraping completes."""
        key = self._generate_lock_key(query, retailer, zip_code)
        await self.redis.delete(key)
        print(f"Released lock for '{query}' at {retailer.value}")
    
    async def wait_for_lock_release(self, query: str, retailer: Retailer, 
                                    zip_code: str, max_wait: int = 60) -> bool:
        """
        Wait for another process to finish scraping and release lock.
        
        Polls every 1 second until lock is released or timeout.
        
        Returns:
            True if lock released, False if timeout
        """
        key = self._generate_lock_key(query, retailer, zip_code)
        
        for _ in range(max_wait):
            exists = await self.redis.exists(key)
            if not exists:
                return True  # Lock released
            await asyncio.sleep(1)
        
        return False  # Timeout
    
    # ==========================================
    # RATE LIMITING HELPERS
    # ==========================================
    
    async def increment_request_count(self, retailer: str) -> int:
        """Increment and return request count for rate limiting."""
        key = f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
        count = await self.redis.incr(key)
        
        if count == 1:
            # First request this minute, set expiry
            await self.redis.expire(key, 60)
            
        return count
    
    async def get_request_count(self, retailer: str) -> int:
        """Get current request count for this minute."""
        key = f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
        count = await self.redis.get(key)
        return int(count) if count else 0
    
    async def close(self):
        """Close Redis connection."""
        await self.redis.close()


# Import asyncio here to avoid circular import issues
import asyncio