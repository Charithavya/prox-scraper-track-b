"""
Rate limiting and concurrency control per retailer.
Prevents overwhelming retailer websites with too many requests.
"""

import asyncio
from datetime import datetime

# Try Upstash Redis first for cloud deployment
try:
    from upstash_redis import Redis as UpstashRedis
    HAS_UPSTASH = True
except ImportError:
    HAS_UPSTASH = False

# Fallback to standard Redis
try:
    import redis.asyncio as redis
    HAS_REDIS = True
except ImportError:
    HAS_REDIS = False

from src.config import settings


class RetailerRateLimiter:
    """
    Manages concurrent scraping slots and rate limits per retailer.
    
    Two-level protection:
    1. Slot-based: Limits concurrent scrapes per retailer (default 3)
    2. Rate-based: Limits requests per minute per retailer (default 10)
    
    This prevents getting blocked and reduces proxy costs.
    """
    
    def __init__(self):
        self.max_concurrent = settings.max_concurrent
        self.requests_per_minute = settings.req_per_min
        self.redis = None
        self._memory_slots = {}  # In-memory slot tracking
        self._memory_rates = {}  # In-memory rate tracking
        self._init_redis()
    
    def _init_redis(self):
        """
        Initialize Redis connection for distributed rate limiting.
        Falls back to in-memory if Redis unavailable.
        """
        redis_url = settings.redis_url
        
        if "upstash.io" in redis_url and HAS_UPSTASH:
            try:
                token = settings.redis_token
                if token:
                    self.redis = UpstashRedis(url=redis_url, token=token)
            except Exception as e:
                print(f"Rate limiter Redis init failed: {e}")
                self.redis = None
        else:
            self.redis = None
    
    def _get_slot_key(self, retailer: str) -> str:
        """Generate Redis key for tracking concurrent slots."""
        return f"slots:{retailer}"
    
    def _get_rate_key(self, retailer: str) -> str:
        """Generate Redis key for tracking requests per minute."""
        return f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
    
    async def acquire_slot(self, retailer: str) -> bool:
        """
        Try to acquire a concurrent scraping slot.
        Returns True if slot available, False if at capacity.
        
        Uses atomic increment to handle race conditions across processes.
        """
        try:
            if self.redis:
                slot_key = self._get_slot_key(retailer)
                current = self.redis.incr(slot_key)
                
                # Set expiration on first slot to auto-cleanup
                if current == 1:
                    self.redis.expire(slot_key, 300)  # 5 minute expiry
                
                # Check if over limit
                if current > self.max_concurrent:
                    self.redis.decr(slot_key)  # Roll back
                    return False
                
                print(f"Acquired slot {current}/{self.max_concurrent} for {retailer}")
                return True
            else:
                # In-memory fallback for single-process mode
                current = self._memory_slots.get(retailer, 0)
                if current >= self.max_concurrent:
                    return False
                self._memory_slots[retailer] = current + 1
                print(f"Acquired slot {current + 1}/{self.max_concurrent} for {retailer}")
                return True
        except Exception as e:
            print(f"Slot acquire error: {e}")
            # Fail open to prevent blocking scraper
            return True
    
    async def release_slot(self, retailer: str):
        """
        Release a scraping slot when done.
        Allows other processes to scrape this retailer.
        """
        try:
            if self.redis:
                slot_key = self._get_slot_key(retailer)
                self.redis.decr(slot_key)
            else:
                self._memory_slots[retailer] = max(0, self._memory_slots.get(retailer, 1) - 1)
            print(f"Released slot for {retailer}")
        except Exception:
            # Silently continue if release fails
            pass
    
    async def wait_for_slot(self, retailer: str, max_wait_seconds: int = 60):
        """
        Wait until a slot becomes available.
        Polls every second up to max_wait_seconds.
        Raises TimeoutError if wait exceeds limit.
        """
        start_time = datetime.utcnow()
        
        while (datetime.utcnow() - start_time).seconds < max_wait_seconds:
            if await self.acquire_slot(retailer):
                return True
            print(f"Waiting for slot on {retailer}...")
            await asyncio.sleep(1)
        
        raise TimeoutError(f"Could not acquire slot for {retailer} within {max_wait_seconds}s")
    
    async def check_rate_limit(self, retailer: str) -> bool:
        """
        Check if within requests per minute limit.
        Returns True if allowed to make request, False if rate limited.
        
        Resets every minute automatically via Redis expiration.
        """
        try:
            if self.redis:
                rate_key = self._get_rate_key(retailer)
                current = self.redis.incr(rate_key)
                
                # Set expiration on first request of the minute
                if current == 1:
                    self.redis.expire(rate_key, 60)
                
                return current <= self.requests_per_minute
            else:
                # In-memory rate tracking
                key = f"{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
                current = self._memory_rates.get(key, 0) + 1
                self._memory_rates[key] = current
                return current <= self.requests_per_minute
        except Exception:
            # Fail open if rate check fails
            return True
    
    async def acquire_slot_with_rate_limit(self, retailer: str, max_wait_seconds: int = 60):
        """
        Combined acquisition of both slot and rate limit permission.
        Waits until both conditions are satisfied.
        
        This is the main method used by the scraper before starting work.
        """
        start_time = datetime.utcnow()
        
        while (datetime.utcnow() - start_time).seconds < max_wait_seconds:
            # Try to get a slot first
            if await self.acquire_slot(retailer):
                # Then check rate limit
                if await self.check_rate_limit(retailer):
                    return True
                else:
                    # Rate limited, release slot and wait
                    await self.release_slot(retailer)
                    print(f"Rate limited on {retailer}, waiting...")
                    await asyncio.sleep(6)  # Wait 6 seconds before retry
            else:
                # No slot available, wait briefly
                await asyncio.sleep(1)
        
        raise TimeoutError(f"Could not acquire resources for {retailer}")
    
    async def close(self):
        """
        Cleanup resources.
        Upstash Redis does not require explicit close.
        """
        pass