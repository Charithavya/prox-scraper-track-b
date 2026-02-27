"""
Ralphs product search scraper.
Ralphs uses Kroger's platform, which has different selectors than Walmart.
"""

import re
import json
from typing import List, Optional
from playwright.async_api import TimeoutError as PlaywrightTimeout

from src.scrapers.base import BaseScraper
from src.models.schemas import ScrapedProduct, Retailer


class RalphsScraper(BaseScraper):
    """
    Scraper for Ralphs.com (Kroger family).
    
    Ralphs requires ZIP code for accurate pricing and store selection.
    The site structure differs from Walmart, requiring different selectors.
    """
    
    BASE_URL = "https://www.ralphs.com"
    RETAILER = Retailer.RALPHS
    SEARCH_URL_TEMPLATE = "https://www.ralphs.com/search?query={query}&page={page}"
    
    async def set_location(self, zip_code: str) -> bool:
        """
        Set Ralphs store location using ZIP code.
        
        Ralphs uses a store picker modal that requires:
        1. Navigate to store locator page
        2. Enter ZIP code
        3. Select closest store from results
        
        If location setting fails, continues with non_localized price scope.
        """
        try:
            print(f"Setting Ralphs location to {zip_code}...")
            
            # Navigate to store locator page
            await self.safe_goto(f"{self.BASE_URL}/stores")
            await self.anti_bot.human_like_delay(2000, 4000)
            
            # Find ZIP code input field
            zip_selectors = [
                'input[placeholder*="ZIP" i]',
                'input[placeholder*="zip" i]',
                'input[name*="zip" i]',
                'input[aria-label*="ZIP" i]',
            ]
            
            zip_input = None
            for selector in zip_selectors:
                zip_input = await self.page.query_selector(selector)
                if zip_input:
                    break
            
            if not zip_input:
                print("Could not find ZIP input field")
                self.price_scope = "non_localized"
                return False
            
            # Type ZIP code with human-like delays
            await self.anti_bot.type_like_human(zip_input, zip_code)
            await self.anti_bot.human_like_delay(500, 1000)
            
            # Click search button
            search_selectors = [
                'button:has-text("Search")',
                'button[type="submit"]',
                'button[aria-label*="search" i]',
            ]
            
            for selector in search_selectors:
                search_btn = await self.page.query_selector(selector)
                if search_btn:
                    await search_btn.click()
                    await self.anti_bot.human_like_delay(2000, 4000)
                    break
            
            # Select first store (closest to ZIP)
            store_selectors = [
                '[data-testid="store-select-btn"]',
                'button:has-text("Select store")',
                'button:has-text("Select this store")',
                '.store-card button',
            ]
            
            for selector in store_selectors:
                store_btn = await self.page.wait_for_selector(selector, timeout=5000)
                if store_btn:
                    await store_btn.click()
                    await self.anti_bot.human_like_delay(3000, 5000)
                    print(f"Store selected for {zip_code}")
                    return True
            
            print("Could not select store from results")
            self.price_scope = "non_localized"
            return False
            
        except Exception as e:
            print(f"Failed to set location: {e}")
            self.price_scope = "non_localized"
            return False
    
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """
        Search Ralphs for products across multiple pages.
        
        Iterates through pages until max_pages reached or no more results.
        """
        all_products = []
        
        for page_num in range(1, max_pages + 1):
            try:
                print(f"Searching Ralphs page {page_num} for '{query}'...")
                
                # Build search URL with URL-encoded query
                search_url = self.SEARCH_URL_TEMPLATE.format(
                    query=query.replace(' ', '%20'),
                    page=page_num
                )
                
                if not await self.safe_goto(search_url):
                    print(f"Failed to load page {page_num}")
                    break
                
                await self.anti_bot.human_like_delay(2000, 4000)
                
                # Wait for product grid to load
                product_selectors = [
                    '[data-testid="product-card"]',
                    '.ProductCard',
                    '.kds-Card-product',
                    '[data-testid="product-grid"] .product',
                ]
                
                products_found = False
                for selector in product_selectors:
                    try:
                        await self.page.wait_for_selector(selector, timeout=5000)
                        products_found = True
                        break
                    except PlaywrightTimeout:
                        continue
                
                if not products_found:
                    print(f"No products found on page {page_num}")
                    break
                
                # Extract products from current page
                page_products = await self._extract_products_from_page()
                all_products.extend(page_products)
                print(f"Found {len(page_products)} products on page {page_num}")
                
                # Check if there is a next page
                if page_num < max_pages:
                    has_next = await self._has_next_page()
                    if not has_next:
                        print("No more pages available")
                        break
                        
            except Exception as e:
                print(f"Error on page {page_num}: {e}")
                break
        
        print(f"Total products found: {len(all_products)}")
        return all_products
    
    async def _extract_products_from_page(self) -> List[ScrapedProduct]:
        """
        Extract all products from the current page.
        
        Tries multiple selectors to find product tiles on the page.
        """
        products = []
        
        # Try multiple selectors for product cards
        tile_selectors = [
            '[data-testid="product-card"]',
            '.ProductCard',
            '.kds-Card-product',
            '.product-item',
        ]
        
        tiles = []
        for selector in tile_selectors:
            tiles = await self.page.query_selector_all(selector)
            if tiles:
                break
        
        for tile in tiles:
            try:
                product = await self._extract_single_product(tile)
                if product:
                    products.append(product)
            except Exception:
                # Skip problematic products
                continue
        
        return products
    
    async def _extract_single_product(self, tile) -> Optional[ScrapedProduct]:
        """
        Extract data from a single product tile.
        
        Handles missing fields gracefully by using optional defaults.
        """
        try:
            # Extract product name
            name = await self._safe_get_text(tile, [
                '[data-testid="product-title"]',
                '.ProductTitle',
                'h3',
                'h4',
                '.product-title',
            ])
            
            if not name:
                return None
            
            # Extract product URL
            url = await self._safe_get_attribute(tile, 'a', 'href')
            if url:
                if url.startswith('/'):
                    url = f"{self.BASE_URL}{url}"
                elif not url.startswith('http'):
                    url = f"{self.BASE_URL}/{url}"
            
            # Extract product image
            image_url = await self._safe_get_attribute(tile, 'img', 'src')
            
            # Extract pricing information
            price_data = await self._extract_price_data(tile)
            
            # Extract size information
            size_raw = await self._safe_get_text(tile, [
                '[data-testid="product-size"]',
                '.ProductSize',
                '.size',
                '[data-testid="variant"]',
            ])
            
            product = ScrapedProduct(
                product_name=name.strip(),
                size_raw=size_raw,
                regular_price=price_data.get('regular'),
                sale_price=price_data.get('sale'),
                unit_price=price_data.get('unit'),
                product_url=url,
                image_url=image_url,
                retailer=Retailer.RALPHS,
                brand=self.extract_brand(name),
                normalized_size=self.normalize_size(size_raw) if size_raw else None,
            )
            
            return product
            
        except Exception:
            return None
    
    async def _extract_price_data(self, tile) -> dict:
        """
        Extract price information from product tile.
        
        Ralphs often shows both regular and sale prices.
        Also extracts unit price when available.
        """
        result = {}
        
        try:
            # Regular price (often shown with strikethrough or labeled "Reg")
            reg_selectors = [
                '[data-testid="regular-price"]',
                '.regular-price',
                '.kds-Price-original',
                '.price-regular',
                '[data-testid="price-regular"]',
            ]
            
            for selector in reg_selectors:
                el = await tile.query_selector(selector)
                if el:
                    text = await el.inner_text()
                    result['regular'] = self.normalize_price(text)
                    break
            
            # Current or sale price
            sale_selectors = [
                '[data-testid="sale-price"]',
                '.sale-price',
                '.kds-Price-current',
                '.price-sale',
                '[data-testid="price-sale"]',
                '.kds-Price',
            ]
            
            for selector in sale_selectors:
                el = await tile.query_selector(selector)
                if el:
                    text = await el.inner_text()
                    result['sale'] = self.normalize_price(text)
                    break
            
            # If no regular price but has sale price, use sale as regular
            if not result.get('regular') and result.get('sale'):
                result['regular'] = result['sale']
            
            # Unit price (e.g., "$0.15/oz")
            unit_selectors = [
                '[data-testid="unit-price"]',
                '.unit-price',
                '.price-per-unit',
            ]
            
            for selector in unit_selectors:
                el = await tile.query_selector(selector)
                if el:
                    text = await el.inner_text()
                    result['unit'] = self.extract_unit_price(text)
                    break
                    
        except Exception:
            pass
        
        return result
    
    async def _has_next_page(self) -> bool:
        """
        Check if there is a next page of results.
        
        Returns True if next button exists and is not disabled.
        """
        next_selectors = [
            '[aria-label="Next page"]',
            '.Pagination-next',
            'button:has-text("Next")',
            'a:has-text("Next")',
        ]
        
        for selector in next_selectors:
            next_btn = await self.page.query_selector(selector)
            if next_btn:
                disabled = await next_btn.evaluate('el => el.disabled || el.hidden || el.getAttribute("disabled")')
                return not disabled
        
        return False
    
    # Helper methods for safe element extraction
    
    async def _safe_get_text(self, parent, selectors: List[str]) -> Optional[str]:
        """
        Try multiple selectors to get text content.
        Returns first match or None if none found.
        """
        for selector in selectors:
            try:
                el = await parent.query_selector(selector)
                if el:
                    text = await el.inner_text()
                    if text:
                        return text.strip()
            except:
                continue
        return None
    
    async def _safe_get_attribute(self, parent, selector: str, attribute: str) -> Optional[str]:
        """
        Safely get an attribute from an element.
        Returns None if element not found or attribute missing.
        """
        try:
            el = await parent.query_selector(selector)
            if el:
                return await el.get_attribute(attribute)
        except:
            pass
        return None