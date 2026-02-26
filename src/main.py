"""
Main orchestrator for the Prox Product Scraper.
Coordinates caching, rate limiting, scraping, and database operations.
"""

import asyncio
import argparse
import sys
from datetime import datetime
from typing import Optional
from playwright.async_api import async_playwright

from src.config import settings
from src.models.schemas import ProductInput, Retailer, SearchResult, ScrapedProduct
from src.models.database import DatabaseManager
from src.core.cache import CacheManager
from src.core.rate_limiter import RetailerRateLimiter
from src.core.anti_bot import AntiBotManager
from src.scrapers.walmart import WalmartScraper
from src.scrapers.ralphs import RalphsScraper


class ScraperOrchestrator:
    """
    Main orchestrator that handles the complete scraping workflow:
    1. Check cache
    2. Acquire distributed lock (prevent duplicate scraping)
    3. Rate limiting
    4. Execute scraping
    5. Save to database
    6. Cache results
    """
    
    def __init__(self):
        self.db = DatabaseManager()
        self.cache = CacheManager()
        self.rate_limiter = RetailerRateLimiter()
        self.anti_bot = AntiBotManager()
        
    async def execute_search(self, input_data: ProductInput) -> SearchResult:
        """
        Execute a complete search with all optimizations.
        
        Workflow:
        1. Check cache (return immediately if hit)
        2. Check for concurrent scraping (wait if another process is scraping)
        3. Rate limiting (acquire slot)
        4. Scrape
        5. Save to database
        6. Cache results
        """
        retailer_name = input_data.retailer.value
        query = input_data.query
        zip_code = input_data.zip_code
        
        start_time = datetime.utcnow()
        
        # Step 1: Check cache
        cached = await self.cache.get_cached_search(query, input_data.retailer, zip_code)
        if cached:
            duration = (datetime.utcnow() - start_time).total_seconds()
            products = [ScrapedProduct(**p) for p in cached]
            return SearchResult(
                query=query,
                retailer=input_data.retailer,
                zip_code=zip_code,
                products=products,
                total_found=len(products),
                cached=True,
                duration_seconds=duration
            )
        
        # Step 2: Try to acquire distributed lock
        lock_acquired = await self.cache.acquire_scrape_lock(query, input_data.retailer, zip_code)
        
        if not lock_acquired:
            # Another process is scraping, wait for it
            print(f"⏳ Another process is scraping '{query}' for {retailer_name}, waiting...")
            released = await self.cache.wait_for_lock_release(query, input_data.retailer, zip_code)
            
            if released:
                # Check cache again
                cached = await self.cache.get_cached_search(query, input_data.retailer, zip_code)
                if cached:
                    duration = (datetime.utcnow() - start_time).total_seconds()
                    products = [ScrapedProduct(**p) for p in cached]
                    return SearchResult(
                        query=query,
                        retailer=input_data.retailer,
                        zip_code=zip_code,
                        products=products,
                        total_found=len(products),
                        cached=True,
                        duration_seconds=duration
                    )
        
        # Step 3: Rate limiting
        try:
            await self.rate_limiter.acquire_slot_with_rate_limit(retailer_name)
        except TimeoutError:
            await self.cache.release_scrape_lock(query, input_data.retailer, zip_code)
            return SearchResult(
                query=query,
                retailer=input_data.retailer,
                zip_code=zip_code,
                error="Rate limit timeout - too many requests",
                duration_seconds=(datetime.utcnow() - start_time).total_seconds()
            )
        
        search_run_id = None
        try:
            # Step 4: Initialize database records
            retailer_id = await self.db.get_or_create_retailer(retailer_name)
            search_run_id = await self.db.create_search_run(query, retailer_id, zip_code)
            
            # Step 5: Execute scraping
            products = await self._scrape(input_data, retailer_id, search_run_id)
            
            # Step 6: Cache results
            await self.cache.cache_search_results(query, input_data.retailer, zip_code, products)
            
            # Complete tracking
            await self.db.complete_search_run(search_run_id, len(products))
            
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            return SearchResult(
                search_run_id=search_run_id,
                query=query,
                retailer=input_data.retailer,
                zip_code=zip_code,
                products=products,
                total_found=len(products),
                cached=False,
                duration_seconds=duration,
                price_scope="localized" if products and products[0].regular_price else "non_localized"
            )
            
        except Exception as e:
            error_msg = str(e)
            print(f"❌ Error during scraping: {error_msg}")
            if search_run_id:
                await self.db.complete_search_run(search_run_id, 0, error_msg)
            return SearchResult(
                query=query,
                retailer=input_data.retailer,
                zip_code=zip_code,
                error=error_msg,
                duration_seconds=(datetime.utcnow() - start_time).total_seconds()
            )
        finally:
            # Always release resources
            await self.rate_limiter.release_slot(retailer_name)
            await self.cache.release_scrape_lock(query, input_data.retailer, zip_code)
    
    async def _scrape(self, input_data: ProductInput, retailer_id, search_run_id) -> list:
        """Internal scraping with browser lifecycle."""
        products = []
        price_scope = "localized"
        
        async with async_playwright() as p:
            # Launch browser with stealth args
            browser = await p.chromium.launch(
                headless=settings.headless,
                args=[
                    '--disable-blink-features=AutomationControlled',
                    '--disable-web-security',
                    '--disable-features=IsolateOrigins,site-per-process',
                    '--disable-dev-shm-usage',
                    '--no-sandbox',
                ]
            )
            
            try:
                # Select scraper class
                if input_data.retailer == Retailer.WALMART:
                    scraper_class = WalmartScraper
                elif input_data.retailer == Retailer.RALPHS:
                    scraper_class = RalphsScraper
                else:
                    raise ValueError(f"Unknown retailer: {input_data.retailer}")
                
                async with scraper_class(browser, self.anti_bot) as scraper:
                    # Set location
                    location_success = await scraper.set_location(input_data.zip_code)
                    if not location_success:
                        price_scope = "non_localized"
                        print(f"⚠️  Could not set location, continuing with non-localized prices")
                    
                    # Execute search
                    raw_products = await scraper.search(input_data.query, input_data.max_pages)
                    
                    # Deduplicate and persist
                    seen_urls = set()
                    for product in raw_products:
                        url = str(product.product_url)
                        if url in seen_urls:
                            continue
                        seen_urls.add(url)
                        
                        # Check product-level cache
                        if await self.cache.is_product_cached(input_data.retailer, url):
                            continue
                        
                        # Persist to database
                        try:
                            product_id = await self.db.upsert_product(product, retailer_id)
                            await self.db.insert_price(product_id, product, search_run_id, price_scope)
                            
                            # Cache individual product
                            await self.cache.cache_product(input_data.retailer, url, product.model_dump())
                            
                            products.append(product)
                        except Exception as e:
                            print(f"⚠️  Failed to save product: {e}")
                            continue
                        
            finally:
                await browser.close()
        
        return products
    
    async def close(self):
        """Close all connections."""
        await self.cache.close()
        await self.rate_limiter.close()


