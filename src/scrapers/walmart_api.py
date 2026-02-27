"""
Walmart API scraper - uses their internal search API.
Attempts API first before falling back to browser scraping.
"""

import json
from typing import List, Optional
import httpx
from urllib.parse import quote

from src.models.schemas import ScrapedProduct, Retailer


class WalmartAPIScraper:
    """
    Scraper using Walmart's internal search API endpoint.
    Faster than browser scraping but often blocked by Cloudflare.
    When blocked, the main orchestrator falls back to browser scraper.
    """
    
    # Walmart API endpoints
    BASE_URL = "https://www.walmart.com"
    API_URL = "https://www.walmart.com/api/restmodel/walmart/global-search/search"
    
    def __init__(self, browser=None, anti_bot=None):
        """
        Initialize API scraper.
        Accepts browser and anti_bot params for compatibility with scraper interface,
        but does not use them since this is a pure HTTP API scraper.
        """
        pass
    
    async def __aenter__(self):
        """Async context manager entry."""
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        pass
    
    async def set_location(self, zip_code: str) -> bool:
        """
        API scraper does not need location setting.
        Returns True always since API provides general pricing.
        """
        return True
    
    async def search(self, query: str, max_pages: int = 2) -> List[ScrapedProduct]:
        """
        Search Walmart using their internal API.
        
        Args:
            query: Search term
            max_pages: Maximum pages to fetch
            
        Returns:
            List of products, or empty list if API is blocked
        """
        products = []
        
        # HTTP headers mimicking a real browser request
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "Referer": f"https://www.walmart.com/search?q={quote(query)}",
            "Origin": "https://www.walmart.com",
            "Connection": "keep-alive",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        
        # Session cookies required by Walmart API
        cookies = {
            "mobileweb": "0",
            "walmart.shippingTier": "home",
        }
        
        try:
            async with httpx.AsyncClient(
                headers=headers, 
                cookies=cookies, 
                timeout=30.0, 
                follow_redirects=True
            ) as client:
                
                for page in range(1, max_pages + 1):
                    try:
                        print(f"Searching Walmart API page {page} for '{query}'...")
                        
                        # API query parameters
                        params = {
                            "query": query,
                            "page": page,
                            "prg": "desktop",
                            "cat_id": "0",
                            "facet": "",
                            "sort": "best_match",
                        }
                        
                        response = await client.get(self.API_URL, params=params)
                        
                        # Check for Cloudflare blocking (521 error)
                        if response.status_code == 521:
                            print("Cloudflare blocked API request (521) - falling back to browser")
                            return []
                        
                        # Check for API blocking (403 forbidden)
                        if response.status_code == 403:
                            print("API blocked (403) - falling back to browser")
                            return []
                        
                        # Check for other HTTP errors
                        if response.status_code != 200:
                            print(f"API returned {response.status_code} - falling back to browser")
                            return []
                        
                        # Check if response is HTML instead of JSON (indicates blocking)
                        content_type = response.headers.get('content-type', '')
                        if 'text/html' in content_type:
                            print("API returned HTML instead of JSON (blocked) - falling back to browser")
                            return []
                        
                        # Parse JSON response
                        data = response.json()
                        
                        # Navigate nested JSON structure to find items
                        search_data = data.get("data", {}).get("searchResult", {})
                        item_stacks = search_data.get("itemStacks", [])
                        
                        if not item_stacks:
                            print("No item stacks in API response")
                            break
                        
                        # Extract products from item stacks
                        page_count = 0
                        for stack in item_stacks:
                            items = stack.get("items", [])
                            for item in items:
                                try:
                                    product = self._parse_api_item(item)
                                    if product:
                                        products.append(product)
                                        page_count += 1
                                except Exception as e:
                                    print(f"Error parsing item: {e}")
                                    continue
                        
                        print(f"Found {page_count} products on API page {page}")
                        
                        # Check if we have all results or if page was empty
                        total_results = search_data.get("totalResults", 0)
                        if len(products) >= total_results or page_count == 0:
                            break
                        
                    except Exception as e:
                        print(f"API error on page {page}: {e}")
                        return []
                        
        except Exception as e:
            print(f"Failed to connect to API: {e}")
            return []
        
        print(f"Total products found via API: {len(products)}")
        return products
    
    def _parse_api_item(self, item: dict) -> Optional[ScrapedProduct]:
        """
        Parse a single API item into ScrapedProduct model.
        
        Args:
            item: Dictionary containing product data from API
            
        Returns:
            ScrapedProduct instance or None if parsing fails
        """
        try:
            # Extract product name
            name = item.get("title") or item.get("name")
            if not name:
                return None
            
            # Extract pricing information
            price_info = item.get("price", {}) or {}
            current_price_obj = price_info.get("currentPrice", {}) or {}
            was_price_obj = price_info.get("wasPrice", {}) or {}
            
            current_price = current_price_obj.get("price")
            was_price = was_price_obj.get("price")
            
            # Extract unit price (e.g., "$0.12/fl oz")
            unit_price = None
            if "unitPrice" in price_info and price_info["unitPrice"]:
                unit = price_info.get("unitPriceUnit", "ea")
                unit_price = f"${price_info['unitPrice']}/{unit}"
            
            # Extract product image URL
            image_url = None
            if "imageInfo" in item and item["imageInfo"]:
                image_url = item["imageInfo"].get("thumbnailUrl") or item["imageInfo"].get("url")
            elif "image" in item and item["image"]:
                image_url = item["image"].get("url")
            
            # Build product URL
            canonical = item.get("canonicalUrl", "") or item.get("productPageUrl", "")
            if canonical.startswith("/"):
                product_url = f"{self.BASE_URL}{canonical}"
            elif canonical.startswith("http"):
                product_url = canonical
            else:
                product_url = f"{self.BASE_URL}/ip/{item.get('productId', 'unknown')}"
            
            # Extract size information
            size_raw = None
            if item.get("variantCriteria"):
                size_raw = item["variantCriteria"][0].get("value")
            
            return ScrapedProduct(
                product_name=name.strip(),
                product_url=product_url,
                image_url=image_url,
                regular_price=was_price or current_price,
                sale_price=current_price if was_price and was_price != current_price else None,
                unit_price=unit_price,
                size_raw=size_raw,
                retailer=Retailer.WALMART,
                brand=item.get("brand", ""),
                external_id=str(item.get("productId", "")),
            )
        except Exception as e:
            print(f"Parse error: {e}")
            return None