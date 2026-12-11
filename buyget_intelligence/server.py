"""Local BuyGet Intelligence API and merchant console."""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import webbrowser
import zipfile
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from xml.etree.ElementTree import ParseError
from partner_refresh import PartnerRefresh
import rakuten_reports
import store_network
import operator_console
from rakuten_workspace import (
    active_partners as read_rakuten_partners, advertiser_profile as read_advertiser_profile,
    directory as rakuten_directory, feed_dates, init_workspace, private_catalog, unpack_relationships,
)
from rakuten_promotions import giftcard_coupon_candidates
from scenarios import (
    CA_GIFTS, CATALOG_FEATURES, DEFAULT_OCCASIONS, MAX_OCCASIONS, SCENARIOS, US_GIFTS,
    catalog_scenarios, folded, gift_group, redemption_details, scenario_terms,
)
from thumbnails import thumbnail

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from rakuten_catalog import cj_advertisers, cj_feed

DB = Path(os.environ.get("BUYGET_DB", ROOT / "intelligence.sqlite3"))
CATALOG = Path(os.environ.get("BUYGET_CATALOG_DB", ROOT.parent / "rakuten_catalog/data/rakuten_catalog.sqlite3"))
PARTNER_REFRESH = PartnerRefresh(CATALOG)
ADMIN_TOKEN = os.environ.get("BUYGET_ADMIN_TOKEN", "")
BROWSER_EVENTS = {
    "page_viewed", "page_engagement", "scroll_depth", "product_action", "search_results_viewed",
    "product_viewed", "widget_impression", "offer_impression", "offer_clicked",
    "bundle_impression", "bundle_opened", "collection_item_saved", "collection_item_removed",
    "product_added_to_cart", "product_removed_from_cart", "checkout_started",
}
BROWSER_EVENTS.update({"scenario_selected", "offer_variant_selected", "offer_terms_opened", "collection_opened",
                       "collection_checkout_clicked", "own_item_saved", "own_item_removed", "bundle_closed",
                       "carousel_slide_viewed", "offer_terms_source_clicked", "offer_promotion_opened",
                       "collection_store_item_clicked", "cart_quantity_changed"})
SERVER_EVENTS = {"purchase_completed"}
PAGE_EVENTS = {"page_viewed", "page_engagement", "scroll_depth", "search_results_viewed", "checkout_started",
               "collection_opened", "retailer_tabs_requested"}
BROWSER_EVENTS.add("retailer_tabs_requested")
PRODUCT_ACTIONS = {"image_opened", "video_played", "variant_selected", "description_opened",
                   "specifications_opened", "reviews_opened", "wishlist_added", "wishlist_removed", "share_clicked"}
ID = re.compile(r"[A-Za-z0-9_.:@-]{1,160}\Z")
PRODUCT_ID = re.compile(r"[^\x00-\x1f\x7f]{1,160}\Z")
MONEY = re.compile(r"\d{1,12}(?:\.\d{1,4})?\Z")


