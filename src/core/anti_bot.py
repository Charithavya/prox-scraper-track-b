"""
Anti-bot detection evasion system.
Uses stealth techniques to avoid being blocked by retailer websites.
"""

import random
import asyncio
from typing import Optional, Dict, Any, List
from playwright.async_api import Browser, BrowserContext, Page
from playwright_stealth import stealth_async
from fake_useragent import UserAgent

from src.config import settings


class AntiBotManager:
    """
    Manages browser stealth configuration and human-like behavior.
    Goal: Avoid detection by Walmart, Ralphs anti-bot systems.
    """
    
    def __init__(self):
        self.ua = UserAgent()
        self.proxy_pool = self._build_proxy_pool()
        
    def _build_proxy_pool(self) -> List[Dict[str, str]]:
        """Build proxy configuration for Oxylabs or other providers."""
        if not settings.use_proxy or not settings.oxylabs_user:
            return []
            
        # Oxylabs residential proxy configuration
        return [{
            "server": "http://pr.oxylabs.io:7777",
            "username": settings.oxylabs_user,
            "password": settings.oxylabs_pass,
        }]
    
    def get_random_viewport(self) -> Dict[str, int]:
        """Randomize viewport to mimic different devices."""
        viewports = [
            {"width": 1920, "height": 1080},  # Desktop Full HD
            {"width": 1366, "height": 768},   # Laptop
            {"width": 1440, "height": 900},   # MacBook
            {"width": 1536, "height": 864},   # Windows common
            {"width": 1280, "height": 720},   # Small laptop
        ]
        return random.choice(viewports)
    
    def get_random_user_agent(self) -> str:
        """Get random realistic user agent."""
        try:
            return self.ua.random
        except Exception:
            # Fallback if fake-useragent fails
            return (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
    
    async def create_stealth_context(self, browser: Browser) -> BrowserContext:
        """
        Create a browser context with stealth configurations.
        This makes Playwright look like a real Chrome browser.
        """
        viewport = self.get_random_viewport()
        user_agent = self.get_random_user_agent()
        
        # Base context options
        context_options = {
            "viewport": viewport,
            "user_agent": user_agent,
            "locale": "en-US",
            "timezone_id": "America/Los_Angeles",
            "geolocation": {"latitude": 34.0522, "longitude": -118.2437},  # LA default
            "permissions": ["geolocation"],
            "color_scheme": "light",
            "java_script_enabled": True,
        }
        
        # Add proxy if configured
        if self.proxy_pool:
            proxy = random.choice(self.proxy_pool)
            context_options["proxy"] = proxy
            print(f"🌐 Using proxy: {proxy['server']}")
            
        # Create context
        context = await browser.new_context(**context_options)
        
        # Inject stealth scripts to hide automation indicators
        await context.add_init_script("""
            // Hide webdriver property
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            
            // Fake plugins
            Object.defineProperty(navigator, 'plugins', {
                get: () => [1, 2, 3, 4, 5]
            });
            
            // Fake mimeTypes
            Object.defineProperty(navigator, 'mimeTypes', {
                get: () => [{type: 'application/pdf'}, {type: 'text/plain'}]
            });
            
            // Add chrome runtime
            window.chrome = { runtime: {} };
            
            // Override permissions query
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications' ?
                    Promise.resolve({ state: Notification.permission }) :
                    originalQuery(parameters)
            );
        """)
        
        return context
    
    async def apply_stealth_to_page(self, page: Page):
        """Apply additional stealth techniques to page."""
        await stealth_async(page)
        
        # Set realistic headers
        await page.set_extra_http_headers({
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Cache-Control": "max-age=0",
        })
    
    async def human_like_delay(self, min_ms: int = 500, max_ms: int = 2000):
        """Random delay to mimic human thinking/reading time."""
        delay = random.randint(min_ms, max_ms)
        await asyncio.sleep(delay / 1000)
    
    async def simulate_human_interaction(self, page: Page):
        """
        Simulate realistic mouse movements and scrolling.
        This is critical for avoiding bot detection.
        """
        try:
            # Random mouse movements
            for _ in range(random.randint(2, 5)):
                x = random.randint(100, 800)
                y = random.randint(100, 600)
                await page.mouse.move(x, y, steps=random.randint(5, 15))
                await self.human_like_delay(200, 800)
            
            # Random scroll down
            scroll_amount = random.randint(300, 800)
            await page.mouse.wheel(0, scroll_amount)
            await self.human_like_delay(500, 1500)
            
            # Sometimes scroll back up a bit (human behavior)
            if random.random() > 0.5:
                await page.mouse.wheel(0, -random.randint(100, 300))
                await self.human_like_delay(300, 800)
                
        except Exception:
            pass  # Non-critical, continue if fails
    
    async def random_click_delay(self):
        """Delay before clicking (simulating decision time)."""
        await self.human_like_delay(300, 800)
    
    async def type_like_human(self, element, text: str):
        """Type text with variable speed like a human."""
        for char in text:
            await element.type(char, delay=random.randint(50, 150))
            # Occasional pause (thinking)
            if random.random() > 0.9:
                await asyncio.sleep(random.uniform(0.1, 0.3))