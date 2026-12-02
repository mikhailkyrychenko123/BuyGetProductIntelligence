"""Shared storefront records and Rakuten text feed ingestion."""

import csv
import gzip
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def original_url(value):
    if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
        return ""
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username else ""
    except ValueError:
        return ""


def init_catalog(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS storefront_items (
            network TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            source TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('product', 'text', 'banner')),
            item_id TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            affiliate_url TEXT NOT NULL,
            image_url TEXT NOT NULL DEFAULT '',
            impression_url TEXT NOT NULL DEFAULT '',
            price TEXT NOT NULL DEFAULT '',
            currency TEXT NOT NULL DEFAULT '',
            availability TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (network, merchant_id, source, kind, item_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS active_partners (
            network TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (network, merchant_id)
        )
    """)
    if "advertiser_status" not in {row[1] for row in db.execute("PRAGMA table_info(active_partners)")}:
        db.execute("ALTER TABLE active_partners ADD COLUMN advertiser_status TEXT NOT NULL DEFAULT 'active'")
    columns = {row[1] for row in db.execute("PRAGMA table_info(storefront_items)")}
    for field in ("sku", "source_updated_at"):
        if field not in columns:
            db.execute(f"ALTER TABLE storefront_items ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_mid_sku ON products(mid, sku)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_storefront_mid_sku ON storefront_items(network, merchant_id, sku)")
    db.execute("DROP VIEW IF EXISTS storefront")
    db.execute("""
        CREATE VIEW storefront AS
        SELECT i.network, i.merchant_id, i.source, i.kind, i.item_id, i.title, i.category,
               i.affiliate_url, i.image_url, i.impression_url,
               COALESCE(NULLIF(p.saleprice_value, ''), NULLIF(p.price_value, ''), i.price) AS price,
               CASE WHEN p.saleprice_value != '' THEN p.saleprice_currency
                    WHEN p.price_value != '' THEN p.price_currency ELSE i.currency END AS currency,
               COALESCE(NULLIF(json_extract(p.raw_json, '$.availability'), ''), i.availability) AS availability
        FROM storefront_items i
        LEFT JOIN products p ON i.network='rakuten' AND i.source='product-catalog'
            AND i.sku != '' AND p.mid=i.merchant_id AND p.sku=i.sku AND p.updated_at > i.source_updated_at
            AND (SELECT COUNT(*) FROM products a WHERE a.mid=p.mid AND a.sku=p.sku)=1
            AND (SELECT COUNT(*) FROM storefront_items b
                 WHERE b.network=i.network AND b.merchant_id=i.merchant_id AND b.sku=i.sku)=1
        UNION ALL
        SELECT 'rakuten', p.mid, 'product-search', 'product', p.linkid || ':' || p.sku,
               p.productname, p.category_primary, p.linkurl, p.imageurl, '',
               COALESCE(NULLIF(p.saleprice_value, ''), p.price_value),
               CASE WHEN p.saleprice_value != '' THEN p.saleprice_currency ELSE p.price_currency END,
               COALESCE(json_extract(p.raw_json, '$.availability'), '')
        FROM products p
        WHERE NOT EXISTS (
            SELECT 1 FROM storefront_items i
            WHERE i.network = 'rakuten' AND i.merchant_id = p.mid AND i.kind = 'product'
                AND (p.sku = '' OR i.sku = p.sku)
        )
    """)


def import_text_feed(db, path):
    """Replace one merchant's full Product Catalog snapshot in a transaction."""
    path = Path(path)
    if not path.name.endswith(("_mp.txt", "_mp.txt.gz")):
        raise ValueError("Expected a full Rakuten MID_SID_mp.txt[.gz] feed")
    open_feed = gzip.open if path.suffix == ".gz" else open
    with open_feed(path, "rt", encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter="|", strict=True)
        header = next(rows, [])
        mid = header[1] if len(header) >= 4 and header[0] == "HDR" else ""
        if not mid.isascii() or not mid.isdecimal() or mid != path.name.split("_", 1)[0]:
            raise ValueError("Invalid feed header or merchant ID")
        timestamp = datetime.strptime(header[3].strip(), "%m/%d/%Y %H:%M:%S").replace(tzinfo=timezone.utc).isoformat()
        db.execute("DELETE FROM storefront_items WHERE network='rakuten' AND merchant_id=? AND source='product-catalog'", (mid,))
        count = 0
        trailer = None
        for row in rows:
            if not row:
                continue
            if trailer is not None:
                raise ValueError("Unexpected data after feed trailer")
            if row[0] == "TRL" and len(row) == 2:
                trailer = int(row[1])
                continue
            if len(row) < 28 or not row[1] or not original_url(row[5]):
                raise ValueError(f"Invalid product record {count + 1}")
            item_id = row[0] if row[0] else hashlib.sha256(repr((row[2], row[5])).encode()).hexdigest()
            db.execute("""
                INSERT OR REPLACE INTO storefront_items
                    (network, merchant_id, source, kind, item_id, title, category, affiliate_url,
                     image_url, impression_url, price, currency, availability, sku, source_updated_at)
                VALUES ('rakuten', ?, 'product-catalog', 'product', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (mid, item_id, row[1], row[3], row[5], original_url(row[6]),
                  original_url(row[27]), row[13], row[25], row[22], row[2], timestamp))
            count += 1
        if trailer != count:
            raise ValueError("Feed count does not match trailer")
    return mid, count