def connect(path=DB):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize(base, demo_affiliates=True):
    with closing(connect()) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sites (
                site_id TEXT PRIMARY KEY, settings TEXT NOT NULL, server_key TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS events (
                site_id TEXT NOT NULL, event_id TEXT NOT NULL, event_type TEXT NOT NULL,
                session_id TEXT NOT NULL, product_id TEXT NOT NULL, received_at INTEGER NOT NULL,
                source TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(site_id, event_id)
            );
            CREATE INDEX IF NOT EXISTS events_by_site_date ON events(site_id, received_at);
            CREATE INDEX IF NOT EXISTS events_by_site_product_date ON events(site_id, product_id, received_at);
            CREATE TABLE IF NOT EXISTS purchases (
                site_id TEXT NOT NULL, order_id TEXT NOT NULL, PRIMARY KEY(site_id, order_id)
            );
            CREATE TABLE IF NOT EXISTS merchant_access (
                site_id TEXT PRIMARY KEY REFERENCES sites(site_id), token_hash TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS self_service_stores (
                site_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS operator_password (
                id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, digest BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS gift_promotions (
                offer_id TEXT PRIMARY KEY, label TEXT NOT NULL, code TEXT NOT NULL,
                starts_at INTEGER NOT NULL, ends_at INTEGER NOT NULL, restrictions TEXT NOT NULL,
                source_url TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS storefront_product_pages (
                site_id TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY(site_id,path),
                FOREIGN KEY(site_id) REFERENCES sites(site_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS product_page_checks (
                site_id TEXT NOT NULL, path TEXT NOT NULL, challenge_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL, checked_at INTEGER, result TEXT,
                PRIMARY KEY(site_id, path)
            );
            CREATE TABLE IF NOT EXISTS connection_checks (
                site_id TEXT PRIMARY KEY, challenge_hash TEXT NOT NULL, expires_at INTEGER NOT NULL,
                checked_at INTEGER, result TEXT
            );
        """)
        init_workspace(db)
        rakuten_reports.initialize(db)
        store_network.initialize(db)
        operator_console.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS occasion_overrides (
            scenario TEXT PRIMARY KEY, label TEXT NOT NULL, enabled INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS custom_occasions (
            id TEXT PRIMARY KEY, label TEXT NOT NULL, terms TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS occasion_defaults (
            id INTEGER PRIMARY KEY CHECK(id=1), selection TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS connected_products (
            site_id TEXT NOT NULL, product_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
            image TEXT NOT NULL, price TEXT NOT NULL, currency TEXT NOT NULL, seen INTEGER NOT NULL,
            widget INTEGER NOT NULL DEFAULT 1, analytics INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(site_id, product_id))""")
        demo_settings = {
            "origin": base, "platform": "auto", "mount": "#buyget-offers",
            "enabled": demo_affiliates, "preview": True, "limit": 12,
            "merchants": ["rakuten:" + mid for mid in ("44432", "54021", "54013", "54182", "54276", "54389", "54390")],
            "rules": {"demo-gift": {"title": "Explore partner picks", "keywords": "", "bundle": True}},
        }
        db.execute("INSERT OR IGNORE INTO sites(site_id, settings) VALUES ('local-demo', ?)", (json.dumps(demo_settings),))
        db.execute("UPDATE sites SET settings=json_set(settings, '$.origin', ?) WHERE site_id='local-demo'", (base,))


def operator_password_matches(password, record):
    if record:
        if not 16 <= len(password) <= 256:
            return False
        digest = hashlib.scrypt(password.encode(), salt=record["salt"], n=16384, r=8, p=1)
        return hmac.compare_digest(digest, record["digest"])
    return bool(ADMIN_TOKEN) and hmac.compare_digest(password.encode(), ADMIN_TOKEN.encode())


def clean_widget_appearance(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid widget appearance")
    result = {}
    for key, bounds in {"heading_size": (12, 36), "text_size": (10, 22),
                        "gap": (4, 28), "radius": (0, 24), "padding": (0, 32)}.items():
        number = value.get(key)
        if number is None:
            continue
        if type(number) is not int or not bounds[0] <= number <= bounds[1]:
            raise ValueError("Widget size is outside the available range")
        result[key] = number
    for key in ("text", "muted", "accent", "card", "border", "button_background", "background"):
        color = value.get(key)
        if color is None:
            continue
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Choose valid widget colors")
        result[key] = color
    return result


def clean_settings(body, extra_scenarios=()):
    origin = body.get("origin", "")
    parsed = urlsplit(origin)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Enter an origin without a trailing slash, path or parameters")
    platform = body.get("platform", "auto")
    if platform not in ("auto", "woocommerce", "custom", "shopify"):
        raise ValueError("Unknown platform")
    layout = body.get("layout", "carousel")
    if layout not in ("carousel", "comparison", "bundle", "strip"):
        raise ValueError("Choose a supported offer layout")
    columns = body.get("offer_columns") or 0
    if str(columns) not in ("0", "1", "2", "3", "4"):
        raise ValueError("Choose between one and four columns, or use the platform default.")
    merchants = body.get("merchants", [])
    if not isinstance(merchants, list) or len(merchants) > 100 or any(not isinstance(mid, str) or not re.fullmatch(r"(?:(?:rakuten|cj):)?[0-9]{1,20}", mid) for mid in merchants):
        raise ValueError("Enter valid partner IDs")
    rules = body.get("rules", {})
    if not isinstance(rules, dict) or len(rules) > 500:
        raise ValueError("Rules must be a JSON object keyed by product ID")
    default_rule = body.get("default_rule")
    rule_values = [*rules.values(), default_rule] if default_rule is not None else rules.values()
    if any(not PRODUCT_ID.fullmatch(key) for key in rules):
        raise ValueError("Check the product ID")
    for rule in rule_values:
        if not isinstance(rule, dict) or any(
            not isinstance(rule.get(field, ""), str) or len(rule.get(field, "")) > 120 for field in ("title", "keywords")
        ) or not isinstance(rule.get("bundle", False), bool):
            raise ValueError("Check the rule title, keywords and bundle flag")
    merchants = list(dict.fromkeys(value if ":" in value else "rakuten:" + value for value in merchants))
    disabled = body.get("disabled_partners", [])
    if not isinstance(disabled, list) or any(not isinstance(value, str) or value not in merchants for value in disabled):
        raise ValueError("Only approved catalogs can be toggled")
    selected = body.get("selected_scenarios", list(DEFAULT_OCCASIONS))
    if not isinstance(selected, list) or len(selected) > MAX_OCCASIONS or any(
        not isinstance(key, str) or (key not in SCENARIOS and key not in extra_scenarios) for key in selected
    ):
        raise ValueError("Choose valid occasion scenarios")
    market = body.get("market", "")
    if not isinstance(market, str) or len(market) > 80:
        raise ValueError("Enter a market of up to 80 characters")
    return {
        "origin": origin, "platform": platform, "mount": str(body.get("mount", "#buyget-offers"))[:160],
        "enabled": body.get("enabled") is True, "preview": body.get("preview") is True,
        "limit": min(12, max(1, int(body.get("limit", 4)))),
        "merchants": merchants, "rules": rules, "default_rule": default_rule, "disabled_partners": list(dict.fromkeys(disabled)),
        "merchant_paused": body.get("merchant_paused") is True,
        "analytics_enabled": body.get("analytics_enabled") is not False, "layout": layout, "offer_columns": int(columns),
        "widget_appearance": clean_widget_appearance(body.get("widget_appearance", {})),
        "scenarios_enabled": body.get("scenarios_enabled") is not False,
        "selected_scenarios": list(dict.fromkeys(selected)),
        "market": market.strip(),
        "saved_panel": body.get("saved_panel", "auto") if body.get("saved_panel", "auto") in ("auto", "manual", "off") else "auto",
    }


def enabled_catalogs(settings):
    disabled = set(settings.get("disabled_partners", []))
    approved = [value if ":" in value else "rakuten:" + value for value in settings["merchants"]]
    return [value for value in approved if value not in disabled]


def shared_rakuten_feeds(path=None, include_unverified=False):
    with closing(sqlite3.connect((path or CATALOG).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
        catalog.row_factory = sqlite3.Row
        return [dict(row) for row in catalog.execute("""SELECT p.merchant_id AS mid, p.name,
            p.advertiser_status='active' AS eligible,
            COUNT(i.item_id) AS products, MAX(i.source_updated_at) AS updated
            FROM active_partners p JOIN storefront_items i
              ON i.network=p.network AND i.merchant_id=p.merchant_id
            WHERE p.network='rakuten' AND (p.advertiser_status='active' OR (? AND p.advertiser_status='unverified'))
              AND i.kind='product' AND i.source='product-catalog'
            GROUP BY p.merchant_id,p.name ORDER BY p.name COLLATE NOCASE""", (include_unverified,))]


def tracking_url(network, value):
    if not value.isascii() or re.search(r"[\x00-\x20\x7f]", value):
        return ""
    try:
        url = urlsplit(value)
    except ValueError:
        return ""
    if network == "cj":
        hosts = {"anrdoezrs.net", "dpbolvw.net", "jdoqocy.com", "kqzyfj.com", "tkqlhce.com"}
        return value if (url.scheme == "https" and url.netloc.removeprefix("www.") in hosts
                         and not url.fragment and re.fullmatch(r"/click-\d+-\d+", url.path)) else ""
    if network != "rakuten":
        return ""
    if (url.scheme != "https" or url.netloc != "click.linksynergy.com" or url.fragment
            or url.path not in ("/link", "/fs-bin/click") or url.query.count("&") >= 20):
        return ""
    fields = parse_qs(url.query, max_num_fields=20)
    required = ("id", "offerid", "murl") if url.path == "/link" else ("id", "offerid", "type")
    if all(len(fields.get(key, [])) == 1 for key in required) and len(fields.get("type", [])) <= 1:
        return value
    return ""


def public_offer_links(items, site_id, base):
    for item in items:
        if tracking_url(item["id"].split(":", 1)[0], item["affiliate_url"]):
            item["affiliate_url"] = base + "/v1/go?" + urlencode({"site": site_id, "id": item["id"]})
        else:
            item["affiliate_url"] = ""
    return items


def product_relationships(db, site, since):
    return db.execute("""
        WITH activity(stage, group_id, product_id) AS (
            SELECT event_type, session_id, product_id FROM events
            WHERE site_id=:site AND received_at>=:since AND source='browser'
              AND event_type IN ('product_viewed', 'product_added_to_cart') AND session_id!='' AND product_id!=''
            UNION
            SELECT 'purchase_completed', event_id, json_extract(line.value, '$.product_id')
            FROM events JOIN json_each(events.payload, '$.items') AS line
            WHERE site_id=:site AND received_at>=:since AND source='server' AND event_type='purchase_completed'
              AND json_extract(line.value, '$.product_id') IS NOT NULL
        ), groups AS (
            SELECT stage, group_id FROM activity GROUP BY stage, group_id HAVING COUNT(*) BETWEEN 2 AND 100
        ), pairs AS (
            SELECT a.stage, a.product_id AS first_product, b.product_id AS second_product, COUNT(*) AS samples
            FROM groups AS g JOIN activity AS a USING(stage, group_id)
            JOIN activity AS b ON b.stage=a.stage AND b.group_id=a.group_id AND a.product_id<b.product_id
            GROUP BY a.stage, a.product_id, b.product_id
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY stage ORDER BY samples DESC, first_product, second_product) AS position
            FROM pairs
        )
        SELECT stage, first_product, second_product, samples FROM ranked WHERE position<=20
        ORDER BY stage, position
    """, {"site": site, "since": since}).fetchall()


def partner_items(query):
    network = query.get("network", [""])[0]
    mid = query.get("mid", [""])[0]
    kind = query.get("kind", ["product"])[0]
    term = query.get("q", [""])[0].strip()
    if network not in ("rakuten", "cj") or not re.fullmatch(r"[0-9]{1,20}", mid) or kind not in ("product", "text", "banner"):
        raise ValueError("Choose a partner and an asset type")
    page = int(query.get("page", ["1"])[0])
    if not 1 <= page <= 10000 or len(term) > 120:
        raise ValueError("Invalid catalog page or search")
    with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
        catalog.row_factory = sqlite3.Row
        partner = catalog.execute("SELECT name, advertiser_status FROM active_partners WHERE network=? AND merchant_id=?", (network, mid)).fetchone()
        if not partner:
            return None
        filters = """FROM storefront WHERE network=? AND merchant_id=? AND kind=?
                     AND (instr(lower(title), lower(?))>0 OR instr(lower(category), lower(?))>0)"""
        args = (network, mid, kind, term, term)
        total = catalog.execute("SELECT COUNT(*) " + filters, args).fetchone()[0]
        page = min(page, max(1, (total + 19) // 20))
        rows = catalog.execute("""SELECT title, category, source, price, currency, availability, image_url, affiliate_url """
                               + filters + " ORDER BY title COLLATE NOCASE, source, item_id LIMIT 20 OFFSET ?",
                               (*args, (page - 1) * 20)).fetchall()
    return {"name": partner["name"], "total": total, "page": page,
            "items": [{**dict(row), "affiliate_url": tracking_url(network, row["affiliate_url"])
                       if partner["advertiser_status"] == "active" else ""} for row in rows]}


def storefront_catalog(settings):
    return settings.get("_catalog", CATALOG)


def occasion_overrides(db):
    return {row["scenario"]: {"label": row["label"], "enabled": bool(row["enabled"])}
            for row in db.execute("SELECT scenario,label,enabled FROM occasion_overrides")}


def custom_occasions(db):
    return {row["id"]: (row["label"], tuple(json.loads(row["terms"])))
            for row in db.execute("SELECT id,label,terms FROM custom_occasions")}


def occasion_defaults(db):
    row = db.execute("SELECT selection FROM occasion_defaults WHERE id=1").fetchone()
    return json.loads(row["selection"]) if row else list(DEFAULT_OCCASIONS)


def draft_occasion(body):
    key, label, terms = (body.get(name) for name in ("id", "label", "terms"))
    if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,39}", key) or key in SCENARIOS:
        raise ValueError("Enter a unique occasion ID with 3–40 lowercase letters, numbers or hyphens.")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise ValueError("Enter an occasion name of up to 80 characters.")
    if not isinstance(terms, list) or not 1 <= len(terms) <= 16 or any(not isinstance(term, str) or len(term) > 90 for term in terms):
        raise ValueError("Enter 1–16 search phrases, each up to 90 characters.")
    cleaned = tuple(dict.fromkeys(folded(term) for term in terms if len(folded(term)) >= 2))
    if not cleaned:
        raise ValueError("Enter at least one search phrase.")
    return key, label.strip(), cleaned


def channel_settings(db, site, settings):
    if settings.get("offer_source") != "own":
        return settings
    row = db.execute("SELECT sid, partners FROM rakuten_workspaces WHERE site_id=?", (site,)).fetchone()
    if row is None or not row["sid"] or settings.get("own_sid") != row["sid"]:
        return {**settings, "merchants": [], "_own_rakuten": True}
    path = private_catalog(site, row["sid"])
    if path is None or path.resolve() == CATALOG.resolve():
        return {**settings, "merchants": [], "_own_rakuten": True}
    imports = feed_dates(path)
    _, partners = unpack_relationships(json.loads(row["partners"]))
    return {**settings, "_catalog": path or CATALOG, "_own_rakuten": True,
            "merchants": [f"rakuten:{mid}" for mid, details in partners.items()
                          if mid in imports and details["status"] == "active" and details.get("advertiser_status") != "inactive"]}


def offers(settings, product_id, scenario="", product_title="", scenario_evidence=None):
    rule = settings["rules"].get(product_id, settings.get("default_rule")) if PRODUCT_ID.fullmatch(product_id) else None
    merchant_ids = enabled_catalogs(settings)
    if not settings["enabled"] or settings.get("merchant_paused") or settings.get("operator_paused") or not rule or not merchant_ids:
        return {"offers": [], "bundle": None}
    path = storefront_catalog(settings)
    custom = settings.get("_custom_occasions", {})
    options, available = catalog_scenarios(path, merchant_ids, product_title or product_id, scenario_evidence, custom) if settings.get("scenarios_enabled", True) else ([], {})
    selected = set(settings.get("selected_scenarios", DEFAULT_OCCASIONS))
    overrides = settings.get("_occasion_overrides", {})
    options = [{"id": option["id"], "label": overrides.get(option["id"], {}).get("label") or option["label"]}
               for option in options if option["id"] in selected and overrides.get(option["id"], {}).get("enabled", True)][:MAX_OCCASIONS]
    if settings.get("_landing_demo"):
        options = [{"id": key, "label": overrides.get(key, {}).get("label") or SCENARIOS[key][0]}
                   for key in DEFAULT_OCCASIONS]
        if scenario in DEFAULT_OCCASIONS and scenario not in available:
            return {"offers": [], "bundle": None, "preview": settings.get("preview", False),
                    "scenarios": options, "scenario": scenario}
    if scenario not in {option["id"] for option in options}:
        scenario = ""
    scenario = scenario if scenario in available else ""
    query = """
        SELECT s.network, s.merchant_id, s.source, s.item_id, s.title, s.affiliate_url,
               s.image_url, s.price, s.currency, s.availability,
               (SELECT original.price FROM storefront_items original
                WHERE original.network=s.network AND original.merchant_id=s.merchant_id AND original.source=s.source
                AND original.item_id=s.item_id AND original.kind='product') AS catalog_price
        FROM storefront s
        WHERE s.network=:network AND s.merchant_id=:merchant AND s.kind='product'
          AND EXISTS (SELECT 1 FROM json_each(:terms) WHERE
            CASE WHEN :themed THEN instr(' ' || folded(s.title || ' ' || COALESCE(s.category,'')) || ' ', ' ' || value || ' ')
                 ELSE instr(lower(s.title), lower(value)) END > 0)
          AND lower(trim(s.availability)) NOT IN ('out-of-stock', 'out of stock', 'unavailable')
          AND (s.affiliate_url LIKE 'https://%' OR s.affiliate_url LIKE 'http://%')
        ORDER BY (SELECT MIN(CAST(key AS INTEGER)) FROM json_each(:terms) WHERE
            CASE WHEN :themed THEN instr(' ' || folded(s.title || ' ' || COALESCE(s.category,'')) || ' ', ' ' || value || ' ')
                 ELSE instr(lower(s.title), lower(value)) END > 0),
                 s.title COLLATE NOCASE, s.source, s.item_id LIMIT :limit
    """
    grouped = {}
    default_terms = (rule.get("keywords", ""),)
    preferred = {merchant: tuple(folded(term) for term in scenario_terms(scenario, merchant, custom))
                 for merchant in available[scenario]} if scenario else {
        merchant: default_terms if default_terms[0] else CATALOG_FEATURES.get(merchant, default_terms)
        for merchant in merchant_ids
    }
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("folded", 1, folded, deterministic=True)
        for reference in dict.fromkeys(merchant_ids):
            if reference not in preferred:
                continue
            network, merchant_id = reference.split(":", 1)
            partner = db.execute("SELECT name FROM active_partners WHERE network=? AND merchant_id=? AND advertiser_status='active'",
                                 (network, merchant_id)).fetchone()
            if partner:
                gift = reference in (US_GIFTS, CA_GIFTS)
                rows = db.execute(query, {"network": network, "merchant": merchant_id, "terms": json.dumps(preferred[reference]), "themed": bool(scenario),
                                          "limit": 600 if gift else 72})
                for row in rows:
                    item = {**dict(row), "merchant": partner["name"]}
                    item["id"] = ":".join(item[key] for key in ("network", "merchant_id", "source", "item_id"))
                    if gift:
                        item["face_value"] = item["catalog_price"] or item["price"]
                    del item["catalog_price"]
                    if settings.get("preview"):
                        item["affiliate_url"] = ""
                    title = gift_group(item["title"]) if gift else item["title"]
                    identity = (reference, " ".join(title.casefold().split()))
                    group = grouped.setdefault(identity, {"title": title, "variants": [], "gift_card": gift})
                    if len(group["variants"]) < 12 and not any(
                        (v.get("face_value", v["price"]), v["currency"]) == (item.get("face_value", item["price"]), item["currency"])
                        for v in group["variants"]
                    ):
                        group["variants"].append(item)
    by_partner = defaultdict(list)
    for (partner_ref, _), group in grouped.items():
        group["variants"].sort(key=lambda variant: (
            variant["currency"],
            float(amount) if MONEY.fullmatch(amount := variant.get("face_value", variant["price"])) else float("inf"),
        ))
        by_partner[partner_ref].append({**group["variants"][0], **group})
    items = []
    seen = set()
    source_order = list(by_partner)
    if US_GIFTS in by_partner and CA_GIFTS in by_partner:
        source_order.remove(CA_GIFTS)
        source_order.append(CA_GIFTS)
    for position in range(max(map(len, by_partner.values()), default=0)):
        for partner in source_order:
            merchant_items = by_partner[partner]
            if position < len(merchant_items):
                item = merchant_items[position]
                identity = (item["merchant_id"] if item["gift_card"] else "", item["title"].casefold(), item["currency"])
                if identity not in seen:
                    seen.add(identity)
                    items.append(item)
        if len(items) >= settings["limit"]:
            break
    items = items[:settings["limit"]]
    gifts = [item for item in items if item["gift_card"]]
    if gifts:
        with closing(sqlite3.connect(storefront_catalog(settings).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            has_details = db.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_product_details' AND type='table'").fetchone()
            for item in gifts:
                for variant in item["variants"]:
                    details = db.execute("""SELECT brand, description FROM catalog_product_details
                        WHERE network=? AND merchant_id=? AND source=? AND item_id=?""",
                        tuple(variant[key] for key in ("network", "merchant_id", "source", "item_id"))).fetchone() if has_details else None
                    variant["card_details"] = redemption_details(
                        "Canada" if item["merchant_id"] == "54021" else "United States", item["title"],
                        details[0] if details else "", details[1] if details else "",
                    )
                item["card_details"] = item["variants"][0]["card_details"]
    bundle_id = "bundle:" + (product_id if len(product_id) <= 153 else hashlib.sha256(product_id.encode()).hexdigest())
    bundle = {"id": bundle_id, "title": rule.get("title") or "Complete your set"} if len(items) >= 2 and rule.get("bundle") else None
    return {"offers": items, "bundle": bundle, "preview": settings.get("preview", False),
            "scenarios": options, "scenario": scenario}


def validate_event(body, server_side, extra_scenarios=()):
    kind = body.get("type")
    if body.get("version") != 1 or kind not in (SERVER_EVENTS if server_side else BROWSER_EVENTS):
        raise ValueError("Unsupported event")
    record = {"type": kind}
    for field in ("event_id", "session_id", "product_id", "offer_id", "bundle_id"):
        value = body.get(field, "")
        pattern = PRODUCT_ID if field in ("product_id", "bundle_id", "offer_id") else ID
        if not isinstance(value, str) or (value and not pattern.fullmatch(value)):
            raise ValueError(f"Invalid {field}")
        record[field] = value
    if not record["event_id"] or (not server_side and (not record["session_id"] or (kind not in PAGE_EVENTS and not record["product_id"]))):
        raise ValueError("Missing event identifiers")
    if not server_side and record["event_id"].startswith("server:"):
        raise ValueError("Reserved event identifier")
    if server_side:
        record["event_id"] = "server:" + record["event_id"]
    if kind.startswith(("offer_", "collection_item_")) and not record["offer_id"]:
        raise ValueError("Missing offer ID")
    if kind.startswith("bundle_") and not record["bundle_id"]:
        raise ValueError("Missing bundle ID")
    scenario = body.get("scenario", "")
    if not isinstance(scenario, str) or (scenario and scenario not in SCENARIOS and scenario not in extra_scenarios) or (kind == "scenario_selected" and not scenario):
        raise ValueError("Invalid scenario")
    if scenario:
        record["scenario"] = scenario
    placement = body.get("placement", "")
    if not isinstance(placement, str) or placement not in ("", "carousel", "collection", "native_cart"):
        raise ValueError("Invalid placement")
    if placement:
        record["placement"] = placement
    numeric_fields = {
        "page_engagement": ("active_seconds", 1, 30), "scroll_depth": ("depth", 25, 100),
        "search_results_viewed": ("result_count", 0, 1000000),
        "product_added_to_cart": ("quantity", 1, 100000), "product_removed_from_cart": ("quantity", 1, 100000),
        "carousel_slide_viewed": ("slide", 1, 3),
        "cart_quantity_changed": ("quantity", 1, 100000),
        "collection_opened": ("collection_size", 0, 200),
        "collection_checkout_clicked": ("collection_size", 0, 200),
        "retailer_tabs_requested": ("collection_size", 1, 3),
    }
    if kind in numeric_fields:
        field, minimum, maximum = numeric_fields[kind]
        value = body.get(field, 1 if field == "quantity" else None)
        if type(value) is not int or not minimum <= value <= maximum or (field == "depth" and value % 25):
            raise ValueError(f"Invalid {field}")
        record[field] = value
    if kind == "product_action":
        action = body.get("action", "")
        if not isinstance(action, str) or action not in PRODUCT_ACTIONS:
            raise ValueError("Unsupported product action")
        record["action"] = action
    if server_side:
        order_id, currency, revenue = (str(body.get(key, "")) for key in ("order_id", "currency", "revenue"))
        items = body.get("items")
        if not ID.fullmatch(order_id) or not re.fullmatch("[A-Z]{3}", currency) or not MONEY.fullmatch(revenue) or not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise ValueError("Invalid purchase")
        clean_items = []
        for item in items:
            if not isinstance(item, dict) or not PRODUCT_ID.fullmatch(str(item.get("product_id", ""))) or type(item.get("quantity")) is not int or not 1 <= item["quantity"] <= 100000:
                raise ValueError("Invalid purchase item")
            clean_items.append({"product_id": str(item["product_id"]), "quantity": item["quantity"]})
        record.update(order_id=order_id, currency=currency, revenue=revenue, items=clean_items)
    return record


def active_gift_promotions(result):
    variants = {variant["id"]: variant for item in result.get("offers", []) if item.get("gift_card")
                for variant in item.get("variants", [])}
    if variants:
        now = int(time.time())
        with closing(connect()) as db:
            placeholders = ",".join("?" for _ in variants)
            for promo in db.execute(f"""SELECT * FROM gift_promotions WHERE starts_at<=? AND ends_at>?
                    AND offer_id IN ({placeholders})""", (now, now, *variants)):
                variants[promo["offer_id"]]["promotion"] = dict(promo)
    return result


def collection_offers(settings, ids):
    if len(ids) > 25 or any(not PRODUCT_ID.fullmatch(value) for value in ids):
        raise ValueError("Invalid saved offer IDs")
    approved = set(enabled_catalogs(settings))
    if not settings["enabled"] or settings.get("merchant_paused") or settings.get("operator_paused") or not approved or not ids:
        return []
    items = []
    with closing(sqlite3.connect(storefront_catalog(settings).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        for value in dict.fromkeys(ids):
            identity = value.split(":", 3)
            if len(identity) != 4 or ":".join(identity[:2]) not in approved:
                continue
            partner = db.execute("""SELECT name FROM active_partners
                WHERE network=? AND merchant_id=? AND advertiser_status='active'""", identity[:2]).fetchone()
            if not partner:
                continue
            data = db.execute("""SELECT title, affiliate_url, image_url, price, currency, availability FROM storefront
                WHERE network=? AND merchant_id=? AND source=? AND item_id=? AND kind='product'
                  AND lower(trim(availability)) NOT IN ('out-of-stock', 'out of stock', 'unavailable')""", identity).fetchone()
            if data:
                item = dict(data)
                gift = ":".join(identity[:2]) in (US_GIFTS, CA_GIFTS)
                item["title"] = gift_group(item["title"]) if gift else item["title"]
                if settings.get("preview"):
                    item["affiliate_url"] = ""
                items.append({**item, "id": value, "merchant": partner["name"]})
    return items


def save_gift_promotion(db, body):
    offer_id = body.get("offer_id", "")
    identity = offer_id.split(":", 3) if isinstance(offer_id, str) else []
    if len(identity) != 4 or ":".join(identity[:2]) not in (US_GIFTS, CA_GIFTS) or not PRODUCT_ID.fullmatch(offer_id):
        raise ValueError("Enter an exact Giftcards offer ID from the preview")
    with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
        if not catalog.execute("SELECT 1 FROM storefront WHERE network=? AND merchant_id=? AND source=? AND item_id=? AND kind='product'", identity).fetchone():
            raise ValueError("The Giftcards variant is missing from the current catalog")
    fields = {}
    for name, limit in (("label", 100), ("code", 50), ("restrictions", 700), ("source_url", 500)):
        value = body.get(name, "")
        if not isinstance(value, str) or len(value.strip()) > limit:
            raise ValueError(f"Invalid {name}")
        fields[name] = value.strip()
    if not fields["label"] or not fields["restrictions"] or any(ord(char) <= 32 for char in fields["source_url"]):
        raise ValueError("Enter the discount and its restrictions")
    source = urlsplit(fields["source_url"])
    host = source.hostname or ""
    if source.scheme != "https" or source.username or not any(host == base or host.endswith("." + base) for base in ("giftcards.com", "giftcards.ca")):
        raise ValueError("Use an official Giftcards.com or Giftcards.ca source URL")
    dates = []
    for name in ("starts_at", "ends_at"):
        stamp = datetime.fromisoformat(body.get(name, ""))
        if stamp.tzinfo is None:
            raise ValueError("Promotion dates must include a timezone")
        dates.append(int(stamp.astimezone(timezone.utc).timestamp()))
    if dates[0] >= dates[1] or dates[1] <= time.time():
        raise ValueError("Enter an end time after the start and in the future")
    db.execute("""INSERT INTO gift_promotions VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(offer_id) DO UPDATE SET
        label=excluded.label, code=excluded.code, starts_at=excluded.starts_at, ends_at=excluded.ends_at,
        restrictions=excluded.restrictions, source_url=excluded.source_url""",
        (offer_id, fields["label"], fields["code"], *dates, fields["restrictions"], fields["source_url"]))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, data=b"", mime="application/json", origin="", cache="no-store", download=""):
        if mime == "application/json" and not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", cache)
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass

    def do_GET(self):
        self.route()

    def do_POST(self):
        self.route()

    def do_OPTIONS(self):
        self.route()

    def route(self):
        path = urlsplit(self.path)
        prefix = getattr(self.server, "prefix", "")
        if prefix and not path.path.startswith(prefix + "/"):
            if path.path == prefix and self.command == "GET":
                self.send_response(308)
                self.send_header("Location", prefix + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self.respond(404, {"error": "Unknown endpoint"})
        path = path._replace(path=path.path[len(prefix):])
        query = parse_qs(path.query)
        site_id = query.get("site", [""])[0]
        origin = self.headers.get("Origin", "")
        try:
            if self.command == "GET" and path.path in (
                "/landing-screen-01.png", "/landing-screen-02.png", "/landing-screen-03.png",
                "/landing-screen-04.png", "/landing-screen-05.png", "/landing-screen-06.png", "/landing-shopify.png",
            ):
                file = ROOT / "static" / path.path[1:]
                return self.respond(200, file.read_bytes(), "image/png", cache="public, max-age=3600")
            if self.command == "GET" and path.path in (
                "/story-hero.png", "/story-stores.png", "/story-commission.png", "/story-demo.png",
                "/landing-story.css", "/landing-story.js",
                "/story-analytics-1.png", "/story-analytics-2.png", "/story-analytics-3.png",
                "/story-occasions-1.png", "/story-occasions-2.png", "/story-occasions-3.png", "/story-footer.png", "/story-demo-artwork.png", "/story-studio-reference.png",
                "/story-baguette.png", "/sticky-baguette.png", "/sticky-buyget-logo.png", "/mob-logo.png",
            ):
                file = ROOT / "static" / path.path[1:]
                mime = {".png": "image/png", ".css": "text/css", ".js": "text/javascript"}
                return self.respond(200, file.read_bytes(), mime[file.suffix])
            if self.command == "GET" and path.path == "/setup-illustrations.png":
                return self.respond(200, (ROOT / "static/setup-illustrations.png").read_bytes(), "image/png", cache="public, max-age=3600")
            if self.command == "GET" and path.path in (
                "/landing-hero.webp", "/landing-rakuten.webp", "/landing-product.webp",
                "/landing-bundle.webp", "/landing-commission.webp", "/landing-feeds-art.webp",
                "/landing-bundles-art.webp", "/landing-analytics-art.webp", "/landing-layouts-art.webp",
                "/landing-checkout-art.webp", "/landing-stores-art.webp", "/landing-setup-art.webp",
            ):
                file = ROOT / "static" / path.path[1:]
                return self.respond(200, file.read_bytes(), "image/webp", cache="public, max-age=3600")
            if self.command == "GET" and path.path in ("/", "/sage-light.html", "/graphite-light.html", "/admin", "/demo", "/sdk.js", "/console.js", "/demo.js", "/app.css", "/widget.css"):
                filename = {"/": "admin.html", "/sage-light.html": "admin.html", "/graphite-light.html": "admin.html", "/admin": "admin.html", "/demo": "demo.html"}.get(path.path, path.path[1:])
                types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
                file = ROOT / "static" / filename
                content = file.read_bytes()
                if path.path in ("/", "/sage-light.html", "/graphite-light.html"):
                    body_class = b"console public-landing"
                    body_class += b" story-light"
                    if path.path in ("/", "/graphite-light.html"):
                        body_class += b" story-graphite-light"
                    content = content.replace(b'<body class="console">', b'<body class="' + body_class + b'">', 1)
                return self.respond(200, content, types[file.suffix])
            if self.command == "GET" and path.path == "/woocommerce-plugin.zip":
                buffer = BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
                    package.write(ROOT / "woocommerce/buyget-intelligence.php", "buyget-intelligence/buyget-intelligence.php")
                return self.respond(200, buffer.getvalue(), "application/zip", download="buyget-intelligence.zip")
            if path.path == "/register" and self.command == "POST":
                if origin != self.server.base or self.headers.get("Host") != urlsplit(self.server.base).netloc:
                    return self.respond(403, {"error": "Register from the BuyGet console"})
                return self.register_store()
            if path.path.startswith("/admin/"):
                authorized = origin in ("", self.server.base) and self.headers.get("Host") == urlsplit(self.server.base).netloc
                if not authorized:
                    return self.respond(403, {"error": "Admin access denied"})
                credential = self.headers.get("Authorization", "")
                password = credential.removeprefix("Bearer ")
                with closing(connect()) as db:
                    record = db.execute("SELECT salt, digest FROM operator_password WHERE id=1").fetchone()
                operator = (credential.startswith("Bearer ") and operator_password_matches(password, record)
                            or not credential and not ADMIN_TOKEN and record is None)
                scope = ""
                if not operator:
                    with closing(connect()) as db:
                        access = db.execute("SELECT site_id FROM merchant_access WHERE token_hash=?",
                                            (hashlib.sha256(credential.removeprefix("Bearer ").encode()).hexdigest(),)).fetchone()
                    if not credential.startswith("Bearer ") or not access:
                        return self.respond(403, {"error": "Enter a valid operator or merchant key"})
                    scope = access["site_id"]
                return self.admin(path.path, site_id, scope, query)
            with closing(connect()) as db:
                site = db.execute("SELECT * FROM sites WHERE site_id=?", (site_id,)).fetchone()
                settings = channel_settings(db, site_id, json.loads(site["settings"])) if site else {}
            if not site:
                return self.respond(404, {"error": "Unknown site"})
            if path.path == "/v1/server-events" and self.command == "POST":
                key = site["server_key"]
                if origin or not key or not hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {key}"):
                    return self.respond(403, {"error": "Server credentials required"})
                return self.ingest(site_id, True) if settings.get("analytics_enabled", True) else self.respond(200, {"accepted": False})
            if origin and origin != settings["origin"]:
                return self.respond(403, {"error": "Origin not allowed"})
            cors = origin if origin == settings["origin"] else ""
            if self.command == "OPTIONS" and path.path in ("/v1/config", "/v1/offers", "/v1/events", "/v1/collection", "/v1/connection", "/v1/product"):
                return self.respond(204, origin=cors)
            if self.command == "POST" and path.path == "/v1/product":
                if not cors:
                    return self.respond(403, {"error": "Store origin required"})
                body = self.read_json()
                product = body.get("id", "")
                if not isinstance(product, str) or not PRODUCT_ID.fullmatch(product):
                    raise ValueError("Invalid product ID")
                def product_url(key, same_origin=False):
                    value = body.get(key)
                    if not isinstance(value, str) or not 0 < len(value) <= 1600 or re.search(r"[\x00-\x20\x7f]", value):
                        return ""
                    parsed = urlsplit(value)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                        return ""
                    if same_origin and f"{parsed.scheme}://{parsed.netloc}" != cors:
                        return ""
                    return parsed._replace(query="" if same_origin else parsed.query, fragment="").geturl()
                title = body.get("title")
                price = body.get("price")
                currency = body.get("currency")
                with closing(connect()) as db, db:
                    db.execute("""INSERT INTO connected_products(site_id,product_id,title,url,image,price,currency,seen)
                        VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(site_id,product_id) DO UPDATE SET
                        title=excluded.title,url=excluded.url,image=COALESCE(NULLIF(excluded.image,''),connected_products.image),price=excluded.price,
                        currency=excluded.currency,seen=excluded.seen""",
                        (site_id, product, title[:160] if isinstance(title, str) else "", product_url("url", True),
                         product_url("image"), price if isinstance(price, str) and MONEY.fullmatch(price) else "",
                         currency if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency) else "", int(time.time())))
                    flags = db.execute("SELECT widget,analytics FROM connected_products WHERE site_id=? AND product_id=?",
                                       (site_id, product)).fetchone()
                return self.respond(200, dict(flags), origin=cors)
            if path.path in ("/v1/config", "/v1/offers") and self.command == "GET":
                page_allowed = True
                if site_id != "local-demo" and settings.get("platform") in ("custom", "shopify", "woocommerce"):
                    page = query.get("page", [""])[0].rstrip("/") or "/"
                    with closing(connect()) as db:
                        page_allowed = bool(db.execute(
                            """SELECT 1 FROM storefront_product_pages AS pages
                            LEFT JOIN product_page_checks AS checks ON checks.site_id=pages.site_id AND checks.path=pages.path
                            WHERE pages.site_id=? AND pages.path=? AND (
                                (json_extract(checks.result, '$.mount_found')=1 AND json_extract(checks.result, '$.product_detected')=1)
                                OR (checks.site_id IS NULL AND EXISTS (
                                    SELECT 1 FROM connected_products AS products WHERE products.site_id=pages.site_id
                                    AND rtrim(products.url, '/')=rtrim(? || pages.path, '/')
                                ))
                            )""", (site_id, page, settings["origin"])
                        ).fetchone())
                if path.path == "/v1/offers" and not page_allowed:
                    return self.respond(200, {"offers": [], "scenarios": []}, origin=cors)
            if self.command == "GET" and path.path == "/v1/config":
                return self.respond(200, {**{key: settings[key] for key in ("platform", "mount")},
                                          "layout": settings.get("layout", "carousel"),
                                          "offer_columns": settings.get("offer_columns", 0) or (2 if settings["platform"] == "shopify" else 4),
                                          "page_allowed": page_allowed,
                                          "widget_appearance": settings.get("widget_appearance", {}),
                                          "scenarios_enabled": settings.get("scenarios_enabled", True),
                                          "saved_panel": settings.get("saved_panel", "auto"),
                                          "analytics_enabled": settings.get("analytics_enabled", True),
                                          "enabled": settings["enabled"] and not (settings.get("merchant_paused") or settings.get("operator_paused"))}, origin=cors)
            if self.command == "GET" and path.path == "/v1/offers":
                product = query.get("product", [""])[0]
                scenarios_enabled = settings.get("scenarios_enabled", True)
                evidence = {}
                with closing(connect()) as db:
                    scoped = db.execute("SELECT widget,title,analytics FROM connected_products WHERE site_id=? AND product_id=?", (site_id, product)).fetchone()
                    settings = {**settings, "_occasion_overrides": occasion_overrides(db), "_custom_occasions": custom_occasions(db)}
                    if site_id == "local-demo" and product == "demo-gift" and query.get("display") == ["landing"]:
                        settings = {**settings, "_landing_demo": True, "scenarios_enabled": True}
                        scenarios_enabled = True
                    if scenarios_enabled and settings.get("analytics_enabled", True) and (not scoped or scoped["analytics"]):
                        for row in db.execute("""SELECT json_extract(payload,'$.scenario') AS scenario,
                            COUNT(DISTINCT CASE WHEN event_type='offer_impression' THEN NULLIF(session_id,'') END) AS seen,
                            COUNT(DISTINCT CASE WHEN event_type='collection_item_saved' THEN NULLIF(session_id,'') END) AS saved
                            FROM events WHERE site_id=? AND product_id=? AND received_at>=?
                            AND event_type IN ('offer_impression','collection_item_saved') AND scenario IS NOT NULL
                            GROUP BY scenario""", (site_id, product, int(time.time()) - 30 * 86400)):
                            evidence[row["scenario"]] = (row["seen"], row["saved"])
                if scoped and not scoped["widget"]:
                    settings = {**settings, "enabled": False}
                result = offers(settings, product, query.get("scenario", [""])[0] if scenarios_enabled else "",
                                scoped["title"] if scoped else "", evidence)
                if not scenarios_enabled:
                    result["scenarios"] = []
                if not settings.get("_own_rakuten"):
                    result = active_gift_promotions(result)
                public_offer_links(result["offers"], site_id, self.server.base + prefix)
                for item in result["offers"]:
                    public_offer_links(item["variants"], site_id, self.server.base + prefix)
                return self.respond(200, result, origin=cors)
            if self.command == "GET" and path.path == "/v1/collection":
                items = collection_offers(settings, query.get("id", []))
                return self.respond(200, public_offer_links(items, site_id, self.server.base + prefix), origin=cors)
            if self.command == "GET" and path.path == "/v1/go":
                items = collection_offers(settings, query.get("id", [])[:1])
                target = tracking_url(items[0]["id"].split(":", 1)[0], items[0]["affiliate_url"]) if items else ""
                if not target:
                    return self.respond(404, {"error": "This retailer offer is unavailable"})
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Robots-Tag", "noindex, nofollow")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.command == "GET" and path.path == "/v1/thumbnail":
                saved = collection_offers(settings, query.get("id", [])[:1])
                response = thumbnail(saved[0]["image_url"], DB.parent / "thumbnail_cache") if saved else None
                if not response:
                    return self.respond(404, mime="image/png", origin=cors)
                mime, data = response
                return self.respond(200, data, mime, origin=cors, cache="public, max-age=300")
            if self.command == "POST" and path.path == "/v1/events":
                if not cors:
                    return self.respond(403, {"error": "Store origin required"})
                if not settings.get("analytics_enabled", True):
                    return self.respond(200, {"accepted": False}, origin=cors)
                return self.ingest(site_id, False, cors)
            if self.command == "POST" and path.path == "/v1/connection":
                if not cors:
                    return self.respond(403, {"error": "Store origin required"})
                body = self.read_json()
                challenge = body.get("challenge")
                if not isinstance(challenge, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,80}", challenge):
                    raise ValueError("Invalid connection challenge")
                result = {key: body.get(key) is True for key in ("mount_found", "product_detected")}
                product_id = body.get("product_id", "")
                if result["product_detected"] and isinstance(product_id, str) and PRODUCT_ID.fullmatch(product_id):
                    result["product_id"] = product_id
                if "product_id" not in result:
                    result["product_detected"] = False
                now = int(time.time())
                digest = hashlib.sha256(challenge.encode()).hexdigest()
                page = query.get("page", [""])[0].rstrip("/") or "/"
                with closing(connect()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    updated = db.execute("""UPDATE product_page_checks SET checked_at=?,result=?
                        WHERE site_id=? AND path=? AND challenge_hash=? AND expires_at>=? AND checked_at IS NULL
                        AND EXISTS (SELECT 1 FROM storefront_product_pages WHERE site_id=? AND path=?)""",
                        (now, json.dumps(result), site_id, page, digest, now, site_id, page)).rowcount
                    if updated:
                        if result["mount_found"] and result["product_detected"]:
                            db.execute("""INSERT INTO connection_checks(site_id,challenge_hash,expires_at,checked_at,result)
                                VALUES (?,?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET
                                challenge_hash=excluded.challenge_hash, expires_at=excluded.expires_at,
                                checked_at=excluded.checked_at,result=excluded.result""",
                                (site_id, digest, now, now, json.dumps(result)))
                            stored = json.loads(db.execute("SELECT settings FROM sites WHERE site_id=?", (site_id,)).fetchone()[0])
                            if (stored.get("publish_after_verification") and stored.get("enabled")
                                    and not stored.get("merchant_paused") and not stored.get("operator_paused")):
                                published = {**stored, "preview": False, "publish_after_verification": False}
                                db.execute("UPDATE sites SET settings=? WHERE site_id=?", (json.dumps(published), site_id))
                                operator_console.settings_audit(db, "", site_id, stored, published)
                        db.commit()
                        return self.respond(200, {"checked": True, "page_check": True}, origin=cors)
                    updated = db.execute("""UPDATE connection_checks SET checked_at=?,result=? WHERE site_id=?
                        AND challenge_hash=? AND expires_at>=? AND checked_at IS NULL""",
                        (now, json.dumps(result), site_id, hashlib.sha256(challenge.encode()).hexdigest(), now)).rowcount
                return self.respond(200 if updated else 404, {"checked": bool(updated)}, origin=cors)
            self.respond(404, {"error": "Unknown endpoint"})
        except (ValueError, TypeError) as error:
            self.respond(400, {"error": str(error)}, origin=origin if locals().get("cors") else "")
        except sqlite3.Error:
            self.respond(503, {"error": "Database or partner catalog unavailable"}, origin=origin if locals().get("cors") else "")

    def register_store(self):
        body = self.read_json()
        value = body.get("origin")
        if not isinstance(value, str) or len(value) > 300:
            raise ValueError("Enter your storefront URL")
        parsed = urlsplit(value.strip())
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.username is not None or parsed.port not in (None, 443)
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)):
            raise ValueError("Enter your HTTPS storefront origin, for example https://shop.example.com")
        origin = "https://" + host
        site = "store-" + secrets.token_hex(10)
        token = secrets.token_urlsafe(32)
        platform = body.get("platform", "custom")
        if platform not in ("custom", "woocommerce", "shopify"):
            raise ValueError("Choose Custom or WooCommerce.")
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            demo = db.execute("SELECT settings FROM sites WHERE site_id='local-demo'").fetchone()
            settings = clean_settings({"origin": origin, "platform": platform, "preview": True, "enabled": True,
                                       "limit": 12, "merchants": json.loads(demo["settings"])["merchants"] if demo else [],
                                       "default_rule": {"title": "Explore partner offers", "bundle": True},
                                       "selected_scenarios": occasion_defaults(db)}, custom_occasions(db))
            settings["self_service"] = True
            now = int(time.time())
            db.execute("DELETE FROM self_service_stores WHERE created_at<=?", (now - 3600,))
            if db.execute("SELECT COUNT(*) FROM self_service_stores WHERE created_at>?", (now - 3600,)).fetchone()[0] >= 30:
                return self.respond(429, {"error": "Registration is busy. Try again later."})
            db.execute("INSERT INTO sites(site_id, settings) VALUES (?, ?)", (site, json.dumps(settings)))
            db.execute("INSERT INTO merchant_access VALUES (?, ?)", (site, hashlib.sha256(token.encode()).hexdigest()))
            db.execute("INSERT INTO self_service_stores VALUES (?, ?)", (site, now))
            db.commit()
        return self.respond(201, {"site_id": site, "merchant_key": token})

    def read_json(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
            raise ValueError("Expected a JSON body up to 64 KB")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value

    def ingest(self, site, server_side, origin=""):
        body = self.read_json()
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sites WHERE site_id=?", (site,)).fetchone():
                return self.respond(404, {"error": "Unknown store"}, origin=origin)
            requested = body.get("scenario")
            extra = (requested,) if isinstance(requested, str) and requested not in SCENARIOS and db.execute(
                "SELECT 1 FROM custom_occasions WHERE id=?", (requested,)
            ).fetchone() else ()
            event = validate_event(body, server_side, extra)
            disabled = {row[0] for row in db.execute("SELECT product_id FROM connected_products WHERE site_id=? AND analytics=0", (site,))}
            if server_side and event.get("items"):
                included = [item for item in event["items"] if item["product_id"] not in disabled]
                if not included:
                    return self.respond(200, {"accepted": False}, origin=origin)
                if len(included) != len(event["items"]):
                    event.pop("revenue", None)
                    event["items"] = included
            if event["product_id"] in disabled:
                return self.respond(200, {"accepted": False}, origin=origin)
            cursor = db.execute("INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                site, event["event_id"], event["type"], event["session_id"], event["product_id"],
                int(time.time()), "server" if server_side else "browser", json.dumps(event),
            ))
            accepted = cursor.rowcount == 1
            if accepted and server_side:
                accepted = db.execute("INSERT OR IGNORE INTO purchases VALUES (?, ?)", (site, event["order_id"])).rowcount == 1
                if not accepted:
                    db.execute("DELETE FROM events WHERE site_id=? AND event_id=?", (site, event["event_id"]))
        return self.respond(200, {"accepted": accepted}, origin=origin)

    def admin(self, path, site, scope="", query=None):
        query = query or {}
        with closing(connect()) as db, db:
            if scope and site and site != scope:
                return self.respond(403, {"error": "This store is outside your account"})
            if path == "/admin/profile" and self.command == "GET":
                return self.respond(200, {"role": "merchant" if scope else "operator", "site_id": scope})
            if path == "/admin/advertiser-card" and self.command == "GET":
                mid = query.get("mid", [""])[0]
                network_id = query.get("network_id", [""])[0]
                network = query.get("network", ["rakuten"])[0]
                if network not in ("rakuten", "cj"):
                    return self.respond(400, {"error": "Unsupported affiliate network."})
                profile = read_advertiser_profile(CATALOG, mid, network_id, include_contact=not bool(scope), network=network)
                if not profile and network == "rakuten":
                    source = ROOT.parent / "rakuten_catalog/data/advertisers.csv"
                    directory_entry = rakuten_directory(source, CATALOG).get(mid)
                    if directory_entry:
                        profile = {"merchant_id": mid, "network_id": directory_entry.get("network_id", network_id),
                                   "name": directory_entry.get("name", f"MID {mid}"),
                                   "url": directory_entry.get("website", ""), "logo_url": directory_entry.get("logo_url", ""),
                                   "description": directory_entry.get("description", ""),
                                   "ships_to": directory_entry.get("ships_to", ""),
                                   "product_feed": str(directory_entry.get("feed_offered", "")).lower(),
                                   "source_note": "Some source fields are available; no complete cached profile was found."}
                if not profile and network == "rakuten" and re.fullmatch(r"[0-9]{1,20}", mid):
                    shared = db.execute("SELECT partners FROM rakuten_workspaces WHERE site_id='local-demo'").fetchone()
                    if shared:
                        _, shared_partners = unpack_relationships(json.loads(shared["partners"]))
                        relationship = shared_partners.get(mid)
                        if relationship:
                            profile = {"merchant_id": mid, "network_id": network_id,
                                       "name": relationship.get("name") or f"MID {mid}", "url": "", "logo_url": "",
                                       "description": "Rakuten partnership record. The advertiser directory has no profile data for this partner yet.",
                                       "ships_to": "", "product_feed": "", "source_note": "Partnership record only."}
                if not profile:
                    return self.respond(404, {"error": "Advertiser profile is not available in the cached catalog."})
                return self.respond(200, {"profile": profile, "contacts_visible": not bool(scope)})
            if path in ("/admin/store-mode", "/admin/delete-store") and self.command == "POST":
                if scope or self.headers.get("Origin") != self.server.base:
                    return self.respond(403, {"error": "Operator access from the BuyGet console is required."})
                body = self.read_json()
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT settings FROM sites WHERE site_id=?", (site,)).fetchone()
                if not row:
                    return self.respond(404, {"error": "Store not found."})
                if path == "/admin/delete-store":
                    if site == "local-demo":
                        raise ValueError("The shared storefront demo is required by BuyGet.")
                    if body.get("confirmation") != site:
                        raise ValueError("Enter the exact store ID to confirm deletion.")
                    for table in ("events", "purchases", "merchant_access", "self_service_stores", "connection_checks", "storefront_product_pages", "product_page_checks",
                                  "connected_products", "rakuten_workspaces", "rakuten_report_rows", "sites"):
                        db.execute(f"DELETE FROM {table} WHERE site_id=?", (site,))
                    db.execute("DELETE FROM network_profiles WHERE site=?", (site,))
                    db.execute("DELETE FROM network_messages WHERE first=? OR second=?", (site, site))
                    db.execute("DELETE FROM network_requests WHERE first=? OR second=?", (site, site))
                    db.execute("DELETE FROM operator_audit WHERE site=? OR actor=?", (site, "store:" + site))
                    operator_console.audit(db, "", "", "Store deleted", {"site_id": site})
                    db.commit()
                    return self.respond(200, {"deleted": site})
                preview = body.get("preview")
                if not isinstance(preview, bool):
                    raise ValueError("Choose Published or Test mode.")
                previous = json.loads(row["settings"])
                if not preview and previous.get("self_service") and previous.get("preview"):
                    check = db.execute("SELECT result FROM connection_checks WHERE site_id=?", (site,)).fetchone()
                    result = json.loads(check["result"]) if check and check["result"] else {}
                    if not (result.get("mount_found") and result.get("product_detected")):
                        if previous.get("platform") not in ("custom", "shopify", "woocommerce"):
                            raise ValueError("Verify the installation on the current storefront before enabling live links.")
                        queued = {**previous, "publish_after_verification": True}
                        db.execute("UPDATE sites SET settings=? WHERE site_id=?", (json.dumps(queued), site))
                        operator_console.audit(db, "", site, "Publishing approved after verification", {})
                        db.commit()
                        return self.respond(200, {"preview": True, "pending_verification": True})
                current = {**previous, "preview": preview, "publish_after_verification": False}
                db.execute("UPDATE sites SET settings=? WHERE site_id=?", (json.dumps(current), site))
                operator_console.settings_audit(db, scope, site, previous, current)
                db.commit()
                return self.respond(200, {"preview": preview})
            if path in ("/admin/feed-health", "/admin/operator-reports", "/admin/change-history", "/admin/operator-pause"):
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                if path == "/admin/feed-health" and self.command == "GET":
                    return self.respond(200, {"feeds": operator_console.feed_health(CATALOG), "job": PARTNER_REFRESH.status()})
                if path == "/admin/operator-reports" and self.command == "GET":
                    days = int(query.get("days", ["30"])[0])
                    if days not in (7, 30, 90):
                        raise ValueError("Choose a 7-, 30-, or 90-day window")
                    return self.respond(200, operator_console.reports(db, days))
                if path == "/admin/change-history" and self.command == "GET":
                    rows = db.execute("""SELECT happened,actor,site,action,details FROM operator_audit
                        WHERE (?='' OR site=?) ORDER BY id DESC LIMIT 100""", (site, site)).fetchall()
                    return self.respond(200, [{**dict(row), "details": json.loads(row["details"])} for row in rows])
                if path == "/admin/operator-pause" and self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to make changes."})
                    paused = self.read_json().get("paused")
                    if not isinstance(paused, bool):
                        raise ValueError("Choose pause or resume.")
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT settings FROM sites WHERE site_id=?", (site,)).fetchone()
                    if not row:
                        raise ValueError("Select a saved store.")
                    previous = json.loads(row["settings"])
                    current = {**previous, "operator_paused": paused}
                    db.execute("UPDATE sites SET settings=? WHERE site_id=?", (json.dumps(current), site))
                    operator_console.settings_audit(db, scope, site, previous, current)
                    db.commit()
                    return self.respond(200, {"paused": paused})
            if path == "/admin/occasion-options" and self.command == "GET":
                overrides = occasion_overrides(db)
                library = {**SCENARIOS, **custom_occasions(db)}
                return self.respond(200, {"options": [{"id": key, "label": overrides.get(key, {}).get("label") or value[0],
                    "enabled": overrides.get(key, {}).get("enabled", True)} for key, value in library.items()
                    if not scope or overrides.get(key, {}).get("enabled", True)],
                                          "defaults": occasion_defaults(db), "legacy_defaults": DEFAULT_OCCASIONS, "limit": MAX_OCCASIONS})
            if path in ("/admin/occasion-draft", "/admin/occasion-defaults") and self.command == "POST":
                if scope or self.headers.get("Origin") != self.server.base:
                    return self.respond(403, {"error": "Operator access required"})
                body = self.read_json()
                if path == "/admin/occasion-defaults":
                    db.execute("BEGIN IMMEDIATE")
                    selection = body.get("selection")
                    library = {*SCENARIOS, *custom_occasions(db)}
                    overrides = occasion_overrides(db)
                    if (not isinstance(selection, list) or len(selection) != MAX_OCCASIONS or any(
                        not isinstance(key, str) or key not in library or not overrides.get(key, {}).get("enabled", True)
                        for key in selection
                    ) or len(set(selection)) != MAX_OCCASIONS):
                        raise ValueError("Choose exactly 14 different available occasions.")
                    before = occasion_defaults(db)
                    db.execute("INSERT OR REPLACE INTO occasion_defaults VALUES (1,?)", (json.dumps(selection),))
                    operator_console.audit(db, scope, "", "Default occasions",
                                           {"selection": {"before": before, "after": selection}} if before != selection else {})
                    db.commit()
                    return self.respond(200, {"updated": True})
                key, label, terms = draft_occasion(body)
                if body.get("action") == "create":
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM custom_occasions WHERE id=?", (key,)).fetchone():
                        raise ValueError("This occasion ID already exists.")
                    if db.execute("SELECT COUNT(*) FROM custom_occasions").fetchone()[0] >= 100:
                        raise ValueError("The custom occasion library is full.")
                    db.execute("INSERT INTO custom_occasions VALUES (?,?,?)", (key, label, json.dumps(terms)))
                    operator_console.audit(db, scope, "", f"Occasion created · {key}", {"label": {"before": None, "after": label}})
                    db.commit()
                    return self.respond(201, {"created": True, "id": key})
                if body.get("action") != "preview":
                    raise ValueError("Choose preview or create.")
                target = site or "local-demo"
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                if not record:
                    raise ValueError("Select a store to preview its approved feeds.")
                settings = channel_settings(db, target, json.loads(record["settings"]))
                trial = {**settings, "enabled": True, "merchant_paused": False, "operator_paused": False, "preview": True,
                         "scenarios_enabled": True, "selected_scenarios": [key], "_custom_occasions": {key: (label, terms)},
                         "rules": {"occasion-preview": {"title": label}}, "limit": 12}
                result = offers(trial, "occasion-preview", key)
                return self.respond(200, {"site": target, "offers": result["offers"] if result.get("scenario") == key else []})
            if path == "/admin/occasion-control" and self.command == "POST":
                if scope or self.headers.get("Origin") != self.server.base:
                    return self.respond(403, {"error": "Operator access required"})
                body = self.read_json()
                key, label, enabled = (body.get(name) for name in ("id", "label", "enabled"))
                library = {**SCENARIOS, **custom_occasions(db)}
                if not isinstance(key, str) or key not in library or not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or not isinstance(enabled, bool):
                    raise ValueError("Choose an occasion and enter a name of up to 80 characters.")
                db.execute("BEGIN IMMEDIATE")
                before = occasion_overrides(db).get(key, {"label": library[key][0], "enabled": True})
                after = {"label": label.strip(), "enabled": enabled}
                db.execute("INSERT OR REPLACE INTO occasion_overrides VALUES (?,?,?)", (key, after["label"], enabled))
                operator_console.audit(db, scope, "", f"Occasion · {key}", {
                    name: {"before": before[name], "after": after[name]} for name in after if before[name] != after[name]
                })
                db.commit()
                return self.respond(200, {"updated": True})
            if path == "/admin/occasion-overview" and self.command == "GET":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                enabled = defaultdict(int)
                for row in db.execute("SELECT settings FROM sites"):
                    settings = json.loads(row["settings"])
                    if settings.get("scenarios_enabled", True):
                        for key in set(settings.get("selected_scenarios", DEFAULT_OCCASIONS)):
                            enabled[key] += 1
                counts = {row["scenario"]: dict(row) for row in db.execute("""SELECT json_extract(payload,'$.scenario') AS scenario,
                    SUM(event_type='offer_impression') AS impressions,
                    SUM(event_type='collection_item_saved') AS saves, SUM(event_type='offer_clicked') AS clicks
                    FROM events WHERE received_at>=? AND event_type IN ('offer_impression','collection_item_saved','offer_clicked')
                    AND scenario IS NOT NULL GROUP BY scenario""", (int(time.time()) - 30 * 86400,))}
                overrides = occasion_overrides(db)
                defaults = set(occasion_defaults(db))
                return self.respond(200, [{"id": key, "label": overrides.get(key, {}).get("label") or label,
                    "enabled": overrides.get(key, {}).get("enabled", True), "stores": enabled[key], "default": key in defaults,
                    **{name: counts.get(key, {}).get(name, 0) for name in ("impressions", "saves", "clicks")}}
                    for key, (label, _) in {**SCENARIOS, **custom_occasions(db)}.items()])
            if path == "/admin/occasion-suggestions" and self.command == "GET":
                target = scope or site
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                if not record:
                    raise ValueError("Select a saved store first.")
                settings = channel_settings(db, target, json.loads(record["settings"]))
                options, _ = catalog_scenarios(storefront_catalog(settings), enabled_catalogs(settings), custom=custom_occasions(db))
                overrides = occasion_overrides(db)
                options = [option for option in options if overrides.get(option["id"], {}).get("enabled", True)]
                return self.respond(200, {"suggested": [option["id"] for option in options[:MAX_OCCASIONS]]})
            if path == "/admin/store-network" and self.command in ("GET", "POST"):
                target = scope or site
                if not db.execute("SELECT 1 FROM sites WHERE site_id=?", (target,)).fetchone():
                    raise ValueError("Select a saved store.")
                if self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to make changes."})
                    body = self.read_json()
                    db.execute("BEGIN IMMEDIATE")
                    result = store_network.update(db, target, body)
                    db.commit()
                    return self.respond(200, result)
                return self.respond(200, store_network.overview(db, target))
            if path == "/admin/bundle-insights" and self.command == "GET":
                days = int(query.get("days", ["30"])[0])
                if days not in (7, 30, 90):
                    raise ValueError("Choose a 7-, 30-, or 90-day window")
                target = scope or site
                rows = store_network.bundle_insights(db, target, int(time.time()) - days * 86400)
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                if rows and record:
                    settings = channel_settings(db, target, json.loads(record["settings"]))
                    ids = list(dict.fromkeys(row["offer_id"] for row in rows if PRODUCT_ID.fullmatch(row["offer_id"])))
                    labels = {}
                    for start in range(0, len(ids), 25):
                        for offer in collection_offers(settings, ids[start:start + 25]):
                            labels[offer["id"]] = offer["title"]
                    for row in rows:
                        row["offer_title"] = labels.get(row["offer_id"], row["offer_id"])
                return self.respond(200, rows)
            if path == "/admin/connected-products" and self.command in ("GET", "POST"):
                target = scope or site
                if self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to make changes."})
                    body = self.read_json()
                    product = body.get("product_id")
                    if body.get("action") == "remove":
                        if not isinstance(product, str) or not PRODUCT_ID.fullmatch(product):
                            raise ValueError("Invalid product ID")
                        db.execute("BEGIN IMMEDIATE")
                        row = db.execute("SELECT url FROM connected_products WHERE site_id=? AND product_id=?",
                                         (target, product)).fetchone()
                        if not row:
                            return self.respond(404, {"error": "Product not found."})
                        if row["url"]:
                            page = urlsplit(row["url"]).path.rstrip("/") or "/"
                            db.execute("DELETE FROM storefront_product_pages WHERE site_id=? AND path=?", (target, page))
                            db.execute("DELETE FROM product_page_checks WHERE site_id=? AND path=?", (target, page))
                        db.execute("DELETE FROM connected_products WHERE site_id=? AND product_id=?", (target, product))
                        db.commit()
                        return self.respond(200, {"removed": True})
                    if not isinstance(product, str) or not PRODUCT_ID.fullmatch(product) or any(
                        not isinstance(body.get(key), bool) for key in ("widget", "analytics")
                    ):
                        raise ValueError("Invalid product settings")
                    db.execute("BEGIN IMMEDIATE")
                    previous = db.execute("SELECT widget,analytics FROM connected_products WHERE site_id=? AND product_id=?",
                                          (target, product)).fetchone()
                    changed = db.execute("UPDATE connected_products SET widget=?,analytics=? WHERE site_id=? AND product_id=?",
                                         (body["widget"], body["analytics"], target, product)).rowcount
                    if previous:
                        operator_console.audit(db, scope, target, f"Product controls · {product}", {
                            key: {"before": bool(previous[key]), "after": body[key]}
                            for key in ("widget", "analytics") if bool(previous[key]) != body[key]
                        })
                    db.commit()
                    return self.respond(200 if changed else 404, {"updated": bool(changed)})
                store = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                config = json.loads(store["settings"]) if store else {}
                if target != "local-demo" and config.get("platform") in ("custom", "shopify", "woocommerce"):
                    rows = db.execute("""SELECT products.* FROM connected_products AS products
                        JOIN storefront_product_pages AS pages ON pages.site_id=products.site_id
                          AND rtrim(products.url, '/')=rtrim(? || pages.path, '/')
                        WHERE products.site_id=? ORDER BY products.seen DESC, products.product_id""",
                        (config["origin"], target)).fetchall()
                else:
                    rows = db.execute("""SELECT * FROM connected_products WHERE site_id=?
                        ORDER BY seen DESC, product_id""", (target,)).fetchall()
                return self.respond(200, [dict(row) for row in rows])
            if path == "/admin/rakuten-report" and self.command in ("GET", "POST"):
                target = scope or site
                linked = db.execute("SELECT sid FROM rakuten_workspaces WHERE site_id=?", (target,)).fetchone()
                sid = linked["sid"] if linked else ""
                if not sid:
                    if self.command == "GET":
                        return self.respond(200, {"sid": "", "totals": []})
                    raise ValueError("Connect a store-owned Rakuten channel first.")
                if self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to import a report."})
                    body = self.read_json()
                    if body.get("sid") != sid:
                        raise ValueError("The report must belong to the connected SID.")
                    count = rakuten_reports.import_rows(db, target, sid, body.get("csv"))
                    db.commit()
                    return self.respond(200, {"imported": count})
                days = int(query.get("days", ["30"])[0])
                if days not in (7, 30, 90):
                    raise ValueError("Choose a 7-, 30-, or 90-day window")
                totals = db.execute("""SELECT currency, COUNT(*) AS transactions,
                    SUM(sales_minor) / 10000.0 AS sales, SUM(commission_minor) / 10000.0 AS commission
                    FROM rakuten_report_rows WHERE site_id=? AND sid=? AND report_date >= date('now', ?)
                    GROUP BY currency ORDER BY currency""", (target, sid, f"-{days - 1} days")).fetchall()
                products = db.execute("""SELECT mid, sku, currency, COUNT(*) AS transactions,
                    SUM(sales_minor) / 10000.0 AS sales, SUM(commission_minor) / 10000.0 AS commission
                    FROM rakuten_report_rows WHERE site_id=? AND sid=? AND report_date >= date('now', ?)
                    GROUP BY mid, sku, currency ORDER BY transactions DESC, mid, sku LIMIT 100""",
                    (target, sid, f"-{days - 1} days")).fetchall()
                return self.respond(200, {"sid": sid, "totals": [dict(row) for row in totals],
                                          "products": [dict(row) for row in products]})
            if path == "/admin/rakuten-workspace" and self.command in ("GET", "POST"):
                target = scope or site
                store_record = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                if not store_record:
                    raise ValueError("Select a saved store first.")
                store_settings = json.loads(store_record["settings"])
                row = db.execute("SELECT sid, partners FROM rakuten_workspaces WHERE site_id=?", (target,)).fetchone()
                sid = row["sid"] if row else ""
                partners = json.loads(row["partners"]) if row else {}
                if self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to make changes."})
                    body = self.read_json()
                    action = body.get("action")
                    if action in ("shared-seen", "shared-add"):
                        mid = body.get("mid")
                        if not any(feed["mid"] == mid for feed in shared_rakuten_feeds()):
                            raise ValueError("This shared feed is no longer available.")
                        db.execute("BEGIN IMMEDIATE")
                        current = json.loads(db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()[0])
                        if current.get("offer_source", "shared") != "shared":
                            raise ValueError("Select Shared BuyGet feeds as the active source first.")
                        db.execute("INSERT OR IGNORE INTO shared_feed_seen(site_id, mid) VALUES (?, ?)", (target, mid))
                        if action == "shared-add":
                            key = f"rakuten:{mid}"
                            merchants = list(dict.fromkeys(value if ":" in value else f"rakuten:{value}"
                                                           for value in current["merchants"]))
                            if key not in merchants:
                                merchants.append(key)
                            disabled = [value for value in current.get("disabled_partners", []) if value != key]
                            db.execute("""UPDATE sites SET settings=json_set(settings, '$.merchants', json(?),
                                '$.disabled_partners', json(?)) WHERE site_id=?""",
                                (json.dumps(merchants), json.dumps(disabled), target))
                    elif action == "sync":
                        sid = body.get("sid")
                        sid = sid.strip() if isinstance(sid, str) else ""
                        if not re.fullmatch(r"[0-9]{1,20}", sid):
                            raise ValueError("Enter a numeric Rakuten SID.")
                        partners = read_rakuten_partners(body.get("token"))
                        db.execute("""INSERT INTO rakuten_workspaces (site_id, sid, partners, queued) VALUES (?, ?, ?, '{}')
                            ON CONFLICT(site_id) DO UPDATE SET
                                sid=excluded.sid, partners=excluded.partners""", (target, sid, json.dumps(partners)))
                    elif action == "source":
                        source = body.get("source")
                        if source not in ("own", "shared"):
                            raise ValueError("Choose an offer source.")
                        db.execute("BEGIN IMMEDIATE")
                        current = json.loads(db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()[0])
                        if not current.get("preview") and scope:
                            raise ValueError("Ask the BuyGet operator to approve switching a live placement.")
                        linked = db.execute("SELECT sid FROM rakuten_workspaces WHERE site_id=?", (target,)).fetchone()
                        selected_sid = linked["sid"] if source == "own" and linked else ""
                        if source == "own":
                            check = db.execute("SELECT result FROM connection_checks WHERE site_id=?", (target,)).fetchone()
                            result = json.loads(check["result"]) if check and check["result"] else {}
                            trial = channel_settings(db, target, {**current, "offer_source": "own", "own_sid": selected_sid})
                            if not (result.get("mount_found") and result.get("product_detected") and trial["merchants"]):
                                raise ValueError("Verify the installation and import at least one feed from an active partnership first.")
                        db.execute("UPDATE sites SET settings=json_set(settings, '$.offer_source', ?, '$.own_sid', ?) WHERE site_id=?",
                                   (source, selected_sid, target))
                        operator_console.settings_audit(db, scope, target, current,
                                                        {**current, "offer_source": source, "own_sid": selected_sid})
                    else:
                        raise ValueError("Choose a Rakuten workspace action.")
                    db.commit()
                    return self.respond(200, {"updated": True})
                source = ROOT.parent / "rakuten_catalog/data/advertisers.csv"
                path = private_catalog(target, sid)
                if path is not None and path.resolve() == CATALOG.resolve():
                    path = None
                complete, relationships = unpack_relationships(partners)
                enabled = set(enabled_catalogs(store_settings))
                assigned = {value.removeprefix("rakuten:") for value in store_settings["merchants"]}
                seen = {row[0] for row in db.execute("SELECT mid FROM shared_feed_seen WHERE site_id=?", (target,))}
                available = {feed["mid"]: feed for feed in shared_rakuten_feeds(include_unverified=True)}
                # The operator's local-demo workspace holds the shared BuyGet channel.
                shared_channel = db.execute(
                    "SELECT partners FROM rakuten_workspaces WHERE site_id='local-demo'"
                ).fetchone()
                if shared_channel:
                    _, shared_relationships = unpack_relationships(json.loads(shared_channel["partners"]))
                    for mid, relationship in shared_relationships.items():
                        if relationship["status"] == "active" and relationship.get("advertiser_status") != "inactive":
                            available.setdefault(mid, {"mid": mid, "name": relationship["name"],
                                                       "products": 0, "updated": None})
                            if not available[mid].get("eligible"):
                                available[mid]["name"] = relationship["name"]
                shared_feeds = [
                    {**feed, "enabled": bool(feed.get("eligible")) and f"rakuten:{feed['mid']}" in enabled,
                     "new": feed["mid"] not in seen and feed["mid"] not in assigned}
                    for feed in sorted(available.values(), key=lambda row: row["name"].casefold())
                ]
                if store_settings.get("offer_source") == "own":
                    effective = channel_settings(db, target, store_settings)
                    own_mids = set(enabled_catalogs(effective))
                    connected = [{**feed, "enabled": True} for feed in shared_rakuten_feeds(path)
                                 if f"rakuten:{feed['mid']}" in own_mids] if path and own_mids else []
                else:
                    connected = [feed for feed in shared_feeds if feed["enabled"]]
                return self.respond(200, {"sid": sid, "partners": relationships, "relationships_complete": complete,
                                          "offer_source": store_settings.get("offer_source", "shared"),
                                          "sftp_configured": path is not None, "feeds": feed_dates(path),
                                          "shared_feeds": shared_feeds,
                                          "connected_feeds": connected,
                                          "directory": rakuten_directory(source, CATALOG)})
            if path == "/admin/operator-password" and self.command == "POST":
                if scope or self.headers.get("Origin") != self.server.base:
                    return self.respond(403, {"error": "Operator access required"})
                body = self.read_json()
                password = body.get("password")
                if (not isinstance(password, str) or not 16 <= len(password) <= 256
                        or any(not 33 <= ord(char) <= 126 for char in password)):
                    raise ValueError("Use 16–256 printable ASCII characters without spaces")
                current = self.headers.get("Authorization", "").removeprefix("Bearer ")
                db.execute("BEGIN IMMEDIATE")
                record = db.execute("SELECT salt, digest FROM operator_password WHERE id=1").fetchone()
                if not operator_password_matches(current, record):
                    return self.respond(403, {"error": "Sign in with the current operator password first"})
                if operator_password_matches(password, record):
                    raise ValueError("Choose a different password")
                salt = secrets.token_bytes(16)
                digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
                db.execute("INSERT OR REPLACE INTO operator_password VALUES (1, ?, ?)", (salt, digest))
                db.commit()
                return self.respond(200, {"updated": True})
            if path == "/admin/overview" and self.command == "GET":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                days = int(query.get("days", ["7"])[0])
                if days not in (7, 30, 90):
                    raise ValueError("Choose a 7-, 30-, or 90-day window")
                recent = int(time.time()) - days * 86400
                rows = db.execute("""
                    SELECT sites.site_id, sites.settings, checks.checked_at, checks.result,
                        COUNT(events.event_id) AS events,
                        COUNT(DISTINCT NULLIF(events.session_id, '')) AS sessions,
                        COUNT(CASE WHEN event_type='offer_clicked' THEN 1 END) AS clicks,
                        COUNT(CASE WHEN event_type='purchase_completed' AND source='server' THEN 1 END) AS orders,
                        COUNT(CASE WHEN event_type='product_viewed' THEN 1 END) AS views,
                        MAX(events.received_at) AS last_event
                    FROM sites
                    LEFT JOIN events ON events.site_id=sites.site_id AND events.received_at>=?
                    LEFT JOIN connection_checks AS checks ON checks.site_id=sites.site_id
                    GROUP BY sites.site_id ORDER BY sites.site_id
                """, (recent,)).fetchall()
                overview = []
                for row in rows:
                    settings = json.loads(row["settings"])
                    check = json.loads(row["result"]) if row["result"] else {}
                    overview.append({
                        "site_id": row["site_id"], "origin": settings["origin"], "platform": settings["platform"],
                        "catalogs": len(enabled_catalogs(settings)), "enabled": settings["enabled"],
                        "preview": settings.get("preview", False), "paused": settings.get("merchant_paused", False),
                        "operator_paused": settings.get("operator_paused", False), "market": settings.get("market", ""),
                        "events": row["events"], "sessions": row["sessions"], "last_event": row["last_event"],
                        "clicks": row["clicks"], "orders": row["orders"], "views": row["views"],
                        "offer_source": settings.get("offer_source", "shared"),
                        "checked_at": row["checked_at"], "widget_verified": check.get("mount_found") and check.get("product_detected"),
                    })
                return self.respond(200, overview)
            if path == "/admin/merchant-key" and self.command == "POST":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                site_id = self.read_json().get("site_id")
                if not isinstance(site_id, str) or not db.execute("SELECT 1 FROM sites WHERE site_id=?", (site_id,)).fetchone():
                    raise ValueError("Save this store before issuing a merchant key")
                token = secrets.token_urlsafe(32)
                db.execute("""INSERT INTO merchant_access VALUES (?, ?) ON CONFLICT(site_id)
                    DO UPDATE SET token_hash=excluded.token_hash""", (site_id, hashlib.sha256(token.encode()).hexdigest()))
                db.commit()
                return self.respond(200, {"merchant_key": token})
            if path == "/admin/product-pages" and self.command in ("GET", "POST"):
                target = scope or site
                row = db.execute("SELECT settings FROM sites WHERE site_id=?", (target,)).fetchone()
                if not row or json.loads(row["settings"]).get("platform") not in ("custom", "shopify", "woocommerce"):
                    return self.respond(404, {"error": "Product pages are unavailable for this store"})
                if self.command == "POST":
                    if self.headers.get("Origin") != self.server.base:
                        return self.respond(403, {"error": "Open the BuyGet console to make changes."})
                    body = self.read_json()
                    page = body.get("path")
                    action = body.get("action")
                    if (not isinstance(page, str) or not page.startswith("/") or page.startswith("//")
                            or len(page) > 1000 or re.search(r"[\x00-\x20\x7f?#\\]", page)):
                        raise ValueError("Invalid product page path")
                    page = page.rstrip("/") or "/"
                    if action in ("add", "retry"):
                        if action == "add":
                            db.execute("INSERT OR IGNORE INTO storefront_product_pages VALUES (?,?)", (target, page))
                        elif not db.execute("SELECT 1 FROM storefront_product_pages WHERE site_id=? AND path=?",
                                            (target, page)).fetchone():
                            return self.respond(404, {"error": "Product page not found"})
                        challenge = secrets.token_urlsafe(24)
                        expires_at = int(time.time()) + 600
                        db.execute("""INSERT INTO product_page_checks (site_id,path,challenge_hash,expires_at)
                            VALUES (?,?,?,?) ON CONFLICT(site_id,path) DO UPDATE SET challenge_hash=excluded.challenge_hash,
                            expires_at=excluded.expires_at, checked_at=NULL, result=NULL""",
                            (target, page, hashlib.sha256(challenge.encode()).hexdigest(), expires_at))
                        origin = json.loads(row["settings"])["origin"]
                        # Preserve the trailing slash used by the storefront.
                        url = origin + body["path"] + "?" + urlencode({"buyget_check": challenge})
                        db.commit()
                        return self.respond(200, {"path": page, "url": url, "expires_at": expires_at})
                    if action != "remove":
                        raise ValueError("Invalid product page action")
                    db.execute("DELETE FROM storefront_product_pages WHERE site_id=? AND path=?", (target, page))
                    db.execute("DELETE FROM product_page_checks WHERE site_id=? AND path=?", (target, page))
                    db.commit()
                origin = json.loads(row["settings"])["origin"]
                pages = db.execute("""SELECT pages.path, checks.result, checks.expires_at,
                       EXISTS (SELECT 1 FROM connected_products AS products WHERE products.site_id=pages.site_id
                               AND ((checks.result IS NULL AND rtrim(products.url, '/')=rtrim(? || pages.path, '/'))
                               OR products.product_id=json_extract(checks.result, '$.product_id'))) AS discovered
                       FROM storefront_product_pages AS pages LEFT JOIN product_page_checks AS checks
                       ON checks.site_id=pages.site_id AND checks.path=pages.path
                       WHERE pages.site_id=? ORDER BY pages.path""", (origin, target)).fetchall()
                return self.respond(200, [{
                    "path": item["path"], "expires_at": item["expires_at"],
                    "status": "verified" if item["discovered"] and item["expires_at"] is None else
                              "checked" if item["result"] else
                              "pending" if (item["expires_at"] or 0) >= time.time() else "unverified",
                    "discovered": bool(item["discovered"]),
                    "result": json.loads(item["result"]) if item["result"] else None,
                } for item in pages])
            if path == "/admin/connection" and self.command in ("GET", "POST"):
                target_site = scope or site
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (target_site,)).fetchone()
                if not record:
                    return self.respond(404, {"error": "Unknown store"})
                settings = json.loads(record["settings"])
                if self.command == "POST":
                    product_path = self.read_json().get("product_path", "")
                    if not isinstance(product_path, str) or not product_path.startswith("/") or product_path.startswith("//") or len(product_path) > 1000:
                        raise ValueError("Enter the product path starting with /")
                    if any(ord(char) < 32 or char == "\\" for char in product_path):
                        raise ValueError("Invalid product path")
                    target = urlsplit(settings["origin"] + product_path)
                    challenge = secrets.token_urlsafe(24)
                    expires_at = int(time.time()) + 600
                    args = parse_qs(target.query, keep_blank_values=True)
                    args["buyget_check"] = [challenge]
                    url = urlunsplit(target._replace(query=urlencode(args, doseq=True)))
                    db.execute("""INSERT INTO connection_checks (site_id, challenge_hash, expires_at) VALUES (?,?,?)
                        ON CONFLICT(site_id) DO UPDATE SET challenge_hash=excluded.challenge_hash,
                            expires_at=excluded.expires_at, checked_at=NULL, result=NULL""",
                        (target_site, hashlib.sha256(challenge.encode()).hexdigest(), expires_at))
                    db.commit()
                    return self.respond(200, {"url": url, "expires_at": expires_at})
                check = db.execute("SELECT expires_at, checked_at, result FROM connection_checks WHERE site_id=?", (target_site,)).fetchone()
                if not check:
                    return self.respond(200, {"status": "unstarted"})
                if check["result"]:
                    return self.respond(200, {"status": "checked", "checked_at": check["checked_at"], **json.loads(check["result"])})
                return self.respond(200, {"status": "pending" if check["expires_at"] >= time.time() else "expired"})
            if path == "/admin/gift-promotions":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                if self.command == "GET":
                    records = db.execute("SELECT * FROM gift_promotions ORDER BY ends_at DESC LIMIT 100").fetchall()
                    return self.respond(200, [dict(row) for row in records])
                if self.command == "POST":
                    body = self.read_json()
                    if body.get("expire") is True:
                        db.execute("UPDATE gift_promotions SET ends_at=MIN(ends_at, ?) WHERE offer_id=?",
                                   (int(time.time()), str(body.get("offer_id", ""))))
                    else:
                        save_gift_promotion(db, body)
                    db.commit()
                    return self.respond(200, {"saved": True})
            if path == "/admin/gift-promotion-candidates" and self.command == "POST":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                body = self.read_json()
                return self.respond(200, giftcard_coupon_candidates(str(body.get("mid", "")), body.get("token", "")))
            if path == "/admin/sites" and self.command == "GET":
                return self.respond(200, [{"site_id": row["site_id"], **json.loads(row["settings"])}
                                          for row in db.execute("""SELECT site_id, settings FROM sites
                                              WHERE ?='' OR site_id=? ORDER BY site_id""", (scope, scope))])
            if path == "/admin/partners" and self.command == "GET":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
                    catalog.row_factory = sqlite3.Row
                    rows = catalog.execute("""
                        SELECT p.network, p.merchant_id, p.network_id, p.name, p.advertiser_status, p.category,
                            (EXISTS (SELECT 1 FROM storefront_items s WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.kind='product')
                             OR (p.network='rakuten' AND EXISTS (SELECT 1 FROM products r WHERE r.mid=p.merchant_id))) AS has_products,
                            (SELECT COUNT(*) FROM storefront_items s WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.kind='product') AS snapshot_rows,
                            (SELECT MAX(source_updated_at) FROM storefront_items s WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.kind='product') AS snapshot_at,
                            (SELECT COUNT(*) FROM storefront_items s WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.kind IN ('text','banner')) AS creative_count,
                            (SELECT MAX(updated_at) FROM products r WHERE p.network='rakuten' AND r.mid=p.merchant_id) AS product_search_at
                        FROM active_partners p ORDER BY p.network, p.name COLLATE NOCASE
                    """).fetchall()
                directory = rakuten_directory(ROOT.parent / "rakuten_catalog/data/advertisers.csv", CATALOG)
                result = []
                for row in rows:
                    partner = dict(row)
                    profile = read_advertiser_profile(CATALOG, partner["merchant_id"], partner["network_id"],
                                                      network=partner["network"])
                    if profile:
                        partner.update({key: value for key, value in profile.items() if value and key != "merchant_id"})
                    if partner["network"] == "rakuten":
                        fallback = directory.get(partner["merchant_id"], {})
                        if not profile:
                            partner["name"] = fallback.get("name") or partner["name"]
                            partner["url"] = fallback.get("website", "")
                            partner["logo_url"] = fallback.get("logo_url", "")
                            partner["description"] = fallback.get("description", "")
                            partner["ships_to"] = fallback.get("ships_to", "")
                    partner["id"] = partner.pop("merchant_id")
                    partner["status"] = partner["advertiser_status"]
                    partner["has_products"] = bool(partner.pop("has_products"))
                    partner["snapshot_rows"] = partner.pop("snapshot_rows")
                    partner["snapshot_at"] = partner.pop("snapshot_at")
                    partner["creative_count"] = partner.pop("creative_count")
                    partner["product_search_at"] = partner.pop("product_search_at")
                    result.append(partner)
                return self.respond(200, result)
            if path == "/admin/cj-feeds" and self.command == "POST":
                if scope or self.headers.get("Origin") != self.server.base:
                    return self.respond(403, {"error": "Operator access from the BuyGet console is required."})
                body = self.read_json()
                action = body.get("action")
                company = str(body.get("company", ""))
                advertiser = str(body.get("advertiser", ""))
                token = body.get("token", "")
                if (action not in ("sync_advertisers", "discover", "import")
                        or not re.fullmatch(r"[0-9]{1,20}", company)
                        or not isinstance(token, str) or not 10 <= len(token.strip()) <= 4096):
                    raise ValueError("Enter a valid Company CID and CJ Personal Access Token.")
                token = token.strip()
                try:
                    if action == "sync_advertisers":
                        count = cj_advertisers.import_profiles(CATALOG, company, token)
                        return self.respond(200, {"advertisers": count})
                    if not re.fullmatch(r"[0-9]{1,20}", advertiser):
                        raise ValueError("Choose a CJ advertiser from the list.")
                    if action == "discover":
                        feeds = cj_feed.discover(token, company, advertiser)
                        return self.respond(200, {"feeds": feeds})
                    feed_ids = body.get("feed_ids")
                    pid = str(body.get("pid", ""))
                    if (not isinstance(feed_ids, list) or not 1 <= len(feed_ids) <= 10
                            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,20}", value) for value in feed_ids)
                            or not re.fullmatch(r"[0-9]{1,20}", pid)):
                        raise ValueError("Select 1–10 feeds and enter the numeric publisher PID.")
                    results = cj_feed.import_selected(CATALOG, token, company, advertiser,
                                                      list(dict.fromkeys(feed_ids)), pid)
                except (OSError, ValueError, KeyError, ParseError, sqlite3.Error) as error:
                    detail = str(error).replace(token, "[REDACTED]")[:700]
                    return self.respond(502, {"error": detail or "CJ feed request failed."})
                return self.respond(200, {"results": results})
            if path == "/admin/rakuten-history" and self.command == "GET":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                mid = query.get("mid", [""])[0]
                if not re.fullmatch(r"[0-9]{1,20}", mid):
                    raise ValueError("Enter a Rakuten merchant ID")
                item = query.get("item", [""])[0]
                all_items = not item and query.get("view", [""])[0] == "all"
                offset = max(0, int(query.get("offset", ["0"])[0]))
                with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True)) as catalog:
                    catalog.row_factory = sqlite3.Row
                    if all_items:
                        rows = catalog.execute("""SELECT item_id, sku, title
                            FROM storefront_items
                            WHERE network='rakuten' AND merchant_id=? AND source='product-catalog' AND kind='product'
                            ORDER BY title COLLATE NOCASE, item_id LIMIT 21 OFFSET ?""", (mid, offset)).fetchall()
                        return self.respond(200, [dict(row) for row in rows])
                    if not catalog.execute("SELECT 1 FROM sqlite_master WHERE name='rakuten_product_history'").fetchone():
                        return self.respond(200, [])
                    sql = """SELECT item_id, sku, title, observed_at, change_type, before_value, after_value
                        FROM rakuten_product_history WHERE merchant_id=?"""
                    params = [mid]
                    if item:
                        sql += " AND item_id=?"
                        params.append(item)
                    if not item:
                        sql = """SELECT * FROM (SELECT history.*, ROW_NUMBER() OVER (
                            PARTITION BY item_id ORDER BY observed_at DESC, change_type) AS latest
                            FROM (""" + sql + """) AS history) WHERE latest=1
                            ORDER BY observed_at DESC, item_id LIMIT 21 OFFSET ?"""
                        params.append(offset)
                    else:
                        sql += " ORDER BY observed_at DESC, change_type"
                    changes = catalog.execute(sql, params).fetchall()
                return self.respond(200, [dict(row) for row in changes])
            if path == "/admin/partner-items" and self.command == "GET":
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                result = partner_items(query)
                if result is None:
                    return self.respond(404, {"error": "Unknown partner"})
                return self.respond(200, result)
            if path == "/admin/partner-refresh" and self.command in ("GET", "POST"):
                if scope:
                    return self.respond(403, {"error": "Operator access required"})
                if self.command == "GET":
                    return self.respond(200, PARTNER_REFRESH.status())
                body = self.read_json()
                if not PARTNER_REFRESH.start(body.get("action"), body.get("mid"), body.get("token"), body.get("ftp")):
                    return self.respond(409, {"error": "A Rakuten refresh is already running"})
                return self.respond(202, PARTNER_REFRESH.status())
            if path == "/admin/merchant-catalogs" and self.command == "GET":
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (scope or site,)).fetchone()
                if not record:
                    return self.respond(404, {"error": "Unknown store"})
                settings = json.loads(record["settings"])
                if not settings["merchants"]:
                    return self.respond(200, [])
                with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
                    picks = []
                    for merchant in settings["merchants"]:
                        identifier = merchant if ":" in merchant else "rakuten:" + merchant
                        row = catalog.execute("SELECT name FROM active_partners WHERE network=? AND merchant_id=?",
                                              identifier.split(":", 1)).fetchone()
                        picks.append({"id": identifier, "name": row[0] if row else identifier,
                                      "enabled": identifier not in settings.get("disabled_partners", [])})
                return self.respond(200, picks)
            if path == "/admin/sites" and self.command == "POST":
                body = self.read_json()
                site = body.get("site_id", "")
                if not isinstance(site, str) or not ID.fullmatch(site):
                    raise ValueError("Enter a valid store ID")
                db.execute("BEGIN IMMEDIATE")
                if scope:
                    if site != scope:
                        return self.respond(403, {"error": "This store is outside your account"})
                    stored = json.loads(db.execute("SELECT settings FROM sites WHERE site_id=?", (scope,)).fetchone()["settings"])
                    settings = clean_settings({**stored, **{key: body[key] for key in
                        ("mount", "limit", "rules", "default_rule", "disabled_partners", "merchant_paused",
                         "analytics_enabled", "layout", "offer_columns", "widget_appearance", "scenarios_enabled", "saved_panel", "selected_scenarios", "market") if key in body}},
                                              custom_occasions(db))
                    if stored.get("self_service"):
                        settings["self_service"] = True
                    settings["offer_source"] = stored.get("offer_source", "shared")
                    settings["own_sid"] = stored.get("own_sid", "")
                    settings["operator_paused"] = stored.get("operator_paused", False)
                    settings["publish_after_verification"] = stored.get("publish_after_verification", False) and stored["mount"] == settings["mount"]
                    if stored["mount"] != settings["mount"]:
                        db.execute("DELETE FROM connection_checks WHERE site_id=?", (scope,))
                        db.execute("DELETE FROM product_page_checks WHERE site_id=?", (scope,))
                    db.execute("UPDATE sites SET settings=? WHERE site_id=?", (json.dumps(settings), scope))
                    operator_console.settings_audit(db, scope, site, stored, settings)
                    db.commit()
                    return self.respond(200, {"site_id": scope})
                existing = db.execute("SELECT settings FROM sites WHERE site_id=?", (site,)).fetchone()
                previous = json.loads(existing["settings"]) if existing else {}
                new_allowed = {value if ":" in value else "rakuten:" + value for value in body.get("merchants", [])
                               if isinstance(value, str)}
                settings = clean_settings({"selected_scenarios": previous.get("selected_scenarios", list(DEFAULT_OCCASIONS)) if existing else occasion_defaults(db),
                                           **body, "disabled_partners": [
                    value for value in previous.get("disabled_partners", []) if value in new_allowed
                ], "merchant_paused": previous.get("merchant_paused", False)}, custom_occasions(db))
                settings["offer_source"] = previous.get("offer_source", "shared")
                settings["own_sid"] = previous.get("own_sid", "")
                settings["operator_paused"] = previous.get("operator_paused", False)
                placement_changed = previous and (settings["origin"] != previous["origin"] or settings["mount"] != previous["mount"])
                if previous.get("self_service"):
                    settings["self_service"] = True
                    if settings["enabled"] and not settings["preview"] and (
                        placement_changed or previous.get("preview") or not previous.get("enabled")
                    ):
                        check = db.execute("SELECT result FROM connection_checks WHERE site_id=?", (site,)).fetchone()
                        result = json.loads(check["result"]) if check and check["result"] else {}
                        if placement_changed or not (result.get("mount_found") and result.get("product_detected")):
                            raise ValueError("Verify the installation on the current storefront before enabling live links")
                if placement_changed:
                    db.execute("DELETE FROM connection_checks WHERE site_id=?", (site,))
                    db.execute("DELETE FROM product_page_checks WHERE site_id=?", (site,))
                settings["publish_after_verification"] = previous.get("publish_after_verification", False) and not placement_changed and settings["preview"]
                key = body.get("server_key", "")
                if key and (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{32,256}", key)):
                    raise ValueError("Use 32–256 letters, digits or _, ., ~, -")
                db.execute("""
                    INSERT INTO sites VALUES (?, ?, ?) ON CONFLICT(site_id) DO UPDATE SET
                    settings=excluded.settings, server_key=COALESCE(NULLIF(excluded.server_key, ''), sites.server_key)
                """, (site, json.dumps(settings), key))
                operator_console.settings_audit(db, scope, site, previous, settings)
                db.commit()
                return self.respond(200, {"site_id": site})
            if path == "/admin/preview" and self.command == "GET":
                product = query.get("product", [""])[0]
                if not PRODUCT_ID.fullmatch(product):
                    raise ValueError("Enter a product ID to preview")
                record = db.execute("SELECT settings FROM sites WHERE site_id=?", (scope or site,)).fetchone()
                if not record:
                    return self.respond(404, {"error": "Unknown store"})
                settings = channel_settings(db, scope or site, {**json.loads(record["settings"]), "preview": True,
                                            "_occasion_overrides": occasion_overrides(db), "_custom_occasions": custom_occasions(db)})
                result = offers(settings, product)
                return self.respond(200, result if settings.get("_own_rakuten") else active_gift_promotions(result))
            if path == "/admin/analytics-events" and self.command == "GET":
                site = scope or site
                days = int(query.get("days", ["30"])[0])
                size = int(query.get("size", ["15"])[0])
                page = int(query.get("page", ["1"])[0])
                if days not in (7, 30, 90) or size not in (15, 30, 50) or page < 1:
                    raise ValueError("Choose a valid reporting window and page.")
                since = int(time.time()) - days * 86400
                latest = db.execute("SELECT COALESCE(MAX(rowid), 0) FROM events WHERE site_id=?", (site,)).fetchone()[0]
                snapshot = min(latest, max(0, int(query.get("snapshot", [str(latest)])[0])))
                match = (site, since, snapshot)
                total = db.execute("SELECT COUNT(*) FROM events WHERE site_id=? AND received_at>=? AND rowid<=?", match).fetchone()[0]
                pages = max(1, (total + size - 1) // size)
                page = min(page, pages)
                rows = db.execute("""SELECT event_type, product_id, received_at, source,
                    COALESCE(json_extract(payload, '$.action'), '') AS action FROM events
                    WHERE site_id=? AND received_at>=? AND rowid<=?
                    ORDER BY received_at DESC, rowid DESC LIMIT ? OFFSET ?""", (*match, size, (page - 1) * size)).fetchall()
                return self.respond(200, {"rows": [dict(row) for row in rows], "page": page, "pages": pages,
                                          "total": total, "snapshot": snapshot})
            if path == "/admin/analytics" and self.command == "GET":
                site = scope or site
                days = int(query.get("days", ["30"])[0])
                if days not in (7, 30, 90):
                    raise ValueError("Choose a 7-, 30-, or 90-day window")
                since = int(time.time()) - days * 86400
                counts = db.execute("""SELECT event_type, COUNT(*) AS events, COUNT(DISTINCT NULLIF(session_id, '')) AS sessions
                    FROM events WHERE site_id=? AND received_at>=? GROUP BY event_type ORDER BY event_type""", (site, since)).fetchall()
                products = db.execute("""
                    WITH signals(product_id, views, adds, clicks, saves, orders, units) AS (
                        SELECT product_id, SUM(event_type='product_viewed'), SUM(event_type='product_added_to_cart'),
                               SUM(event_type='offer_clicked'), SUM(event_type='collection_item_saved'), 0, 0
                        FROM events WHERE site_id=:site AND received_at>=:since AND product_id!='' AND source='browser'
                        GROUP BY product_id
                        UNION ALL
                        SELECT json_extract(line.value, '$.product_id'), 0, 0, 0, 0, COUNT(DISTINCT event_id),
                               SUM(json_extract(line.value, '$.quantity'))
                        FROM events JOIN json_each(events.payload, '$.items') AS line
                        WHERE site_id=:site AND received_at>=:since AND event_type='purchase_completed' AND source='server'
                        GROUP BY json_extract(line.value, '$.product_id')
                    )
                    SELECT product_id, SUM(views) AS views, SUM(adds) AS adds, SUM(clicks) AS clicks, SUM(saves) AS saves,
                           SUM(orders) AS orders, SUM(units) AS units
                    FROM signals WHERE product_id IS NOT NULL
                    GROUP BY product_id ORDER BY views DESC, orders DESC, product_id LIMIT 100
                """, {"site": site, "since": since}).fetchall()
                offer_counts = db.execute("""SELECT json_extract(payload, '$.offer_id') AS offer_id,
                    product_id, SUM(event_type='offer_impression') AS impressions,
                    SUM(event_type='offer_clicked') AS clicks, SUM(event_type='collection_item_saved') AS saves
                    FROM events WHERE site_id=? AND received_at>=? AND event_type IN
                        ('offer_impression', 'offer_clicked', 'collection_item_saved')
                    GROUP BY product_id, offer_id ORDER BY impressions DESC, clicks DESC, offer_id LIMIT 100""", (site, since)).fetchall()
                engagement = db.execute("""SELECT
                    COALESCE(SUM(CASE WHEN event_type='page_engagement' THEN json_extract(payload, '$.active_seconds') END), 0) AS active_seconds,
                    COUNT(DISTINCT CASE WHEN event_type='scroll_depth' AND json_extract(payload, '$.depth')=100 THEN session_id END) AS full_scroll_sessions,
                    COUNT(DISTINCT NULLIF(session_id, '')) AS sessions
                    FROM events WHERE site_id=? AND received_at>=? AND source='browser'""", (site, since)).fetchone()
                actions = db.execute("""SELECT json_extract(payload, '$.action') AS action, COUNT(*) AS events
                    FROM events WHERE site_id=? AND received_at>=? AND event_type='product_action'
                    GROUP BY action ORDER BY events DESC, action""", (site, since)).fetchall()
                recent = db.execute("""SELECT event_type, product_id, received_at, source,
                    COALESCE(json_extract(payload, '$.action'), '') AS action
                    FROM events WHERE site_id=? AND received_at>=?
                    ORDER BY received_at DESC, rowid DESC LIMIT 50""", (site, since)).fetchall()
                scenarios = db.execute("""SELECT json_extract(payload, '$.scenario') AS scenario,
                    SUM(event_type='scenario_selected') AS selections, SUM(event_type='offer_impression') AS impressions,
                    SUM(event_type='collection_item_saved') AS saves, SUM(event_type='offer_clicked') AS clicks
                    FROM events WHERE site_id=? AND received_at>=? AND json_extract(payload, '$.scenario') IS NOT NULL
                    GROUP BY scenario ORDER BY selections DESC, scenario""", (site, since)).fetchall()
                activity = db.execute("""SELECT date(received_at, 'unixepoch') AS day,
                    SUM(event_type='product_viewed') AS views,
                    SUM(event_type='offer_clicked') AS clicks,
                    SUM(event_type IN ('collection_item_saved', 'own_item_saved')) AS saves,
                    SUM(event_type='product_added_to_cart') AS cart_adds,
                    SUM(event_type='purchase_completed') AS purchases
                    FROM events WHERE site_id=? AND received_at>=? GROUP BY day ORDER BY day""", (site, since)).fetchall()
                stages = db.execute("""SELECT
                    COUNT(DISTINCT CASE WHEN event_type='widget_impression' THEN NULLIF(session_id, '') END) AS widget,
                    COUNT(DISTINCT CASE WHEN event_type IN ('own_item_saved', 'collection_item_saved') THEN NULLIF(session_id, '') END) AS saved,
                    COUNT(DISTINCT CASE WHEN event_type='cart_quantity_changed' OR event_type='product_added_to_cart' THEN NULLIF(session_id, '') END) AS native_cart,
                    COUNT(DISTINCT CASE WHEN event_type='checkout_started' THEN NULLIF(session_id, '') END) AS checkout,
                    COUNT(DISTINCT CASE WHEN event_type='purchase_completed' THEN NULLIF(session_id, '') END) AS purchased
                    FROM events WHERE site_id=? AND received_at>=?""", (site, since)).fetchone()
                return self.respond(200, {"days": days, "events": [dict(row) for row in counts],
                                          "products": [dict(row) for row in products], "offers": [dict(row) for row in offer_counts],
                                          "engagement": dict(engagement), "actions": [dict(row) for row in actions],
                                          "recent": [dict(row) for row in recent], "scenarios": [dict(row) for row in scenarios],
                                          "activity": [dict(row) for row in activity], "stages": dict(stages),
                                          "relationships": [dict(row) for row in product_relationships(db, site, since)]})
        return self.respond(404, {"error": "Unknown admin endpoint"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8870)
    parser.add_argument("--public-url")
    parser.add_argument("--open", action="store_true", help="Open the local merchant console")
    args = parser.parse_args()
    public_url = args.public_url or f"http://127.0.0.1:{args.port}"
    parsed = urlsplit(public_url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    prefix = parsed.path.rstrip("/")
    clean_settings({"origin": base})
    if parsed.query or parsed.fragment or (prefix and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", prefix)):
        parser.error("Invalid public URL path")
    if args.public_url and not ADMIN_TOKEN:
        parser.error("--public-url requires BUYGET_ADMIN_TOKEN")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.base = base
        server.prefix = prefix
        initialize(server.base, demo_affiliates=not args.public_url)
        print(f"BuyGet Intelligence: {server.base}{prefix}", flush=True)
        if args.open:
            browser = threading.Thread(target=webbrowser.open, args=(server.base + prefix + "/admin",), daemon=True)
            browser.start()
        server.serve_forever()


if __name__ == "__main__":
    main()
