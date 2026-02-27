"""
Configuration management using Pydantic Settings.
Loads from environment variables and .env file.
"""

import os
from functools import lru_cache
from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # ==========================================
    # SUPABASE CONFIGURATION
    # ==========================================
    supabase_url: str = Field(..., description="Supabase project URL")
    supabase_key: str = Field(..., description="Supabase anon/public key")
    
    # ==========================================
    # REDIS CONFIGURATION
    # ==========================================
    redis_url: str = Field(default="redis://localhost:6379", description="Redis connection URL")
    redis_token: Optional[str] = Field(default=None, description="Redis auth token (for Upstash)")
    
    # ==========================================
    # PROXY CONFIGURATION (Oxylabs)
    # ==========================================
    oxylabs_user: Optional[str] = Field(default=None, description="Oxylabs username")
    oxylabs_pass: Optional[str] = Field(default=None, description="Oxylabs password")
    use_proxy: bool = Field(default=False, description="Enable proxy usage")
    
    # ==========================================
    # SCRAPING CONFIGURATION
    # ==========================================
    # Match your .env file exactly:
    max_concurrent: int = Field(default=3, description="Max concurrent scrapes per retailer")
    cache_ttl: int = Field(default=3600, description="Cache TTL in seconds (1 hour)")  # Changed from cache_ttl_seconds
    request_timeout: int = Field(default=30000, description="Page load timeout in milliseconds")
    max_retries: int = Field(default=3, description="Max retry attempts for failed requests")
    
    # ==========================================
    # RATE LIMITING
    # ==========================================
    req_per_min: int = Field(default=10, description="Max requests per minute per retailer")  # Changed from requests_per_minute
    
    # ==========================================
    # DEBUGGING
    # ==========================================
    headless: bool = Field(default=True, description="Run browser in headless mode")
    slow_mo: Optional[int] = Field(default=None, description="Slow down operations by N milliseconds (for debugging)")
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False  # Allows SUPABASE_URL or supabase_url


@lru_cache()
def get_settings() -> Settings:
    """
    Get cached settings instance.
    Uses lru_cache to avoid reloading .env file on every call.
    """
    return Settings()


# Export for easy importing
settings = get_settings()