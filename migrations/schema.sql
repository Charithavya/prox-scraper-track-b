-- Database schema for Prox Product Scraper
-- This schema supports multi-retailer product tracking with price history

-- Retailers table
-- Stores unique retailer information (Walmart, Ralphs, etc.)
-- Each retailer is created once and referenced by products
CREATE TABLE retailers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) UNIQUE NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Products table
-- Stores product information with deduplication by URL
-- Normalized fields support consistent searching across retailers
CREATE TABLE products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    retailer_id UUID REFERENCES retailers(id),
    external_id VARCHAR(255),
    name VARCHAR(500) NOT NULL,
    normalized_name VARCHAR(500),
    product_url TEXT UNIQUE NOT NULL,
    image_url TEXT,
    size_raw VARCHAR(100),
    normalized_size VARCHAR(100),
    brand VARCHAR(100),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Prices table
-- Tracks price history over time
-- Each scrape creates a new price record linked to the product
CREATE TABLE prices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id UUID REFERENCES products(id),
    regular_price NUMERIC(10,2),
    sale_price NUMERIC(10,2),
    unit_price VARCHAR(50),
    currency VARCHAR(3) DEFAULT 'USD',
    price_scope VARCHAR(50) DEFAULT 'localized',
    scraped_at TIMESTAMP DEFAULT NOW()
);

-- Search runs table
-- Logs each scraping operation for monitoring and debugging
-- Tracks performance and errors per query
CREATE TABLE search_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    query VARCHAR(255) NOT NULL,
    retailer_id UUID REFERENCES retailers(id),
    zip_code VARCHAR(10),
    products_found INTEGER DEFAULT 0,
    error_message TEXT,
    started_at TIMESTAMP DEFAULT NOW(),
    finished_at TIMESTAMP
);