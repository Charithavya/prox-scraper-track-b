"""
Supabase database operations with upsert logic and data integrity.
Handles all CRUD operations for retailers, products, prices, and search runs.
"""

from typing import Optional, List, Dict, Any
from supabase import create_client, Client
from datetime import datetime
import uuid

from src.config import settings
from src.models.schemas import ScrapedProduct, Retailer


class DatabaseManager:
    """
    Manages all database operations for the scraper.
    
    Features:
    - Get or create retailers (prevents duplicate retailers)
    - Upsert products (update existing or insert new)
    - Insert price history for time-series tracking
    - Track search runs for audit and monitoring
    """
    
    def __init__(self):
        """Initialize Supabase client with credentials from settings."""
        self.client: Client = create_client(settings.supabase_url, settings.supabase_key)
    
    # Retailer Operations
    
    async def get_or_create_retailer(self, name: str) -> uuid.UUID:
        """
        Get retailer ID by name, or create if it does not exist.
        
        This ensures each retailer is only stored once in the database.
        Used at the start of each scraping session.
        
        Args:
            name: Retailer name (e.g., 'walmart', 'ralphs')
            
        Returns:
            UUID of the retailer record
        """
        # Check if retailer already exists
        result = self.client.table('retailers').select('id').eq('name', name).execute()
        
        if result.data and len(result.data) > 0:
            return uuid.UUID(result.data[0]['id'])
        
        # Create new retailer record
        insert_data = {
            'name': name,
            'display_name': name.title(),
            'base_url': f'https://www.{name}.com',
            'requires_location': True
        }
        
        result = self.client.table('retailers').insert(insert_data).execute()
        return uuid.UUID(result.data[0]['id'])
    
    async def get_retailer_by_name(self, name: str) -> Optional[Dict]:
        """Get complete retailer record by name."""
        result = self.client.table('retailers').select('*').eq('name', name).execute()
        
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    
    # Search Run Operations
    
    async def create_search_run(self, query: str, retailer_id: uuid.UUID, 
                                zip_code: str) -> uuid.UUID:
        """
        Initialize a new search run for audit tracking.
        
        Tracks when scraping started, what was searched, and how many results.
        Useful for debugging and performance monitoring.
        
        Args:
            query: The search term (e.g., 'milk')
            retailer_id: UUID of the retailer being scraped
            zip_code: Location ZIP code for pricing context
            
        Returns:
            UUID of the search run record
        """
        normalized_query = query.lower().strip()
        
        result = self.client.table('search_runs').insert({
            'query': query,
            'normalized_query': normalized_query,
            'retailer_id': str(retailer_id),
            'zip_code': zip_code,
            'status': 'running',
            'results_count': 0,
            'started_at': datetime.utcnow().isoformat()
        }).execute()
        
        return uuid.UUID(result.data[0]['id'])
    
    async def complete_search_run(self, search_run_id: uuid.UUID, 
                                  count: int = 0, 
                                  error: Optional[str] = None):
        """
        Mark search run as completed or failed.
        
        Updates the search run with final count and timing.
        If error occurred, stores error message and marks as failed.
        """
        update_data = {
            'status': 'completed' if not error else 'failed',
            'results_count': count,
            'finished_at': datetime.utcnow().isoformat()
        }
        
        if error:
            update_data['error_message'] = error
        
        self.client.table('search_runs').update(update_data).eq('id', str(search_run_id)).execute()
    
    # Product Operations (Upsert Logic)
    
    async def upsert_product(self, product: ScrapedProduct, 
                            retailer_id: uuid.UUID) -> uuid.UUID:
        """
        Upsert product: update if exists, insert if new.
        
        Deduplication is based on the combination of retailer_id and product_url.
        This ensures same product from same retailer is not duplicated.
        
        If product exists, updates fields like price, image, etc.
        If new, inserts with first_seen_at timestamp.
        
        Args:
            product: Scraped product data from website
            retailer_id: UUID of the retailer
            
        Returns:
            UUID of the product record (existing or new)
        """
        product_url = str(product.product_url)
        
        # Check if product already exists for this retailer
        existing = self.client.table('products').select('id').eq(
            'retailer_id', str(retailer_id)
        ).eq('product_url', product_url).execute()
        
        # Prepare product data for storage
        product_data = {
            'retailer_id': str(retailer_id),
            'name': product.product_name,
            'normalized_name': product.normalized_name or product.product_name.lower(),
            'brand': product.brand,
            'size_raw': product.size_raw,
            'normalized_size': product.normalized_size,
            'product_url': product_url,
            'image_url': str(product.image_url) if product.image_url else None,
            'external_id': product.external_id,
            'last_updated_at': datetime.utcnow().isoformat()
        }
        
        if existing.data and len(existing.data) > 0:
            # Update existing product
            product_id = existing.data[0]['id']
            self.client.table('products').update(product_data).eq('id', product_id).execute()
            return uuid.UUID(product_id)
        else:
            # Insert new product
            product_data['first_seen_at'] = datetime.utcnow().isoformat()
            result = self.client.table('products').insert(product_data).execute()
            return uuid.UUID(result.data[0]['id'])
    
    async def get_product_by_url(self, retailer_id: uuid.UUID, 
                                  product_url: str) -> Optional[Dict]:
        """Get product by URL for deduplication checks."""
        result = self.client.table('products').select('*').eq(
            'retailer_id', str(retailer_id)
        ).eq('product_url', product_url).execute()
        
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    
    # Price Operations
    
    async def insert_price(self, product_id: uuid.UUID, 
                          product: ScrapedProduct,
                          search_run_id: uuid.UUID,
                          price_scope: str = "localized"):
        """
        Insert new price record.
        
        Prices are never updated, only inserted.
        This creates a time-series history of price changes.
        
        Args:
            product_id: UUID of the product
            product: Scraped product containing price data
            search_run_id: UUID of the search run for audit trail
            price_scope: Whether price is localized to ZIP or not
        """
        price_data = {
            'product_id': str(product_id),
            'regular_price': float(product.regular_price) if product.regular_price else None,
            'sale_price': float(product.sale_price) if product.sale_price else None,
            'unit_price': product.unit_price,
            'price_scope': price_scope,
            'scraped_at': product.scraped_at.isoformat(),
            'search_run_id': str(search_run_id)
        }
        
        self.client.table('prices').insert(price_data).execute()
    
    async def get_latest_price(self, product_id: uuid.UUID) -> Optional[Dict]:
        """Get most recent price for a product."""
        result = self.client.table('prices').select('*').eq(
            'product_id', str(product_id)
        ).order('scraped_at', desc=True).limit(1).execute()
        
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    
    # Query Operations
    
    async def get_products_by_search_run(self, search_run_id: uuid.UUID) -> List[Dict]:
        """Get all products with prices for a specific search run."""
        result = self.client.table('prices').select(
            '*, products(*)'
        ).eq('search_run_id', str(search_run_id)).execute()
        
        return result.data
    
    async def get_recent_searches(self, retailer: Optional[str] = None, 
                                  limit: int = 10) -> List[Dict]:
        """
        Get recent search runs for monitoring dashboard.
        
        Can filter by specific retailer or get all recent searches.
        """
        query = self.client.table('search_runs').select('*').order(
            'started_at', desc=True
        ).limit(limit)
        
        if retailer:
            # Join with retailers to filter by name
            retailer_data = await self.get_retailer_by_name(retailer)
            if retailer_data:
                query = query.eq('retailer_id', retailer_data['id'])
        
        result = query.execute()
        return result.data