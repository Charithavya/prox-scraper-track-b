"""
Walmart product search scraper.
Handles location setting, search, and product extraction.
"""

import re
import json
from typing import List, Optional
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout

from src.scrapers.base import BaseScraper
from src.models.schemas import ScrapedProduct, Retailer


class WalmartScraper(BaseScraper):
    """
    Scraper for Walmart.com
    
    Challenges:
    - Dynamic JavaScript rendering
    - Location-based pricing
    - Anti-bot detection
    """
    
    BASE_URL = "https://www.walmart.com"
    RETAILER = Retailer.WALMART
    SEARCH_URL_TEMPLATE = "https://www.walmart.com/search?q={query}&page={page}"
    
    async def set_location(self, zip_code: str) -> bool:
        """
        Set Walmart store location using ZIP code.
        
        Strategy:
        1. Navigate to homepage
        2. Try to set location via localStorage/cookies
        3. If modal appears, interact with it
        """
        try:
            print(f"📍 Setting Walmart location to {zip_code}...")
            
            # Navigate to homepage first
            await self.safe_goto(self.BASE_URL)
            await self.anti_bot.human_like_delay(2000, 4000)
            
            # Method 1: Try to inject location via JavaScript
            location_data = {
                "zipCode": zip_code,
                "storeId": None,
                "state": None,
                "city": None
            }
            
            await self.page.evaluate(f"""
                () => {{
                    // Set localStorage
                    localStorage.setItem('walmart-location', JSON.stringify({json.dumps(location_data)}));
                    
                    // Set cookies
                    document.cookie = 'location-data={zip_code}; path=/; domain=.walmart.com';
                    document.cookie = 'zipCode={zip_code}; path=/; domain=.walmart.com';
                }}
            """)
            
            # Method 2: Look for and click location button if present
            try:
                # Common selectors for location button
                location_selectors = [
                    '[data-automation-id="location-button"]',
                    'button[aria-label*="location" i]',
                    'button:has-text("Deliver to")',
                    'button:has-text("Location")',
                ]
                
                for selector in location_selectors:
                    btn = await self.page.query_selector(selector)
                    if btn:
                        await btn.click()
                        await self.anti_bot.human_like_delay(1000, 2000)
                        
                        # Look for ZIP input
                        zip_selectors = [
                            'input[placeholder*="ZIP" i]',
                            'input[aria-label*="ZIP" i]',
                            'input[name*="zip" i]',
                        ]
                        
                        for zip_sel in zip_selectors:
                            zip_input = await self.page.query_selector(zip_sel)
                            if zip_input:
                                await zip_input.fill(zip_code)
                                await self.anti_bot.human_like_delay(500, 1000)
                                
                                # Click update/apply button
                                update_selectors = [
                                    'button:has-text("Update")',
                                    'button:has-text("Apply")',
                                    'button:has-text("Save")',
                                    'button[type="submit"]',
                                ]
                                
                                for upd_sel in update_selectors:
                                    update_btn = await self.page.query_selector(upd_sel)
                                    if update_btn:
                                        await update_btn.click()
                                        await self.anti_bot.human_like_delay(3000, 5000)
                                        print(f"✅ Location set via UI")
                                        return True
                        break
                        
            except Exception as e:
                print(f"⚠️  UI location setting failed: {e}")
            
            # If we get here, we at least tried to set via JS
            print(f"⚠️  Location set via cookies only (may not be fully localized)")
            return True
            
        except Exception as e:
            print(f"❌ Failed to set location: {e}")
            self.price_scope = "non_localized"
            return False
    
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """
        Search Walmart for products.
        
        Args:
            query: Search term
            max_pages: Maximum pages to scrape (Walmart typically has 20-40 items/page)
            
        Returns:
            List of scraped products
        """
        all_products = []
        
        for page_num in range(1, max_pages + 1):
            try:
                print(f"🔍 Searching Walmart page {page_num} for '{query}'...")
                
                # Build search URL
                search_url = self.SEARCH_URL_TEMPLATE.format(
                    query=query.replace(' ', '+'),
                    page=page_num
                )
                
                # Navigate to search page
                if not await self.safe_goto(search_url):
                    print(f"❌ Failed to load page {page_num}")
                    break
                
                # Wait for products to load
                await self.anti_bot.human_like_delay(2000, 4000)
                
                # Try multiple selectors for product grid
                product_selectors = [
                    '[data-automation-id="product-tile"]',
                    '[data-testid="item-stack"]',
                    '.search-result-gridview-item',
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
                    print(f"⚠️  No products found on page {page_num}")
                    break
                
                # Extract products from this page
                page_products = await self._extract_products_from_page()
                all_products.extend(page_products)
                print(f"✅ Found {len(page_products)} products on page {page_num}")
                
                # Check if there's a next page
                if page_num < max_pages:
                    has_next = await self._has_next_page()
                    if not has_next:
                        print(f"📄 No more pages")
                        break
                        
            except Exception as e:
                print(f"❌ Error on page {page_num}: {e}")
                break
        
        print(f"🎉 Total products found: {len(all_products)}")
        return all_products
    
    async def _extract_products_from_page(self) -> List[ScrapedProduct]:
        """Extract product data from current Walmart page."""
        products = []
        
        # Try multiple selectors for product tiles
        tile_selectors = [
            '[data-automation-id="product-tile"]',
            '[data-testid="item-stack"]',
            '.search-result-gridview-item',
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
            except Exception as e:
                # Skip problematic products
                continue
        
        return products
    
    async def _extract_single_product(self, tile) -> Optional[ScrapedProduct]:
        """Extract data from a single product tile."""
        try:
            # Product name
            name = await self._safe_get_text(tile, [
                '[data-automation-id="product-title"]',
                'span[data-automation-id="product-title"]',
                'a[data-automation-id="product-title"]',
                'h3 a',
            ])
            
            if not name:
                return None
            
            # Product URL
            url = await self._safe_get_attribute(tile, 'a', 'href')
            if url:
                if url.startswith('/'):
                    url = f"{self.BASE_URL}{url}"
                elif not url.startswith('http'):
                    url = f"{self.BASE_URL}/{url}"
            
            # Image URL
            image_url = await self._safe_get_attribute(tile, 'img', 'src')
            
            # Price extraction (Walmart has complex price structures)
            price_data = await self._extract_price_data(tile)
            
            # Size/variant
            size_raw = await self._safe_get_text(tile, [
                '[data-automation-id="product-variant"]',
                '.variant',
            ])
            
            # Create product object
            product = ScrapedProduct(
                product_name=name.strip(),
                size_raw=size_raw,
                regular_price=price_data.get('regular'),
                sale_price=price_data.get('sale'),
                unit_price=price_data.get('unit'),
                product_url=url,
                image_url=image_url,
                retailer=Retailer.WALMART,
                brand=self.extract_brand(name),
                normalized_size=self.normalize_size(size_raw) if size_raw else None,
            )
            
            return product
            
        except Exception as e:
            return None
    
    async def _extract_price_data(self, tile) -> dict:
        """Extract price information from product tile."""
        result = {}
        
        try:
            # Current/sale price
            current_selectors = [
                '[data-automation-id="product-price"]',
                'span[data-automation-id="product-price"]',
                '.price-current',
                '[data-testid="price-current"]',
            ]
            
            for selector in current_selectors:
                price_el = await tile.query_selector(selector)
                if price_el:
                    price_text = await price_el.inner_text()
                    result['sale'] = self.normalize_price(price_text)
                    break
            
            # Regular/was price (strikethrough)
            was_selectors = [
                '[data-automation-id="product-was-price"]',
                '.price-was',
                '[data-testid="price-was"]',
            ]
            
            for selector in was_selectors:
                was_el = await tile.query_selector(selector)
                if was_el:
                    was_text = await was_el.inner_text()
                    result['regular'] = self.normalize_price(was_text)
                    break
            
            # If no regular price, use sale price as regular
            if not result.get('regular') and result.get('sale'):
                result['regular'] = result['sale']
            
            # Unit price (e.g., "$0.12/fl oz")
            unit_selectors = [
                '[data-automation-id="product-unit-price"]',
                '.price-per-unit',
            ]
            
            for selector in unit_selectors:
                unit_el = await tile.query_selector(selector)
                if unit_el:
                    unit_text = await unit_el.inner_text()
                    result['unit'] = self.extract_unit_price(unit_text)
                    break
                    
        except Exception:
            pass
        
        return result
    
    async def _has_next_page(self) -> bool:
        """Check if there's a next page button."""
        next_selectors = [
            '[aria-label="Next page"]',
            'button:has-text("Next")',
            'a:has-text("Next")',
        ]
        
        for selector in next_selectors:
            next_btn = await self.page.query_selector(selector)
            if next_btn:
                # Check if disabled
                disabled = await next_btn.evaluate('el => el.disabled || el.getAttribute("disabled")')
                return not disabled
        
        return False
    
    # ==========================================
    # HELPER METHODS
    # ==========================================
    
    async def _safe_get_text(self, parent, selectors: List[str]) -> Optional[str]:
        """Try multiple selectors to get text."""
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
        """Safely get attribute from element."""
        try:
            if parent:
                el = await parent.query_selector(selector)
            else:
                el = await self.page.query_selector(selector)
            
            if el:
                return await el.get_attribute(attribute)
        except:
            pass
        return None