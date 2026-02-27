"""
Walmart product search scraper.
Handles location setting, search, and product extraction.
"""

import re
import json
import asyncio
from typing import List, Optional
from playwright.async_api import TimeoutError as PlaywrightTimeout

from src.scrapers.base import BaseScraper
from src.models.schemas import ScrapedProduct, Retailer
from src.config import settings


class WalmartScraper(BaseScraper):
    """
    Scraper for Walmart.com
    
    Challenges:
    - Dynamic JavaScript rendering
    - Location-based pricing
    - Anti-bot detection
    - Lazy loading (infinite scroll)
    """
    
    BASE_URL = "https://www.walmart.com"
    RETAILER = Retailer.WALMART
    SEARCH_URL_TEMPLATE = "https://www.walmart.com/search?q={query}&page={page}"
    
    def __init__(self, browser, anti_bot):
        super().__init__(browser, anti_bot)
        self.page = None
    
    async def __aenter__(self):
        """Async context manager entry with stealth setup."""
        context = await self.browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            locale='en-US',
            timezone_id='America/New_York',
            geolocation={'latitude': 35.2083, 'longitude': -97.4458},
            permissions=['geolocation'],
            color_scheme='light',
        )
        
        self.page = await context.new_page()
        await self._apply_stealth()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        if self.page:
            await self.page.close()
    
    async def _apply_stealth(self):
        """Apply stealth techniques to avoid detection."""
        await self.page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            window.chrome = {
                runtime: {},
                loadTimes: function() {},
                csi: function() {},
                app: {}
            };
            Object.defineProperty(navigator, 'plugins', {
                get: function() {
                    return [{0: {type: "application/x-google-chrome-pdf", suffixes: "pdf", description: "Portable Document Format"}, description: "Portable Document Format", filename: "internal-pdf-viewer", length: 1, name: "Chrome PDF Plugin"}];
                }
            });
            Object.defineProperty(navigator, 'languages', {
                get: function() {
                    return ['en-US', 'en'];
                }
            });
        """)
    
    async def set_location(self, zip_code: str) -> bool:
        """Set Walmart store location using ZIP code."""
        try:
            print(f"📍 Setting Walmart location to {zip_code}...")
            
            await self.safe_goto(self.BASE_URL)
            await self.anti_bot.human_like_delay(3000, 5000)
            
            # Method 1: Try to inject location via JavaScript
            location_data = {
                "zipCode": zip_code,
                "storeId": None,
                "state": None,
                "city": None
            }
            
            await self.page.evaluate(f"""
                () => {{
                    localStorage.setItem('walmart-location', JSON.stringify({json.dumps(location_data)}));
                    localStorage.setItem('walmart.store', JSON.stringify({{storeId: null, zipCode: "{zip_code}"}}));
                    document.cookie = 'location-data={zip_code}; path=/; domain=.walmart.com; max-age=86400';
                    document.cookie = 'zipCode={zip_code}; path=/; domain=.walmart.com; max-age=86400';
                    document.cookie = 'walmart.shippingTier=home; path=/; domain=.walmart.com; max-age=86400';
                }}
            """)
            
            # Method 2: Try UI interaction
            try:
                location_btn = await self.page.wait_for_selector(
                    '[data-automation-id="location-button"], button[aria-label*="location" i], button:has-text("Deliver to")',
                    timeout=5000
                )
                if location_btn:
                    await location_btn.click()
                    await self.anti_bot.human_like_delay(1000, 2000)
                    
                    zip_input = await self.page.wait_for_selector(
                        'input[placeholder*="ZIP" i], input[aria-label*="ZIP" i]',
                        timeout=5000
                    )
                    if zip_input:
                        await zip_input.fill(zip_code)
                        await self.anti_bot.human_like_delay(500, 1000)
                        
                        update_btn = await self.page.wait_for_selector(
                            'button:has-text("Update"), button:has-text("Apply")',
                            timeout=5000
                        )
                        if update_btn:
                            await update_btn.click()
                            await self.anti_bot.human_like_delay(3000, 5000)
                            print(f"✅ Location set via UI")
                            return True
            except Exception as e:
                print(f"⚠️  UI location setting skipped: {e}")
            
            print(f"✅ Location set via cookies")
            return True
            
        except Exception as e:
            print(f"❌ Failed to set location: {e}")
            return False
    
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """Search Walmart for products with scrolling for lazy loading."""
        all_products = []
        
        for page_num in range(1, max_pages + 1):
            try:
                print(f"🔍 Searching Walmart page {page_num} for '{query}'...")
                
                if page_num > 1:
                    await self.anti_bot.human_like_delay(2000, 4000)
                
                search_url = f"https://www.walmart.com/search?q={query.replace(' ', '+')}&page={page_num}"
                
                if not await self.safe_goto(search_url):
                    print(f"❌ Failed to load page {page_num}")
                    break
                
                try:
                    await self.page.wait_for_load_state('networkidle', timeout=15000)
                except:
                    pass
                
                await self.anti_bot.human_like_delay(4000, 6000)
                
                # Check page title
                try:
                    title = await self.page.title()
                    print(f"📄 Page title: {title}")
                except:
                    title = "Unknown"
                
                if 'robot' in title.lower() or 'captcha' in title.lower():
                    print("🚫 CAPTCHA detected!")
                    if not settings.headless:
                        print("⏳ Waiting 30 seconds for manual CAPTCHA solve...")
                        await asyncio.sleep(30)
                        try:
                            await self.page.wait_for_load_state('networkidle', timeout=10000)
                            title = await self.page.title()
                            if 'robot' in title.lower():
                                print("🚫 Still blocked")
                                break
                        except:
                            break
                    else:
                        print("🚫 Run with --no-headless to solve CAPTCHA")
                        break
                
                # SCROLL TO LOAD ALL PRODUCTS (Lazy loading fix)
                print("📜 Scrolling to load all products...")
                await self._scroll_to_load_products()
                
                # Try multiple selectors for individual product tiles
                product_selectors = [
                    '[data-automation-id="product-tile"]',  # Primary selector
                    '[data-testid="item-tile"]',            # Alternative
                    '[class*="mb0"] [class*="pr2"]',        # Generic grid item
                    'div[data-item-id]',                    # Data attribute
                    '[class*="search-result-gridview-item"]',
                    'article[data-automation-id]',          # Article elements
                ]
                
                tiles = []
                used_selector = None
                
                for selector in product_selectors:
                    try:
                        # Wait a bit for elements
                        await self.page.wait_for_selector(selector, timeout=3000)
                        elements = await self.page.query_selector_all(selector)
                        
                        if elements and len(elements) > 0:
                            print(f"✅ Found {len(elements)} product tiles with selector: {selector}")
                            tiles = elements
                            used_selector = selector
                            break
                    except Exception as e:
                        continue
                
                if not tiles:
                    print("⚠️  No products found with standard selectors, trying fallback...")
                    # Fallback: Look for any link containing /ip/ (product pages)
                    all_links = await self.page.query_selector_all('a[href*="/ip/"]')
                    unique_products = {}
                    
                    for link in all_links:
                        try:
                            href = await link.get_attribute('href')
                            # Skip tracking/sponsored links that don't contain actual product IDs
                            if href and '/ip/' in href and not href.startswith('/sp/'):
                                # Get parent element as the tile
                                parent = await link.evaluate('el => el.closest("div[data-item-id], [data-testid], article, [class*=mb0]")')
                                if parent:
                                    tiles.append(link)  # Use link as proxy for tile
                                    break
                        except:
                            continue
                    
                    if not tiles:
                        print("❌ No products found")
                        break
                
                print(f"🎯 Extracting data from {len(tiles)} products...")
                page_products = await self._extract_products_from_page(tiles)
                all_products.extend(page_products)
                print(f"✅ Successfully extracted {len(page_products)} products on page {page_num}")
                
                # Check for next page
                if page_num < max_pages:
                    has_next = await self._has_next_page()
                    if not has_next:
                        print(f"📄 No more pages")
                        break
                        
            except Exception as e:
                print(f"❌ Error on page {page_num}: {e}")
                import traceback
                traceback.print_exc()
                break
        
        print(f"🎉 Total products found: {len(all_products)}")
        return all_products
    
    async def _scroll_to_load_products(self, max_scrolls: int = 5):
        """Scroll down to trigger lazy loading of products."""
        for i in range(max_scrolls):
            try:
                # Scroll to bottom
                await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1.5)  # Wait for lazy load
                
                # Try scrolling to specific elements if they exist
                load_more = await self.page.query_selector('button:has-text("Load more"), [data-automation-id="load-more"]')
                if load_more:
                    await load_more.click()
                    await asyncio.sleep(2)
            except:
                pass
    
    async def _extract_products_from_page(self, tiles) -> List[ScrapedProduct]:
        """Extract product data from Walmart page tiles."""
        products = []
        seen_urls = set()
        
        for i, tile in enumerate(tiles):
            try:
                product = await self._extract_single_product(tile)
                if product and product.product_name:
                    # Check for duplicates by URL
                    url = str(product.product_url) if product.product_url else ""
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        products.append(product)
            except Exception as e:
                continue
        
        return products
    
    async def _extract_single_product(self, tile) -> Optional[ScrapedProduct]:
        """Extract data from a single product tile with size and external_id."""
        try:
            # If tile is a link element (from fallback), find parent container
            tag_name = await tile.evaluate('el => el.tagName.toLowerCase()')
            if tag_name == 'a':
                parent = await tile.evaluate('el => el.closest("div[data-item-id], [data-testid], article, [class*=mb0]")')
                if parent:
                    tile = parent
            
            # Product name - multiple strategies
            name = None
            name_selectors = [
                '[data-automation-id="product-title"]',
                '[data-testid="product-title"]',
                'span[data-automation-id="product-title"]',
                'h3 a',
                'h4',
                'a[aria-label]',
                'span[class*="normal"][class*="semi-bold"]',
            ]
            
            for selector in name_selectors:
                try:
                    if selector == 'a[aria-label]':
                        el = await tile.query_selector(selector)
                        name = await el.get_attribute('aria-label') if el else None
                    else:
                        el = await tile.query_selector(selector)
                        name = await el.inner_text() if el else None
                    
                    if name and len(name) > 3:
                        break
                except:
                    continue
            
            if not name:
                return None
            
            name = ' '.join(name.split())
            
            # Extract size from product name using regex patterns
            size_raw = self._extract_size_from_name(name)
            
            # If no size in name, try selectors
            if not size_raw:
                size_selectors = [
                    '[data-automation-id="product-variant"]',
                    '[data-testid="product-variant"]',
                    '[data-testid="product-size"]',
                    '.variant',
                    'span[class*="variant"]',
                ]
                for selector in size_selectors:
                    try:
                        el = await tile.query_selector(selector)
                        if el:
                            size_text = await el.inner_text()
                            if size_text:
                                size_raw = size_text.strip()
                                break
                    except:
                        continue
            
            # Product URL
            url = None
            external_id = None
            try:
                link = await tile.query_selector('a[href*="/ip/"]')
                if link:
                    href = await link.get_attribute('href')
                    if href:
                        # Clean up URL
                        if href.startswith('/'):
                            url = f"{self.BASE_URL}{href}"
                        elif href.startswith('http'):
                            url = href
                        else:
                            url = f"{self.BASE_URL}/{href}"
                        
                        # Remove tracking params
                        url = url.split('?')[0]
                        
                        # Extract external_id (Walmart product ID) from URL
                        # URL format: /ip/product-name/12345678 or /ip/12345678
                        import re
                        # Look for numeric ID at end of URL path
                        id_match = re.search(r'/ip/(?:.*/)?(\d+)$', url)
                        if id_match:
                            external_id = id_match.group(1)
                        else:
                            # Try to find ID in href directly
                            id_match = re.search(r'/ip/[^/]+-(\d+)$', href)
                            if id_match:
                                external_id = id_match.group(1)
            except:
                pass
            
            # Image URL
            image_url = None
            try:
                img = await tile.query_selector('img')
                if img:
                    image_url = await img.get_attribute('src') or await img.get_attribute('data-src')
            except:
                pass
            
            # Price extraction (includes unit_price now)
            price_data = await self._extract_price_data(tile)
            
            # Extract brand from name
            brand = ""
            if name:
                parts = name.split()
                if parts:
                    brand = parts[0]
            
            return ScrapedProduct(
                product_name=name.strip(),
                size_raw=size_raw,
                regular_price=price_data.get('regular'),
                sale_price=price_data.get('sale'),
                unit_price=price_data.get('unit'),
                product_url=url,
                image_url=image_url,
                retailer=Retailer.WALMART,
                brand=brand,
                external_id=external_id,  # Now populated
                normalized_size=self.normalize_size(size_raw) if size_raw else None,
            )
            
        except Exception as e:
            return None
        
    
    def _extract_size_from_name(self, name: str) -> Optional[str]:
        """Extract size information from product name using regex."""
        import re
        
        # Common patterns: "64 fl oz", "Gallon", "Half Gallon", "128 fl oz", "1 gal", "16 oz"
        patterns = [
            r'(\d+\s*(?:fl\s*oz|oz|gal|gallon|qt|quart|pt|pint|lb|lbs))\b',
            r'(\d+-\s*(?:Count|ct|pk|pack))\b',
            r'(\d+\s*(?:ounce|ounces|pound|pounds|liter|liters|ml|g|gram|grams))\b',
            r'((?:Half\s+)?Gallon)',
            r'(\d+\s*L)\b',
            r'(\d+\s*ml)\b',
        ]
        
        name_lower = name.lower()
        
        for pattern in patterns:
            match = re.search(pattern, name, re.IGNORECASE)
            if match:
                return match.group(1).strip()
        
        # Try to find numbers with units
        match = re.search(r'(\d+)\s*(fl\.?\s*oz|oz\.?|gal\.?|gallon)', name, re.IGNORECASE)
        if match:
            return f"{match.group(1)} {match.group(2)}"
            
        return None
    
    
    
    async def _extract_price_data(self, tile) -> dict:
        """Extract price information including unit price."""
        result = {}
        
        try:
            # Current/sale price
            current_price = None
            price_selectors = [
                '[data-automation-id="product-price"] .visuallyhidden',
                '[data-automation-id="product-price"] span',
                '[data-testid="price-current"]',
                '.price-current',
                'span[class*="price"][class*="current"]',
                'span:has-text("$")',
            ]
            
            for selector in price_selectors:
                try:
                    price_el = await tile.query_selector(selector)
                    if price_el:
                        price_text = await price_el.inner_text()
                        price = self.normalize_price(price_text)
                        if price:
                            current_price = price
                            result['sale'] = price
                            break
                except:
                    continue
            
            # Was/regular price
            was_selectors = [
                '[data-automation-id="product-was-price"]',
                '[data-testid="price-was"]',
                '.price-was',
                'span[class*="was-price"]',
                'span[class*="strike"]',
            ]
            
            for selector in was_selectors:
                try:
                    was_el = await tile.query_selector(selector)
                    if was_el:
                        was_text = await was_el.inner_text()
                        was_price = self.normalize_price(was_text)
                        if was_price:
                            result['regular'] = was_price
                            break
                except:
                    continue
            
            # If no regular price found, use current price
            if not result.get('regular') and result.get('sale'):
                result['regular'] = result['sale']
            
            # UNIT PRICE extraction (e.g., "$0.12/fl oz", "24.0 ¢/fl oz")
            unit_price = None
            unit_selectors = [
                '[data-automation-id="product-unit-price"]',
                '[data-testid="unit-price"]',
                '.price-per-unit',
                'span[class*="unit-price"]',
                'span[class*="per-unit"]',
            ]
            
            # Try specific selectors first
            for selector in unit_selectors:
                try:
                    unit_el = await tile.query_selector(selector)
                    if unit_el:
                        unit_text = await unit_el.inner_text()
                        if unit_text and ('/' in unit_text or '¢' in unit_text or 'per' in unit_text.lower()):
                            unit_price = unit_text.strip()
                            break
                except:
                    continue
            
            # If not found, try to find any text containing "/fl oz", "/oz", "per", "¢/"
            if not unit_price:
                try:
                    # Get all text from tile and search for unit price patterns
                    tile_text = await tile.inner_text()
                    import re
                    # Pattern: $0.12/fl oz or 24.0 ¢/fl oz or ($0.12/oz)
                    unit_match = re.search(r'(?:[\$\¢]?\d+\.\d+\s*[\¢]?)\s*(?:\/|\s*per\s*)\s*(?:fl\s*oz|oz|gal|lb|ct|count)', tile_text, re.IGNORECASE)
                    if unit_match:
                        unit_price = unit_match.group(0).strip()
                except:
                    pass
            
            if unit_price:
                result['unit'] = unit_price
                
        except Exception:
            pass
        
        return result
    
    async def _has_next_page(self) -> bool:
        """Check if there's a next page."""
        next_selectors = [
            '[aria-label="Next page"]',
            'button[aria-label="Next page"]',
            'a:has-text("Next")',
            '[data-testid="pagination-next"]',
        ]
        
        for selector in next_selectors:
            try:
                next_btn = await self.page.query_selector(selector)
                if next_btn:
                    is_disabled = await next_btn.evaluate('el => el.disabled || el.getAttribute("aria-disabled") === "true" || el.getAttribute("disabled")')
                    return not is_disabled
            except:
                continue
        
        return False
    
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



