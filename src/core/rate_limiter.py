"""
Rate limiting and concurrency control per retailer.
Prevents overloading retailer websites and getting blocked.
"""

import asyncio
from datetime import datetime
import redis.asyncio as redis

from src.config import settings


class RetailerRateLimiter:
    """
    Manages concurrent scraping slots and rate limits per retailer.
    
    Features:
    - Max concurrent scrapes per retailer (e.g., 3 at a time)
    - Requests per minute limit (e.g., 10 req/min)
    - Distributed across multiple processes via Redis
    """
    
    def __init__(self):
        self.redis = redis.from_url(settings.redis_url, decode_responses=True)
        self.max_concurrent = settings.max_concurrent
        self.requests_per_minute = settings.req_per_min
        
    def _get_slot_key(self, retailer: str) -> str:
        """Redis key for tracking concurrent slots."""
        return f"slots:{retailer}"
    
    def _get_rate_key(self, retailer: str) -> str:
        """Redis key for tracking requests per minute."""
        return f"rate:{retailer}:{datetime.utcnow().strftime('%Y%m%d%H%M')}"
    
    async def acquire_slot(self, retailer: str) -> bool:
        """
        Try to acquire a concurrent scraping slot.
        
        Returns:
            True if slot acquired, False if at max capacity
        """
        slot_key = self._get_slot_key(retailer)
        
        # Increment slot count
        current = await self.redis.incr(slot_key)
        
        if current == 1:
            # First slot taken, set expiry for cleanup
            await self.redis.expire(slot_key, 300)  # 5 min safety expiry
        
        if current > self.max_concurrent:
            # Over limit, release the slot we just took
            await self.redis.decr(slot_key)
            return False
        
        print(f"Acquired slot {current}/{self.max_concurrent} for {retailer}")
        return True
    
    async def release_slot(self, retailer: str):
        """Release a scraping slot."""
        slot_key = self._get_slot_key(retailer)
        await self.redis.decr(slot_key)
        print(f"Released slot for {retailer}")
    
    async def wait_for_slot(self, retailer: str, max_wait_seconds: int = 60):
        """
        Wait until a slot becomes available.
        
        Raises:
            TimeoutError if no slot available within max_wait_seconds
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
        Check if within rate limit (requests per minute).
        
        Returns:
            True if request allowed, False if rate limited
        """
        rate_key = self._get_rate_key(retailer)
        current = await self.redis.incr(rate_key)
        
        if current == 1:
            # First request this minute, set 60s expiry
            await self.redis.expire(rate_key, 60)
        
        return current <= self.requests_per_minute
    
    async def acquire_slot_with_rate_limit(self, retailer: str, 
                                           max_wait_seconds: int = 60):
        """
        Acquire both slot and rate limit permission.
        
        This is the main method to call before scraping.
        """
        start_time = datetime.utcnow()
        
        while (datetime.utcnow() - start_time).seconds < max_wait_seconds:
            # Check both slot and rate limit
            slot_acquired = await self.acquire_slot(retailer)
            
            if slot_acquired:
                if await self.check_rate_limit(retailer):
                    return True  # Both acquired
                else:
                    # Rate limited, release slot and wait
                    await self.release_slot(retailer)
                    print(f"Rate limited on {retailer}, waiting...")
                    await asyncio.sleep(6)  # Wait ~10% of minute
            else:
                # No slot available, wait
                await asyncio.sleep(1)
        
        raise TimeoutError(f"Could not acquire resources for {retailer}")
    
    async def get_current_load(self, retailer: str) -> dict:
        """Get current load statistics for monitoring."""
        slot_key = self._get_slot_key(retailer)
        rate_key = self._get_rate_key(retailer)
        
        slots_used = await self.redis.get(slot_key) or 0
        requests_this_minute = await self.redis.get(rate_key) or 0
        
        return {
            "retailer": retailer,
            "concurrent_slots_used": int(slots_used),
            "max_concurrent": self.max_concurrent,
            "requests_this_minute": int(requests_this_minute),
            "max_requests_per_minute": self.requests_per_minute,
        }
    
    async def close(self):
        """Close Redis connection."""
        await self.redis.close()