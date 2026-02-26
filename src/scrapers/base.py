"""
Abstract base class for all retail scrapers.
Defines the interface and common functionality.
"""

from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any
from playwright.async_api import Browser, Page, BrowserContext
import re
from decimal import Decimal

from src.models.schemas import ScrapedProduct, Retailer
from src.core.anti_bot import AntiBotManager


class BaseScraper(ABC):
    """
    Abstract base class for retail scrapers.
    
    Usage:
        async with WalmartScraper(browser, anti_bot) as scraper:
            await scraper.set_location("90210")
            products = await scraper.search("tide pods", max_pages=2)
    """
    
    # Class attributes to override in subclasses
    BASE_URL: str = ""
    RETAILER: Retailer = None
    SEARCH_URL_TEMPLATE: str = ""
    
    def __init__(self, browser: Browser, anti_bot: AntiBotManager):
        self.browser = browser
        self.anti_bot = anti_bot
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.price_scope = "localized"  # Will be set to "non_localized" if location fails
        
    async def __aenter__(self):
        """Async context manager entry."""
        self.context = await self.anti_bot.create_stealth_context(self.browser)
        self.page = await self.context.new_page()
        await self.anti_bot.apply_stealth_to_page(self.page)
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        if self.context:
            await self.context.close()
    
    @abstractmethod
    async def set_location(self, zip_code: str) -> bool:
        """
        Set store location using ZIP code.
        
        Args:
            zip_code: 5-digit ZIP code
            
        Returns:
            True if location set successfully, False otherwise
        """
        pass
    
    @abstractmethod
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """
        Execute product search.
        
        Args:
            query: Search term (e.g., "tide pods")
            max_pages: Maximum pages to scrape (1-5)
            
        Returns:
            List of ScrapedProduct objects
        """
        pass
    
    @abstractmethod
    async def _extract_products_from_page(self) -> List[ScrapedProduct]:
        """Extract products from current page."""
        pass
    
    # ==========================================
    # COMMON UTILITY METHODS
    # ==========================================
    
    async def safe_goto(self, url: str, wait_until: str = "domcontentloaded", 
                        timeout: int = 30000) -> bool:
        """
        Navigate to URL with retry logic and anti-bot delays.
        
        Args:
            url: URL to navigate to
            wait_until: When to consider page loaded
            timeout: Maximum time to wait in ms
            
        Returns:
            True if successful, False otherwise
        """
        for attempt in range(3):
            try:
                # Human-like delay before navigation
                await self.anti_bot.human_like_delay(1000, 3000)
                
                response = await self.page.goto(
                    url, 
                    wait_until=wait_until,
                    timeout=timeout
                )
                
                # Simulate human behavior
                await self.anti_bot.simulate_human_interaction(self.page)
                
                if response and response.status < 400:
                    return True
                    
                print(f"⚠️  HTTP {response.status if response else 'no response'}, retrying...")
                
            except Exception as e:
                print(f"⚠️  Navigation error (attempt {attempt + 1}/3): {e}")
                if attempt == 2:
                    return False
                # Exponential backoff
                await asyncio.sleep(2 ** attempt)
        
        return False
    
    def normalize_price(self, price_text: Optional[str]) -> Optional[Decimal]:
        """
        Extract numeric price from text like '$12.99' or 'Now $10.00'.
        
        Args:
            price_text: Raw price text from website
            
        Returns:
            Decimal price or None if not found
        """
        if not price_text:
            return None
        
        # Remove commas, look for $XX.XX pattern
        cleaned = price_text.replace(',', '')
        match = re.search(r'\$?(\d+\.\d{2})', cleaned)
        
        if match:
            try:
                return Decimal(match.group(1))
            except:
                return None
        return None
    
    def extract_unit_price(self, text: Optional[str]) -> Optional[str]:
        """Extract unit price string like '$0.15/oz'."""
        if not text:
            return None
        
        # Look for patterns like $0.15/oz, $1.23/lb, etc.
        match = re.search(r'\$\d+\.\d{2}/[a-zA-Z]+', text)
        if match:
            return match.group(0)
        return None
    
    def extract_brand(self, product_name: str) -> Optional[str]:
        """
        Extract brand from product name.
        Usually the first word if it's capitalized.
        """
        if not product_name:
            return None
        
        words = product_name.split()
        if not words:
            return None
        
        first_word = words[0]
        
        # Common brand indicators
        if first_word.isupper() and len(first_word) > 1:
            return first_word
        elif first_word[0].isupper() and len(first_word) > 2:
            # Check if it's likely a brand (not "The", "A", etc.)
            common_words = {'the', 'a', 'an', 'and', 'or', 'but'}
            if first_word.lower() not in common_words:
                return first_word
        
        return None
    
    def normalize_size(self, size_text: Optional[str]) -> Optional[Dict[str, Any]]:
        """
        Parse size text into structured data.
        
        Examples:
            "31 ct" -> {"value": 31, "unit": "ct"}
            "64 fl oz" -> {"value": 64, "unit": "fl oz"}
            "2.5 lb" -> {"value": 2.5, "unit": "lb"}
        """
        if not size_text:
            return None
        
        # Pattern: number followed by unit
        match = re.match(r'([\d\.]+)\s*([a-zA-Z\s]+)', size_text.strip())
        if match:
            try:
                value = float(match.group(1))
                unit = match.group(2).strip().lower()
                return {"value": value, "unit": unit}
            except:
                pass
        
        return None


import asyncio