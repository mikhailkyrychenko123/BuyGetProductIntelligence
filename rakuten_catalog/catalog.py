"""Shared storefront records and Rakuten text feed ingestion."""

import csv
import gzip
import hashlib
import re
from datetime import datetime, timezone
from decimal import Decimal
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


def catalog_price(value):
    amount = value.strip().replace(",", ".")
    return amount if re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,4})?", amount) else ""


def init_catalog(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rakuten_product_history (
        merchant_id TEXT NOT NULL, item_id TEXT NOT NULL, observed_at TEXT NOT NULL,
        sku TEXT NOT NULL, title TEXT NOT NULL, change_type TEXT NOT NULL,
        before_value TEXT, after_value TEXT,
        PRIMARY KEY (merchant_id, item_id, observed_at, change_type)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS rakuten_snapshot_state (
        merchant_id TEXT PRIMARY KEY, observed_at TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS rakuten_history_recent ON rakuten_product_history(merchant_id, observed_at DESC)")
    db.execute("""
        CREATE TABLE IF NOT EXISTS catalog_product_details (
            network TEXT NOT NULL, merchant_id TEXT NOT NULL, source TEXT NOT NULL, item_id TEXT NOT NULL,
            brand TEXT NOT NULL, description TEXT NOT NULL,
            PRIMARY KEY(network, merchant_id, source, item_id)
        )
    """)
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
    for field in ("sku", "source_updated_at", "sale_price"):
        if field not in columns:
            db.execute(f"ALTER TABLE storefront_items ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_mid_sku ON products(mid, sku)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_storefront_mid_sku ON storefront_items(network, merchant_id, sku)")
    db.execute("DROP VIEW IF EXISTS storefront")
    db.execute("""
        CREATE VIEW storefront AS
        SELECT i.network, i.merchant_id, i.source, i.kind, i.item_id, i.title, i.category,
               i.affiliate_url, i.image_url, i.impression_url,
               COALESCE(NULLIF(p.saleprice_value, ''), NULLIF(p.price_value, ''), NULLIF(i.sale_price, ''), i.price) AS price,
               CASE WHEN p.saleprice_value != '' THEN COALESCE(NULLIF(p.saleprice_currency, ''), NULLIF(p.price_currency, ''), i.currency)
                    WHEN p.price_value != '' THEN COALESCE(NULLIF(p.price_currency, ''), i.currency) ELSE i.currency END AS currency,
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
               CASE WHEN p.saleprice_value != '' THEN COALESCE(NULLIF(p.saleprice_currency, ''), p.price_currency) ELSE p.price_currency END,
               COALESCE(json_extract(p.raw_json, '$.availability'), '')
        FROM products p
        WHERE NOT EXISTS (
            SELECT 1 FROM storefront_items i
            WHERE i.network = 'rakuten' AND i.merchant_id = p.mid AND i.kind = 'product'
                AND (p.sku = '' OR i.sku = p.sku)
        )
    """)


def import_text_feed(db, path, *, skip_current=False):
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
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        latest = db.execute("""SELECT MAX(stamp) FROM (
            SELECT julianday(observed_at) AS stamp FROM rakuten_snapshot_state WHERE merchant_id=?
            UNION ALL SELECT MAX(julianday(source_updated_at)) FROM storefront_items
            WHERE network='rakuten' AND merchant_id=? AND source='product-catalog'
        )""", (mid, mid)).fetchone()[0]
        if skip_current and latest is not None and db.execute("SELECT julianday(?) <= ?", (timestamp, latest)).fetchone()[0]:
            return mid, None
        if latest is not None and db.execute("SELECT julianday(?) < ?", (timestamp, latest)).fetchone()[0]:
            raise ValueError(f"MID {mid}: the imported snapshot is newer than this file")
        db.execute("DROP TABLE IF EXISTS temp.previous_rakuten_products")
        db.execute("""CREATE TEMP TABLE previous_rakuten_products AS
            SELECT item_id, sku, title, price, sale_price, currency, availability FROM storefront_items
            WHERE network='rakuten' AND merchant_id=? AND source='product-catalog'""", (mid,))
        db.execute("DELETE FROM storefront_items WHERE network='rakuten' AND merchant_id=? AND source='product-catalog'", (mid,))
        db.execute("DELETE FROM catalog_product_details WHERE network='rakuten' AND merchant_id=? AND source='product-catalog'", (mid,))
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
            retail = catalog_price(row[13])
            sale = catalog_price(row[12])
            if not retail or (sale and Decimal(sale) >= Decimal(retail)):
                sale = ""
            db.execute("""
                INSERT OR REPLACE INTO storefront_items
                    (network, merchant_id, source, kind, item_id, title, category, affiliate_url,
                     image_url, impression_url, price, currency, availability, sku, source_updated_at, sale_price)
                VALUES ('rakuten', ?, 'product-catalog', 'product', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (mid, item_id, row[1], row[3], row[5], original_url(row[6]),
                  original_url(row[27]), retail, row[25], row[22], row[2], timestamp, sale))
            if mid in ("44432", "54021"):
                description = " ".join(row[8].split())[:2000]
                db.execute("INSERT OR REPLACE INTO catalog_product_details VALUES ('rakuten', ?, 'product-catalog', ?, ?, ?)",
                           (mid, item_id, row[16], description))
            count += 1
        if trailer != count:
            raise ValueError("Feed count does not match trailer")
        record_rakuten_changes(db, mid, timestamp)
        db.execute("INSERT OR REPLACE INTO rakuten_snapshot_state VALUES (?, ?)", (mid, timestamp))
        db.execute("""INSERT OR IGNORE INTO active_partners(network, merchant_id, name, category, advertiser_status)
            VALUES ('rakuten', ?, ?, '', 'unverified')""", (mid, f"Rakuten advertiser {mid}"))
    return mid, count


def record_rakuten_changes(db, mid, timestamp):
    db.execute("""INSERT OR IGNORE INTO rakuten_product_history
        WITH current AS (
            SELECT item_id, sku, title, price, sale_price, currency, availability FROM storefront_items
            WHERE network='rakuten' AND merchant_id=:mid AND source='product-catalog'
        ), changes(item_id, sku, title, change_type, before_value, after_value) AS (
            SELECT n.item_id, n.sku, n.title, 'added', NULL, NULL FROM current n
            LEFT JOIN previous_rakuten_products o USING(item_id) WHERE o.item_id IS NULL
            UNION ALL
            SELECT o.item_id, o.sku, o.title, 'removed', NULL, NULL FROM previous_rakuten_products o
            LEFT JOIN current n USING(item_id) WHERE n.item_id IS NULL
            UNION ALL
            SELECT n.item_id, n.sku, n.title, 'price',
                json_object('retail', o.price, 'sale', o.sale_price, 'currency', o.currency),
                json_object('retail', n.price, 'sale', n.sale_price, 'currency', n.currency)
            FROM current n JOIN previous_rakuten_products o USING(item_id)
            WHERE (o.price, o.sale_price, o.currency) != (n.price, n.sale_price, n.currency)
            UNION ALL
            SELECT n.item_id, n.sku, n.title, 'availability', o.availability, n.availability
            FROM current n JOIN previous_rakuten_products o USING(item_id)
            WHERE lower(trim(o.availability)) != lower(trim(n.availability))
        )
        SELECT :mid, item_id, :stamp, sku, title, change_type, before_value, after_value FROM changes
    """, {"mid": mid, "stamp": timestamp})
    db.execute("DROP TABLE temp.previous_rakuten_products")