def print_results(result: SearchResult):
    """Pretty print search results."""
    print("\n" + "=" * 70)
    print("SEARCH RESULTS")
    print("=" * 70)
    print(f"Query:     {result.query}")
    print(f"Retailer:  {result.retailer.value}")
    print(f"ZIP Code:  {result.zip_code}")
    print(f"Cached:    {result.cached}")
    print(f"Duration:  {result.duration_seconds:.2f}s")
    print(f"Found:     {result.total_found} products")
    
    if result.error:
        print(f"Error:     {result.error}")
        print("=" * 70)
        return
    
    print("=" * 70)
    
    # Print first 5 products
    for i, p in enumerate(result.products[:5], 1):
        print(f"\n{i}. {p.product_name}")
        if p.brand:
            print(f"   Brand: {p.brand}")
        if p.size_raw:
            print(f"   Size: {p.size_raw}")
        if p.sale_price and p.regular_price and p.sale_price < p.regular_price:
            print(f"   Price: ${p.sale_price} (was ${p.regular_price})")
        elif p.regular_price:
            print(f"   Price: ${p.regular_price}")
        if p.unit_price:
            print(f"   Unit: {p.unit_price}")
        print(f"   URL: {p.product_url}")
    
    if len(result.products) > 5:
        print(f"\n... and {len(result.products) - 5} more products")
    
    print("=" * 70)


async def main():
    """Main entry point with CLI."""
    parser = argparse.ArgumentParser(
        description="Prox Product Scraper - Search for products at Walmart and Ralphs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m src.main --retailer walmart --zip 90210 --query "tide pods"
  python -m src.main --retailer ralphs --zip 90210 --query "milk" --pages 3
        """
    )
    
    parser.add_argument(
        "--retailer",
        choices=["walmart", "ralphs"],
        required=True,
        help="Retailer to search"
    )
    parser.add_argument(
        "--zip",
        required=True,
        help="ZIP code for location context (e.g., 90210)"
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Search query (e.g., 'tide pods', 'milk', 'chicken')"
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=2,
        choices=range(1, 6),
        metavar="[1-5]",
        help="Maximum pages to scrape (default: 2, max: 5)"
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Show browser window (for debugging)"
    )
    
    args = parser.parse_args()
    
    # Override headless setting if requested
    if args.no_headless:
        settings.headless = False
    
    # Validate ZIP code format
    if not args.zip.isdigit() or len(args.zip) != 5:
        print("❌ Error: ZIP code must be 5 digits (e.g., 90210)")
        sys.exit(1)
    
    input_data = ProductInput(
        query=args.query,
        zip_code=args.zip,
        retailer=Retailer(args.retailer),
        max_pages=args.pages
    )
    
    orchestrator = ScraperOrchestrator()
    
    try:
        print(f"🔍 Starting search: '{input_data.query}' at {input_data.retailer.value} near {input_data.zip_code}")
        
        result = await orchestrator.execute_search(input_data)
        
        print_results(result)
        
        # Exit with error code if failed
        if result.error:
            sys.exit(1)
            
    except KeyboardInterrupt:
        print("\n\n⚠️  Search interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        sys.exit(1)
    finally:
        await orchestrator.close()


if __name__ == "__main__":
    asyncio.run(main())