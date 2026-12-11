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
    partner_columns = {row[1] for row in db.execute("PRAGMA table_info(active_partners)")}
    for field in ("url", "logo_url", "description", "ships_to", "product_feed", "premium_advertiser",
                  "dsa", "dsa_specs", "media_opt_report", "cross_device_tracking", "deep_links", "itp_compliant", "network_id"):
        if field not in partner_columns:
            db.execute(f"ALTER TABLE active_partners ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    db.execute("""
        CREATE TABLE IF NOT EXISTS advertiser_profiles (
            network TEXT NOT NULL, merchant_id TEXT NOT NULL, network_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '', logo_url TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            ships_to TEXT NOT NULL DEFAULT '', product_feed TEXT NOT NULL DEFAULT '', premium_advertiser TEXT NOT NULL DEFAULT '',
            dsa TEXT NOT NULL DEFAULT '', dsa_specs TEXT NOT NULL DEFAULT '', media_opt_report TEXT NOT NULL DEFAULT '',
            cross_device_tracking TEXT NOT NULL DEFAULT '', deep_links TEXT NOT NULL DEFAULT '', itp_compliant TEXT NOT NULL DEFAULT '',
            profile_data TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (network, network_id, merchant_id)
        )
    """)
    if "network_id" not in {row[1] for row in db.execute("PRAGMA table_info(advertiser_profiles)")}:
        db.execute("ALTER TABLE advertiser_profiles ADD COLUMN network_id TEXT NOT NULL DEFAULT ''")
    if "profile_data" not in {row[1] for row in db.execute("PRAGMA table_info(advertiser_profiles)")}:
        db.execute("ALTER TABLE advertiser_profiles ADD COLUMN profile_data TEXT NOT NULL DEFAULT ''")
    db.execute("""
        CREATE TABLE IF NOT EXISTS advertiser_contacts (
            network TEXT NOT NULL, merchant_id TEXT NOT NULL, contact_name TEXT NOT NULL DEFAULT '',
            network_id TEXT NOT NULL DEFAULT '', contact_job_title TEXT NOT NULL DEFAULT '', contact_email TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '', contact_country TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (network, network_id, merchant_id)
        )
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(storefront_items)")}
    for field in ("sku", "source_updated_at", "sale_price"):
        if field not in columns:
            db.execute(f"ALTER TABLE storefront_items ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    for table in ("advertiser_profiles", "advertiser_contacts"):
        if "network_id" not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN network_id TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_mid_sku ON products(mid, sku)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_storefront_mid_sku ON storefront_items(network, merchant_id, sku)")
    sync_advertiser_profiles(db)
    backfill_partner_profiles(db)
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


def profile_description(row):
    provided = " ".join((row.get("description") or row.get("short_description") or "").split())
    if provided:
        return provided[:500]
    features = []
    if str(row.get("product_feed", "")).lower() == "true":
        features.append("есть товарный фид")
    countries = [value.strip() for value in (row.get("ships_to") or "").split("|") if value.strip()]
    if countries:
        preview = ", ".join(countries[:5])
        if len(countries) > 5:
            preview += f" и ещё {len(countries) - 5}"
        features.append(f"доставка: {preview}")
    return ("Партнёр Rakuten" + (" · " + " · ".join(features) if features else ""))[:500]


def sync_advertiser_profiles(db, csv_path=None):
    """Import public advertiser metadata and keep contact data in a separate table."""
    root = Path(__file__).resolve().parent / "data"
    path = Path(csv_path) if csv_path else root / "advertisers.public-profiles.csv"
    if not path.is_file() and not csv_path:
        path = root / "advertisers.private-source.csv"
    if not path.is_file() and not csv_path:
        path = root / "advertisers.csv"
    if not path.is_file():
        return 0
    public_fields = ("url", "logo_url", "description", "ships_to", "product_feed", "premium_advertiser",
                     "dsa", "dsa_specs", "media_opt_report", "cross_device_tracking", "deep_links", "itp_compliant")
    contact_fields = ("contact_name", "contact_job_title", "contact_email", "contact_phone", "contact_country")
    count = 0
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            network_id = (row.get("network") or "").strip()
            network = "rakuten"
            mid = (row.get("advertiser_id") or "").strip()
            name = " ".join((row.get("name") or "").split())
            if not network_id.isascii() or not network_id.isdecimal() or not mid.isascii() or not mid.isdecimal() or not name:
                continue
            values = {key: " ".join((row.get(key) or "").split()) for key in public_fields}
            values["url"] = original_url(values["url"]) if values["url"] else ""
            logo = original_url(values["logo_url"]) if values["logo_url"] else ""
            values["logo_url"] = logo if logo.startswith("https://") else ""
            values["description"] = profile_description({**row, **values})
            db.execute("""
                INSERT INTO advertiser_profiles
                    (network, merchant_id, network_id, name, url, logo_url, description, ships_to, product_feed,
                     premium_advertiser, dsa, dsa_specs, media_opt_report, cross_device_tracking, deep_links, itp_compliant)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(network, network_id, merchant_id) DO UPDATE SET
                    network_id=excluded.network_id, name=excluded.name,
                    url=CASE WHEN excluded.url!='' THEN excluded.url ELSE advertiser_profiles.url END,
                    logo_url=CASE WHEN excluded.logo_url!='' THEN excluded.logo_url ELSE advertiser_profiles.logo_url END,
                    description=CASE WHEN excluded.description!='' THEN excluded.description ELSE advertiser_profiles.description END,
                    ships_to=CASE WHEN excluded.ships_to!='' THEN excluded.ships_to ELSE advertiser_profiles.ships_to END,
                    product_feed=CASE WHEN excluded.product_feed!='' THEN excluded.product_feed ELSE advertiser_profiles.product_feed END,
                    premium_advertiser=CASE WHEN excluded.premium_advertiser!='' THEN excluded.premium_advertiser ELSE advertiser_profiles.premium_advertiser END,
                    dsa=CASE WHEN excluded.dsa!='' THEN excluded.dsa ELSE advertiser_profiles.dsa END,
                    dsa_specs=CASE WHEN excluded.dsa_specs!='' THEN excluded.dsa_specs ELSE advertiser_profiles.dsa_specs END,
                    media_opt_report=CASE WHEN excluded.media_opt_report!='' THEN excluded.media_opt_report ELSE advertiser_profiles.media_opt_report END,
                    cross_device_tracking=CASE WHEN excluded.cross_device_tracking!='' THEN excluded.cross_device_tracking ELSE advertiser_profiles.cross_device_tracking END,
                    deep_links=CASE WHEN excluded.deep_links!='' THEN excluded.deep_links ELSE advertiser_profiles.deep_links END,
                    itp_compliant=CASE WHEN excluded.itp_compliant!='' THEN excluded.itp_compliant ELSE advertiser_profiles.itp_compliant END
            """, (network, mid, network_id, name, values["url"], values["logo_url"], values["description"],
                  values["ships_to"], values["product_feed"], values["premium_advertiser"], values["dsa"],
                  values["dsa_specs"], values["media_opt_report"], values["cross_device_tracking"],
                  values["deep_links"], values["itp_compliant"]))
            count += 1
    contact_path = root / "advertisers.private-source.csv"
    if contact_path.is_file():
        with contact_path.open("r", encoding="utf-8-sig", newline="") as stream:
            contact_rows = csv.DictReader(stream)
            for row in contact_rows:
                network_id = (row.get("network") or "").strip()
                mid = (row.get("advertiser_id") or "").strip()
                if not network_id.isascii() or not network_id.isdecimal() or not mid.isascii() or not mid.isdecimal():
                    continue
                contacts = {key: " ".join((row.get(key) or "").split()) for key in contact_fields}
                if not any(contacts.values()):
                    continue
                db.execute("""
                    INSERT INTO advertiser_contacts
                    (network, merchant_id, network_id, contact_name, contact_job_title, contact_email, contact_phone, contact_country)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(network, network_id, merchant_id) DO UPDATE SET
                        contact_name=excluded.contact_name, contact_job_title=excluded.contact_job_title,
                        contact_email=excluded.contact_email, contact_phone=excluded.contact_phone,
                        contact_country=excluded.contact_country
                """, (network, mid, network_id, *(contacts[key] for key in contact_fields)))
    return count


def backfill_partner_profiles(db):
    """Attach cached advertiser logo and public profile fields to current feed partners."""
    partners = {(row[0], row[1]) for row in db.execute("""
        SELECT merchant_id, network_id FROM active_partners WHERE network='rakuten'
        UNION SELECT DISTINCT merchant_id, '' FROM storefront_items WHERE network='rakuten' AND source='product-catalog'
        UNION SELECT DISTINCT mid, network FROM products WHERE mid!=''
    """)}
    for mid, network_id in partners:
        profile = db.execute("""
            SELECT network_id, name, url, logo_url, description, ships_to, product_feed,
                   premium_advertiser, dsa, dsa_specs, media_opt_report, cross_device_tracking,
                   deep_links, itp_compliant
            FROM advertiser_profiles WHERE network='rakuten' AND merchant_id=?
                AND (?='' OR network_id=?) ORDER BY network_id LIMIT 1
        """, (mid, network_id, network_id)).fetchone()
        if not profile:
            continue
        db.execute("""
            INSERT INTO active_partners (network, merchant_id, network_id, name, category, advertiser_status)
            VALUES ('rakuten', ?, ?, ?, '', 'unverified') ON CONFLICT(network, merchant_id) DO NOTHING
        """, (mid, profile[0], profile[1]))
        db.execute("""
            UPDATE active_partners SET name=?, network_id=?, url=?, logo_url=?, description=?, ships_to=?, product_feed=?,
                premium_advertiser=?, dsa=?, dsa_specs=?, media_opt_report=?, cross_device_tracking=?, deep_links=?, itp_compliant=?
            WHERE network='rakuten' AND merchant_id=?
        """, (*profile, mid))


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
        backfill_partner_profiles(db)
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
