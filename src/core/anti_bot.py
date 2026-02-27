"""
Anti-bot detection evasion system.
Uses stealth techniques to avoid being blocked by retailer websites.
"""

import random
import asyncio
from typing import Optional, Dict, Any, List
from playwright.async_api import Browser, BrowserContext, Page

# Try different stealth imports with fallback
try:
    from playwright_stealth import stealth_async
except ImportError:
    try:
        from playwright_stealth.stealth import stealth_async
    except ImportError:
        async def stealth_async(page):
            # Fallback function if playwright_stealth is not installed
            pass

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
        """
        Build proxy configuration for Oxylabs or other providers.
        Returns empty list if proxy is not configured.
        """
        if not settings.use_proxy or not settings.oxylabs_user:
            return []
            
        return [{
            "server": "http://pr.oxylabs.io:7777 ",
            "username": settings.oxylabs_user,
            "password": settings.oxylabs_pass,
        }]
    
    def get_random_viewport(self) -> Dict[str, int]:
        """
        Randomize viewport to mimic different devices.
        Common desktop resolutions to appear as normal user.
        """
        viewports = [
            {"width": 1920, "height": 1080},
            {"width": 1366, "height": 768},
            {"width": 1440, "height": 900},
            {"width": 1536, "height": 864},
            {"width": 1280, "height": 720},
        ]
        return random.choice(viewports)
    
    def get_random_user_agent(self) -> str:
        """
        Get random realistic user agent.
        Uses common Chrome on Windows patterns (most common real user setup).
        """
        user_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) Gecko/20100101 Firefox/120.0",
        ]
        return random.choice(user_agents)
    
    async def create_stealth_context(self, browser: Browser) -> BrowserContext:
        """
        Create a browser context with advanced stealth configurations.
        This includes viewport, user agent, geolocation, and JavaScript overrides.
        """
        viewport = self.get_random_viewport()
        user_agent = self.get_random_user_agent()
        
        # Configure browser context with stealth options
        context_options = {
            "viewport": viewport,
            "user_agent": user_agent,
            "locale": "en-US",
            "timezone_id": "America/Chicago",  # Central time for Oklahoma
            "geolocation": {"latitude": 35.2226, "longitude": -97.4395},  # Norman, OK coordinates
            "permissions": ["geolocation"],
            "color_scheme": "light",
            "java_script_enabled": True,
            "has_touch": False,
            "is_mobile": False,
            "device_scale_factor": 1,
        }
        
        # Add proxy configuration if available
        if self.proxy_pool:
            proxy = random.choice(self.proxy_pool)
            context_options["proxy"] = proxy
            print(f"Using proxy: {proxy['server']}")
            
        # Create the browser context
        context = await browser.new_context(**context_options)
        
        # Inject JavaScript to hide automation signatures
        await context.add_init_script("""
            // Hide webdriver property that indicates automation
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            
            // Fake browser plugins to appear as real browser
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    {name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer'},
                    {name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai'},
                    {name: 'Native Client', filename: 'internal-nacl-plugin'}
                ]
            });
            
            // Fake MIME types that real browsers have
            Object.defineProperty(navigator, 'mimeTypes', {
                get: () => [
                    {type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format'},
                    {type: 'application/x-google-chrome-pdf', suffixes: 'pdf', description: 'Portable Document Format'}
                ]
            });
            
            // Set realistic language preferences
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
            
            // Add Chrome runtime properties expected by websites
            window.chrome = {
                runtime: {
                    OnInstalledReason: {CHROME_UPDATE: "chrome_update", INSTALL: "install", SHARED_MODULE_UPDATE: "shared_module_update", UPDATE: "update"},
                    OnRestartRequiredReason: {APP_UPDATE: "app_update", OS_UPDATE: "os_update", PERIODIC: "periodic"},
                    PlatformArch: {ARM: "arm", ARM64: "arm64", MIPS: "mips", MIPS64: "mips64", MIPS64EL: "mips64el", MIPSEL: "mipsel", X86_32: "x86-32", X86_64: "x86-64"},
                    PlatformNaclArch: {ARM: "arm", MIPS: "mips", MIPS64: "mips64", MIPS64EL: "mips64el", MIPSEL: "mipsel", MIPSEL64: "mipsel64", X86_32: "x86-32", X86_64: "x86-64"},
                    PlatformOs: {ANDROID: "android", CROS: "cros", LINUX: "linux", MAC: "mac", OPENBSD: "openbsd", WIN: "win"},
                    RequestUpdateCheckStatus: {NO_UPDATE: "no_update", THROTTLED: "throttled", UPDATE_AVAILABLE: "update_available"}
                }
            };
            
            // Override permissions API to prevent detection
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications' ?
                    Promise.resolve({ state: Notification.permission }) :
                    originalQuery(parameters)
            );
            
            // Remove webdriver property from prototype
            delete navigator.__proto__.webdriver;
            
            // Add notification support if missing
            if (!('Notification' in window)) {
                window.Notification = {
                    permission: 'default',
                    requestPermission: () => Promise.resolve('default')
                };
            }
        """)
        
        return context
    
    async def apply_stealth_to_page(self, page: Page):
        """
        Apply additional stealth techniques to individual page.
        Includes HTTP headers and playwright_stealth integration.
        """
        try:
            await stealth_async(page)
        except Exception:
            # Continue if stealth_async fails
            pass
        
        # Set realistic HTTP headers
        await page.set_extra_http_headers({
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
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
    
    async def human_like_delay(self, min_ms: int = 1000, max_ms: int = 3000):
        """
        Random delay to mimic human thinking and reading time.
        Converts milliseconds to seconds for asyncio.sleep.
        """
        delay = random.randint(min_ms, max_ms)
        await asyncio.sleep(delay / 1000)
    
    async def simulate_human_interaction(self, page: Page):
        """
        Simulate realistic mouse movements and scrolling patterns.
        Moves mouse randomly and scrolls like a human would.
        """
        try:
            # Perform random mouse movements across the page
            for _ in range(random.randint(3, 6)):
                x = random.randint(100, 800)
                y = random.randint(100, 600)
                await page.mouse.move(x, y, steps=random.randint(10, 20))
                await self.human_like_delay(200, 600)
            
            # Scroll down a random amount
            scroll_amount = random.randint(300, 800)
            await page.mouse.wheel(0, scroll_amount)
            await self.human_like_delay(800, 1500)
            
            # Occasionally scroll back up slightly (common user behavior)
            if random.random() > 0.3:
                await page.mouse.wheel(0, -random.randint(100, 400))
                await self.human_like_delay(500, 1000)
                
        except Exception:
            # Silently continue if simulation fails
            pass
    
    async def random_click_delay(self):
        """
        Random delay before clicking an element.
        Simulates human reaction time.
        """
        await self.human_like_delay(400, 1000)
    
    async def type_like_human(self, element, text: str):
        """
        Type text with variable speed to mimic human typing.
        Occasionally pauses between characters.
        """
        for char in text:
            await element.type(char, delay=random.randint(50, 150))
            # Random chance to pause mid-typing (like human thinking)
            if random.random() > 0.85:
                await asyncio.sleep(random.uniform(0.1, 0.3))