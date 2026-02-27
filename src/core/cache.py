"""
Redis-based caching system with TTL and distributed locking.
Uses Upstash Redis (REST API) or standard Redis as fallback.
"""

import json
import hashlib
from typing import Optional, List, Dict, Any
from datetime import datetime

# Try Upstash Redis first (cloud hosted)
try:
    from upstash_redis import Redis as UpstashRedis
    HAS_UPSTASH = True
except ImportError:
    HAS_UPSTASH = False

# Try standard Redis as fallback
try:
    import redis.asyncio as redis
    HAS_REDIS = True
except ImportError:
    HAS_REDIS = False

from src.config import settings
from src.models.schemas import ScrapedProduct, Retailer


class CacheManager:
    """
    Manages caching of search results and products using Redis.
    
    Features:
    - Query result caching with TTL (time to live)
    - Product-level deduplication to avoid re-scraping
    - Distributed locks to prevent concurrent scraping of same query
    - In-memory fallback if Redis is unavailable
    """
    
    def __init__(self):
        self.ttl = settings.cache_ttl
        self.redis = None
        self._memory_cache = {}
        self._init_redis()
        
    def _init_redis(self):
        """
        Initialize Redis connection based on configuration.
        Supports Upstash Redis for cloud deployment.
        Falls back to in-memory cache if Redis unavailable.
        """
        redis_url = settings.redis_url
        
        # Check if using Upstash Redis (cloud service)
        if "upstash.io" in redis_url and HAS_UPSTASH:
            try:
                token = settings.redis_token
                
                if not token:
                    print("REDIS_TOKEN not set, using in-memory cache")
                    return
                
                # Initialize Upstash Redis client with URL and token
                self.redis = UpstashRedis(url=redis_url, token=token)
                print("Connected to Upstash Redis")
                
            except Exception as e:
                print(f"Upstash connection failed: {e}")
                self.redis = None
        else:
            print("No Upstash URL detected, using in-memory cache")
    
    def _generate_query_key(self, query: str, retailer: Retailer, zip_code: str) -> str:
        """
        Generate unique cache key for a search query.
        Uses MD5 hash to create consistent short key.
        Format: search:{retailer}:{hash}
        """
        normalized = f"{query.lower().strip()}:{retailer.value}:{zip_code}"
        hash_value = hashlib.md5(normalized.encode()).hexdigest()
        return f"search:{retailer.value}:{hash_value}"
    
    def _generate_product_key(self, retailer: Retailer, product_url: str) -> str:
        """
        Generate cache key for individual product.
        Uses URL hash for deduplication.
        Format: product:{retailer}:{hash}
        """
        hash_value = hashlib.md5(product_url.encode()).hexdigest()
        return f"product:{retailer.value}:{hash_value}"
    
    def _generate_lock_key(self, query: str, retailer: Retailer, zip_code: str) -> str:
        """
        Generate distributed lock key.
        Prevents multiple processes from scraping same query simultaneously.
        Format: lock:{retailer}:{hash}
        """
        normalized = f"{query.lower().strip()}:{retailer.value}:{zip_code}"
        hash_value = hashlib.md5(normalized.encode()).hexdigest()
        return f"lock:{retailer.value}:{hash_value}"
    
    async def get_cached_search(self, query: str, retailer: Retailer, 
                                zip_code: str) -> Optional[List[Dict]]:
        """
        Retrieve cached search results if they exist and are not expired.
        Returns None if cache miss or expired.
        """
        key = self._generate_query_key(query, retailer, zip_code)
        
        try:
            if self.redis:
                # Use Upstash Redis to get cached data
                cached = self.redis.get(key)
            else:
                # Use in-memory fallback cache
                entry = self._memory_cache.get(key)
                if entry and entry['expires'] > datetime.utcnow().timestamp():
                    cached = entry['data']
                else:
                    cached = None
            
            if cached:
                # Handle both string and dict returns from Redis
                if isinstance(cached, str):
                    data = json.loads(cached)
                elif isinstance(cached, dict):
                    data = cached
                else:
                    data = cached
                print(f"Cache HIT for '{query}' at {retailer.value}")
                return data
        except Exception as e:
            print(f"Cache get error: {e}")
        
        return None
    
    async def cache_search_results(self, query: str, retailer: Retailer, 
                                   zip_code: str, products: List[ScrapedProduct],
                                   ttl: Optional[int] = None):
        """
        Cache search results with expiration time.
        Converts Pydantic models to dictionaries for JSON serialization.
        """
        key = self._generate_query_key(query, retailer, zip_code)
        ttl = ttl or self.ttl
        
        # Convert products to dictionaries for storage
        data = []
        for p in products:
            p_dict = p.model_dump()
            p_dict['scraped_at'] = p.scraped_at.isoformat()
            data.append(p_dict)
        
        try:
            if self.redis:
                # Store with expiration using setex (set with expiry)
                self.redis.setex(key, ttl, json.dumps(data))
            else:
                # Store in memory with expiration timestamp
                self._memory_cache[key] = {
                    'data': data,
                    'expires': datetime.utcnow().timestamp() + ttl
                }
            print(f"Cached {len(products)} products for '{query}' (TTL: {ttl}s)")
        except Exception as e:
            print(f"Cache set error: {e}")
    
    async def is_product_cached(self, retailer: Retailer, product_url: str) -> bool:
        """
        Check if individual product was recently scraped.
        Used to avoid re-processing same product in different queries.
        """
        key = self._generate_product_key(retailer, product_url)
        try:
            if self.redis:
                exists = self.redis.exists(key)
                return bool(exists)
            else:
                entry = self._memory_cache.get(key)
                return entry and entry['expires'] > datetime.utcnow().timestamp()
        except Exception:
            return False
    
    async def cache_product(self, retailer: Retailer, product_url: str, 
                           data: Dict[str, Any], ttl: Optional[int] = None):
        """
        Cache individual product data.
        Used for product-level deduplication.
        """
        key = self._generate_product_key(retailer, product_url)
        try:
            if self.redis:
                self.redis.setex(key, ttl or self.ttl, json.dumps(data))
            else:
                self._memory_cache[key] = {
                    'data': data,
                    'expires': datetime.utcnow().timestamp() + (ttl or self.ttl)
                }
        except Exception:
            # Silently continue if caching fails
            pass
    
    # Distributed Locking Methods
    
    async def acquire_scrape_lock(self, query: str, retailer: Retailer, 
                                  zip_code: str, expire_seconds: int = 300) -> bool:
        """
        Acquire distributed lock to prevent concurrent scraping.
        Returns True if lock acquired, False if another process is scraping.
        
        Lock expires automatically after expire_seconds (default 5 minutes)
        to prevent deadlocks if process crashes.
        """
        key = self._generate_lock_key(query, retailer, zip_code)
        
        try:
            if self.redis:
                # Check if lock exists first
                existing = self.redis.get(key)
                if existing:
                    acquired = False
                else:
                    # Create lock with expiration
                    self.redis.setex(key, expire_seconds, "1")
                    acquired = True
            else:
                # In-memory lock implementation
                if key in self._memory_cache:
                    lock_data = self._memory_cache[key]
                    if lock_data['expires'] > datetime.utcnow().timestamp():
                        acquired = False
                    else:
                        acquired = True
                else:
                    acquired = True
                
                if acquired:
                    self._memory_cache[key] = {
                        'data': '1',
                        'expires': datetime.utcnow().timestamp() + expire_seconds
                    }
            
            if acquired:
                print(f"Acquired lock for '{query}' at {retailer.value}")
            else:
                print(f"Lock exists for '{query}' at {retailer.value}, waiting...")
                
            return acquired
        except Exception as e:
            print(f"Lock acquire error: {e}")
            return False
    
    async def release_scrape_lock(self, query: str, retailer: Retailer, zip_code: str):
        """
        Release distributed lock when scraping is complete.
        Other processes can now scrape this query.
        """
        key = self._generate_lock_key(query, retailer, zip_code)
        try:
            if self.redis:
                self.redis.delete(key)
            else:
                self._memory_cache.pop(key, None)
            print(f"Released lock for '{query}' at {retailer.value}")
        except Exception:
            pass
    
    async def wait_for_lock_release(self, query: str, retailer: Retailer, 
                                    zip_code: str, max_wait: int = 60) -> bool:
        """
        Wait for another process to finish scraping same query.
        Polls every second up to max_wait seconds.
        Returns True if lock released, False if timeout.
        """
        key = self._generate_lock_key(query, retailer, zip_code)
        
        for _ in range(max_wait):
            try:
                if self.redis:
                    exists = self.redis.exists(key)
                else:
                    lock_data = self._memory_cache.get(key)
                    exists = lock_data and lock_data['expires'] > datetime.utcnow().timestamp()
                
                if not exists:
                    return True
            except Exception:
                pass
            # Wait 1 second before checking again
            import asyncio
            await asyncio.sleep(1)
        
        return False
    
    # Rate Limiting Helpers
    
    async def increment_request_count(self, retailer: str) -> int:
        """
        Increment request counter for rate limiting.
        Uses minute-level granularity to track requests per minute.
        """
        key = f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
        try:
            if self.redis:
                count = self.redis.incr(key)
                if count == 1:
                    # Set expiration on first increment
                    self.redis.expire(key, 60)
                return count
            else:
                # In-memory rate tracking
                entry = self._memory_cache.get(key, {'count': 0, 'expires': 0})
                if entry['expires'] < datetime.utcnow().timestamp():
                    entry = {'count': 0, 'expires': datetime.utcnow().timestamp() + 60}
                entry['count'] += 1
                self._memory_cache[key] = entry
                return entry['count']
        except Exception:
            return 0
    
    async def get_request_count(self, retailer: str) -> int:
        """
        Get current request count for rate limiting decisions.
        """
        key = f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
        try:
            if self.redis:
                count = self.redis.get(key)
                return int(count) if count else 0
            else:
                entry = self._memory_cache.get(key, {'count': 0})
                return entry['count']
        except Exception:
            return 0
    
    async def close(self):
        """
        Close Redis connection.
        Upstash Redis does not require explicit close.
        """
        pass


import asyncio