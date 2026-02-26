"""
Supabase database operations with upsert logic and data integrity.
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
    - Get or create retailers
    - Upsert products (no duplicates)
    - Insert price history
    - Track search runs
    """
    
    def __init__(self):
        self.client: Client = create_client(settings.supabase_url, settings.supabase_key)
    
    # ==========================================
    # RETAILER OPERATIONS
    # ==========================================
    
    async def get_or_create_retailer(self, name: str) -> uuid.UUID:
        """
        Get retailer ID by name, or create if doesn't exist.
        
        Args:
            name: Retailer name ('walmart' or 'ralphs')
            
        Returns:
            UUID of retailer
        """
        # Try to get existing
        result = self.client.table('retailers').select('id').eq('name', name).execute()
        
        if result.data and len(result.data) > 0:
            return uuid.UUID(result.data[0]['id'])
        
        # Create new retailer
        insert_data = {
            'name': name,
            'display_name': name.title(),
            'base_url': f'https://www.{name}.com',
            'requires_location': True
        }
        
        result = self.client.table('retailers').insert(insert_data).execute()
        return uuid.UUID(result.data[0]['id'])
    
    async def get_retailer_by_name(self, name: str) -> Optional[Dict]:
        """Get retailer record by name."""
        result = self.client.table('retailers').select('*').eq('name', name).execute()
        
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    
    # ==========================================
    # SEARCH RUN OPERATIONS
    # ==========================================
    
    async def create_search_run(self, query: str, retailer_id: uuid.UUID, 
                                zip_code: str) -> uuid.UUID:
        """
        Initialize a new search run for audit tracking.
        
        Returns:
            UUID of search run record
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
        """Mark search run as completed or failed."""
        update_data = {
            'status': 'completed' if not error else 'failed',
            'results_count': count,
            'finished_at': datetime.utcnow().isoformat()
        }
        
        if error:
            update_data['error_message'] = error
        
        self.client.table('search_runs').update(update_data).eq('id', str(search_run_id)).execute()
    
    # ==========================================
    # PRODUCT OPERATIONS (UPSERT LOGIC)
    # ==========================================
    
    async def upsert_product(self, product: ScrapedProduct, 
                            retailer_id: uuid.UUID) -> uuid.UUID:
        """
        Upsert product - update if exists, insert if new.
        
        Uniqueness determined by: retailer_id + product_url
        
        Args:
            product: Scraped product data
            retailer_id: UUID of retailer
            
        Returns:
            UUID of product record
        """
        product_url = str(product.product_url)
        
        # Check if product exists
        existing = self.client.table('products').select('id').eq(
            'retailer_id', str(retailer_id)
        ).eq('product_url', product_url).execute()
        
        # Prepare data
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
            # Update existing
            product_id = existing.data[0]['id']
            self.client.table('products').update(product_data).eq('id', product_id).execute()
            return uuid.UUID(product_id)
        else:
            # Insert new
            product_data['first_seen_at'] = datetime.utcnow().isoformat()
            result = self.client.table('products').insert(product_data).execute()
            return uuid.UUID(result.data[0]['id'])
    
    async def get_product_by_url(self, retailer_id: uuid.UUID, 
                                  product_url: str) -> Optional[Dict]:
        """Get product by URL."""
        result = self.client.table('products').select('*').eq(
            'retailer_id', str(retailer_id)
        ).eq('product_url', product_url).execute()
        
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    
    # ==========================================
    # PRICE OPERATIONS
    # ==========================================
    
    async def insert_price(self, product_id: uuid.UUID, 
                          product: ScrapedProduct,
                          search_run_id: uuid.UUID,
                          price_scope: str = "localized"):
        """
        Insert price record (time-series data).
        
        We never update prices, always insert new records for history.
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
    
    # ==========================================
    # QUERY OPERATIONS
    # ==========================================
    
    async def get_products_by_search_run(self, search_run_id: uuid.UUID) -> List[Dict]:
        """Get all products with prices for a search run."""
        result = self.client.table('prices').select(
            '*, products(*)'
        ).eq('search_run_id', str(search_run_id)).execute()
        
        return result.data
    
    async def get_recent_searches(self, retailer: Optional[str] = None, 
                                  limit: int = 10) -> List[Dict]:
        """Get recent search runs for monitoring."""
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