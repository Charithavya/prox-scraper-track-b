"""
Pydantic models for data validation and serialization.
Defines the structure of all data flowing through the system.
"""

from pydantic import BaseModel, Field, HttpUrl, validator
from typing import Optional, List, Dict, Any
from datetime import datetime
from decimal import Decimal
from enum import Enum
import uuid
import re


# Enumerations for type safety and validation

class Retailer(str, Enum):
    """Supported retailers for scraping."""
    WALMART = "walmart"
    RALPHS = "ralphs"


class SearchStatus(str, Enum):
    """Possible states for a search operation."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PriceScope(str, Enum):
    """Indicates whether price is specific to location or general."""
    LOCALIZED = "localized"
    NON_LOCALIZED = "non_localized"


# Input models for API and CLI

class ProductInput(BaseModel):
    """
    Input parameters for product search.
    Used to validate incoming search requests.
    """
    
    query: str = Field(
        ..., 
        min_length=1, 
        max_length=255,
        description="Search query (e.g., 'tide pods')"
    )
    zip_code: str = Field(
        ..., 
        description="ZIP code for location context",
        pattern=r"^\d{5}(-\d{4})?$"  # Validates 90210 or 90210-1234 format
    )
    retailer: Retailer = Field(
        ..., 
        description="Target retailer to search"
    )
    max_pages: int = Field(
        default=2, 
        ge=1, 
        le=5,
        description="Maximum pages to scrape (1-5)"
    )
    
    @validator('query')
    def normalize_query(cls, v: str) -> str:
        """Normalize query by lowercasing and stripping whitespace."""
        return v.lower().strip()


# Core data model for scraped products

class ScrapedProduct(BaseModel):
    """
    Raw product data extracted from retailer website.
    Contains all fields that can be extracted, with optional fields for missing data.
    """
    
    # Required fields (must always be present)
    product_name: str = Field(..., description="Product name as shown on site")
    product_url: HttpUrl = Field(..., description="Direct URL to product page")
    retailer: Retailer = Field(..., description="Source retailer")
    scraped_at: datetime = Field(default_factory=datetime.utcnow)
    
    # Pricing fields (optional since some products may not display prices immediately)
    regular_price: Optional[Decimal] = Field(
        default=None, 
        description="Regular/non-sale price",
        ge=0
    )
    sale_price: Optional[Decimal] = Field(
        default=None, 
        description="Sale price if product is on sale",
        ge=0
    )
    unit_price: Optional[str] = Field(
        default=None, 
        description="Unit price string (e.g., '$0.15/oz')"
    )
    
    # Product details (optional)
    size_raw: Optional[str] = Field(
        default=None, 
        description="Size as shown (e.g., '31 ct', '64 fl oz')"
    )
    image_url: Optional[HttpUrl] = Field(
        default=None, 
        description="Product image URL"
    )
    external_id: Optional[str] = Field(
        default=None, 
        description="Retailer's product ID or SKU"
    )
    brand: Optional[str] = Field(
        default=None, 
        description="Extracted brand name"
    )
    
    # Normalized fields (computed during processing)
    normalized_name: Optional[str] = Field(
        default=None, 
        description="Cleaned and normalized product name"
    )
    normalized_size: Optional[Dict[str, Any]] = Field(
        default=None, 
        description="Parsed size with value and unit"
    )
    
    class Config:
        """Configuration for JSON serialization."""
        json_encoders = {
            Decimal: lambda v: float(v) if v is not None else None,
            datetime: lambda v: v.isoformat()
        }


# Response model for search results

class SearchResult(BaseModel):
    """
    Final search response returned to user or API.
    Contains metadata about the search and list of products.
    """
    
    search_run_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Database ID of this search run"
    )
    query: str = Field(..., description="Original search query")
    retailer: Retailer = Field(..., description="Retailer that was searched")
    zip_code: str = Field(..., description="ZIP code used for location")
    products: List[ScrapedProduct] = Field(
        default_factory=list,
        description="List of products found"
    )
    total_found: int = Field(
        default=0,
        description="Total number of products found"
    )
    cached: bool = Field(
        default=False,
        description="Whether results came from cache"
    )
    price_scope: PriceScope = Field(
        default=PriceScope.LOCALIZED,
        description="Whether prices are localized to ZIP code"
    )
    duration_seconds: Optional[float] = Field(
        default=None,
        description="Total time taken for search"
    )
    error: Optional[str] = Field(
        default=None,
        description="Error message if search failed"
    )


# Database record models for Supabase

class RetailerRecord(BaseModel):
    """Represents a retailer record in the database."""
    id: uuid.UUID
    name: str
    display_name: str
    base_url: str
    requires_location: bool
    created_at: datetime


class ProductRecord(BaseModel):
    """Represents a product record in the database."""
    id: uuid.UUID
    retailer_id: uuid.UUID
    external_id: Optional[str]
    name: str
    normalized_name: Optional[str]
    brand: Optional[str]
    size_raw: Optional[str]
    normalized_size: Optional[Dict[str, Any]]
    product_url: str
    image_url: Optional[str]
    category: Optional[str]
    first_seen_at: datetime
    last_updated_at: datetime


class PriceRecord(BaseModel):
    """Represents a price history record in the database."""
    id: uuid.UUID
    product_id: uuid.UUID
    regular_price: Optional[Decimal]
    sale_price: Optional[Decimal]
    unit_price: Optional[str]
    currency: str
    price_scope: str
    scraped_at: datetime
    search_run_id: Optional[uuid.UUID]


class SearchRunRecord(BaseModel):
    """Represents a search run audit record in the database."""
    id: uuid.UUID
    query: str
    normalized_query: Optional[str]
    retailer_id: Optional[uuid.UUID]
    zip_code: Optional[str]
    status: SearchStatus
    results_count: int
    started_at: datetime
    finished_at: Optional[datetime]
    error_message: Optional[str]
    metadata: Optional[Dict[str, Any]]