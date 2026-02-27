"""
Abstract base class for all retail scrapers.
Defines the interface and common functionality that all scrapers must implement.
"""

from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any
from playwright.async_api import Browser, Page, BrowserContext
import re
from decimal import Decimal
import asyncio

from src.models.schemas import ScrapedProduct, Retailer
from src.core.anti_bot import AntiBotManager


class BaseScraper(ABC):
    """
    Abstract base class for retail scrapers.
    
    All retailer-specific scrapers must inherit from this class
    and implement the abstract methods.
    
    Usage pattern:
        async with WalmartScraper(browser, anti_bot) as scraper:
            await scraper.set_location("90210")
            products = await scraper.search("tide pods", max_pages=2)
    """
    
    # Class attributes that must be overridden in subclasses
    BASE_URL: str = ""
    RETAILER: Retailer = None
    SEARCH_URL_TEMPLATE: str = ""
    
    def __init__(self, browser: Browser, anti_bot: AntiBotManager):
        self.browser = browser
        self.anti_bot = anti_bot
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.price_scope = "localized"  # Set to "non_localized" if location setting fails
        
    async def __aenter__(self):
        """Async context manager entry. Creates browser context and page."""
        self.context = await self.anti_bot.create_stealth_context(self.browser)
        self.page = await self.context.new_page()
        await self.anti_bot.apply_stealth_to_page(self.page)
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit. Closes browser context."""
        if self.context:
            await self.context.close()
    
    @abstractmethod
    async def set_location(self, zip_code: str) -> bool:
        """
        Set store location using ZIP code.
        
        Some retailers require location to show accurate pricing.
        If this fails, scraping continues with non_localized price scope.
        
        Args:
            zip_code: 5-digit ZIP code for store location
            
        Returns:
            True if location set successfully, False otherwise
        """
        pass
    
    @abstractmethod
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """
        Execute product search on the retailer website.
        
        Args:
            query: Search term (e.g., "tide pods", "milk")
            max_pages: Maximum pages to scrape (1-5)
            
        Returns:
            List of ScrapedProduct objects found
        """
        pass
    
    @abstractmethod
    async def _extract_products_from_page(self, tiles) -> List[ScrapedProduct]:
        """
        Extract products from the current page.
        
        Called by search method after navigating to search results.
        
        Args:
            tiles: List of page elements representing product tiles
            
        Returns:
            List of scraped products
        """
        pass
    
    # Common utility methods shared by all scrapers
    
    async def safe_goto(self, url: str, wait_until: str = "domcontentloaded", 
                        timeout: int = 30000) -> bool:
        """
        Navigate to URL with retry logic and anti-bot delays.
        
        Retries up to 3 times with exponential backoff.
        Adds human-like delays before and after navigation.
        
        Args:
            url: URL to navigate to
            wait_until: Page lifecycle event to wait for
            timeout: Maximum time to wait in milliseconds
            
        Returns:
            True if navigation successful, False otherwise
        """
        for attempt in range(3):
            try:
                # Add human-like delay before navigation
                await self.anti_bot.human_like_delay(1000, 3000)
                
                response = await self.page.goto(
                    url, 
                    wait_until=wait_until,
                    timeout=timeout
                )
                
                # Simulate human behavior after page load
                await self.anti_bot.simulate_human_interaction(self.page)
                
                if response and response.status < 400:
                    return True
                
                # Log HTTP error and retry
                status = response.status if response else 'no response'
                print(f"HTTP {status}, retrying...")
                
            except Exception as e:
                print(f"Navigation error (attempt {attempt + 1}/3): {e}")
                if attempt == 2:
                    return False
                # Exponential backoff: 1s, 2s, 4s
                await asyncio.sleep(2 ** attempt)
        
        return False
    
    def normalize_price(self, price_text: Optional[str]) -> Optional[Decimal]:
        """
        Extract numeric price from text like '$12.99' or 'Now $10.00'.
        
        Handles various formats:
        - $12.99
        - Now $10.00
        - $1,299.99
        
        Args:
            price_text: Raw price text from website
            
        Returns:
            Decimal price value or None if parsing fails
        """
        if not price_text:
            return None
        
        # Remove commas and extract dollar amount
        cleaned = price_text.replace(',', '')
        match = re.search(r'\$?(\d+\.\d{2})', cleaned)
        
        if match:
            try:
                return Decimal(match.group(1))
            except:
                return None
        return None
    
    def extract_unit_price(self, text: Optional[str]) -> Optional[str]:
        """
        Extract unit price string like '$0.15/oz' from text.
        
        Args:
            text: Text containing unit price information
            
        Returns:
            Unit price string or None if not found
        """
        if not text:
            return None
        
        # Pattern: dollar amount followed by slash and unit
        match = re.search(r'\$\d+\.\d{2}/[a-zA-Z]+', text)
        if match:
            return match.group(0)
        return None
    
    def extract_brand(self, product_name: str) -> Optional[str]:
        """
        Extract brand from product name.
        
        Usually the first word if capitalized and not a common word.
        
        Args:
            product_name: Full product name
            
        Returns:
            Brand name or None if cannot determine
        """
        if not product_name:
            return None
        
        words = product_name.split()
        if not words:
            return None
        
        first_word = words[0]
        
        # Check if first word is all uppercase (likely brand)
        if first_word.isupper() and len(first_word) > 1:
            return first_word
        
        # Check if capitalized and not common word
        if first_word[0].isupper() and len(first_word) > 2:
            common_words = {'the', 'a', 'an', 'and', 'or', 'but'}
            if first_word.lower() not in common_words:
                return first_word
        
        return None
    
    def normalize_size(self, size_text: Optional[str]) -> Optional[Dict[str, Any]]:
        """
        Parse size text into structured data with value and unit.
        
        Examples:
            "31 ct" -> {"value": 31, "unit": "ct"}
            "64 fl oz" -> {"value": 64, "unit": "fl oz"}
            "2.5 lb" -> {"value": 2.5, "unit": "lb"}
        
        Args:
            size_text: Raw size text from website
            
        Returns:
            Dictionary with value and unit, or None if parsing fails
        """
        if not size_text:
            return None
        
        # Pattern: number followed by unit text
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