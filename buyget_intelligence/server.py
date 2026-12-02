"""Local BuyGet Intelligence API and merchant console."""

import argparse
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("BUYGET_DB", ROOT / "intelligence.sqlite3"))
CATALOG = Path(os.environ.get("BUYGET_CATALOG_DB", ROOT.parent / "rakuten_catalog/data/rakuten_catalog.sqlite3"))
ADMIN_TOKEN = os.environ.get("BUYGET_ADMIN_TOKEN", "")
BROWSER_EVENTS = {
    "page_viewed", "page_engagement", "scroll_depth", "product_action", "search_results_viewed",
    "product_viewed", "widget_impression", "offer_impression", "offer_clicked",
    "bundle_impression", "bundle_opened", "collection_item_saved", "collection_item_removed",
    "product_added_to_cart", "product_removed_from_cart", "checkout_started",
}
SERVER_EVENTS = {"purchase_completed"}
PAGE_EVENTS = {"page_viewed", "page_engagement", "scroll_depth", "search_results_viewed", "checkout_started"}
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
            CREATE TABLE IF NOT EXISTS purchases (
                site_id TEXT NOT NULL, order_id TEXT NOT NULL, PRIMARY KEY(site_id, order_id)
            );
        """)
        demo_settings = {
            "origin": base, "platform": "auto", "mount": "#buyget-offers",
            "enabled": demo_affiliates, "limit": 4, "merchants": ["44432"],
            "rules": {"demo-gift": {"title": "Gift card collection", "keywords": "gift", "bundle": True}},
        }
        db.execute("INSERT OR IGNORE INTO sites(site_id, settings) VALUES ('local-demo', ?)", (json.dumps(demo_settings),))
        db.execute("UPDATE sites SET settings=json_set(settings, '$.origin', ?) WHERE site_id='local-demo'", (base,))


def clean_settings(body):
    origin = body.get("origin", "")
    parsed = urlsplit(origin)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Enter an origin without a trailing slash, path or parameters")
    platform = body.get("platform", "auto")
    if platform not in ("auto", "woocommerce", "custom"):
        raise ValueError("Unknown platform")
    merchants = body.get("merchants", [])
    if not isinstance(merchants, list) or len(merchants) > 100 or any(not isinstance(mid, str) or not re.fullmatch(r"(?:(?:rakuten|cj):)?[0-9]{1,20}", mid) for mid in merchants):
        raise ValueError("Enter valid partner IDs")
    rules = body.get("rules", {})
    if not isinstance(rules, dict) or len(rules) > 500:
        raise ValueError("Rules must be a JSON object keyed by product ID")
    for key, rule in rules.items():
        if not PRODUCT_ID.fullmatch(key) or not isinstance(rule, dict) or any(
            not isinstance(rule.get(field, ""), str) or len(rule.get(field, "")) > 120 for field in ("title", "keywords")
        ) or not isinstance(rule.get("bundle", False), bool):
            raise ValueError("Check the product ID, title, keywords and bundle flag")
    return {
        "origin": origin, "platform": platform, "mount": str(body.get("mount", "#buyget-offers"))[:160],
        "enabled": body.get("enabled") is True, "preview": body.get("preview") is True,
        "limit": min(12, max(1, int(body.get("limit", 4)))),
        "merchants": list(dict.fromkeys(merchants)), "rules": rules,
    }


def offers(settings, product_id):
    rule = settings["rules"].get(product_id)
    merchant_ids = [mid if ":" in mid else "rakuten:" + mid for mid in settings["merchants"]]
    if not settings["enabled"] or not rule or not merchant_ids:
        return {"offers": [], "bundle": None}
    query = """
        SELECT s.network, s.merchant_id, s.source, s.item_id, s.title, s.affiliate_url,
               s.image_url, s.price, s.currency, s.availability
        FROM storefront s
        WHERE s.network=? AND s.merchant_id=? AND s.kind='product' AND instr(lower(s.title), lower(?)) > 0
          AND lower(trim(s.availability)) NOT IN ('out-of-stock', 'out of stock', 'unavailable')
          AND (s.affiliate_url LIKE 'https://%' OR s.affiliate_url LIKE 'http://%')
        ORDER BY s.merchant_id, s.title COLLATE NOCASE, s.source, s.item_id LIMIT ?
    """
    items = []
    with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        for reference in dict.fromkeys(merchant_ids):
            network, merchant_id = reference.split(":", 1)
            partner = db.execute("SELECT name FROM active_partners WHERE network=? AND merchant_id=? AND advertiser_status='active'",
                                 (network, merchant_id)).fetchone()
            if partner:
                rows = db.execute(query, (network, merchant_id, rule.get("keywords", ""), settings["limit"] - len(items)))
                items.extend({**dict(row), "merchant": partner["name"]} for row in rows)
            if len(items) >= settings["limit"]:
                break
    for item in items:
        item["id"] = ":".join(item[key] for key in ("network", "merchant_id", "source", "item_id"))
        if settings.get("preview"):
            item["affiliate_url"] = ""
    bundle = {"id": "bundle:" + product_id, "title": rule.get("title") or "Complete your set"} if len(items) >= 2 and rule.get("bundle") else None
    return {"offers": items, "bundle": bundle, "preview": settings.get("preview", False)}


def validate_event(body, server_side):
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
    numeric_fields = {
        "page_engagement": ("active_seconds", 1, 30), "scroll_depth": ("depth", 25, 100),
        "search_results_viewed": ("result_count", 0, 1000000),
        "product_added_to_cart": ("quantity", 1, 100000), "product_removed_from_cart": ("quantity", 1, 100000),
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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, data=b"", mime="application/json", origin=""):
        if mime == "application/json" and not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(data)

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
            if self.command == "GET" and path.path in ("/", "/admin", "/demo", "/sdk.js", "/console.js", "/demo.js", "/app.css", "/widget.css"):
                filename = {"/": "admin.html", "/admin": "admin.html", "/demo": "demo.html"}.get(path.path, path.path[1:])
                types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
                file = ROOT / "static" / filename
                return self.respond(200, file.read_bytes(), types[file.suffix])
            if path.path.startswith("/admin/"):
                authorized = origin in ("", self.server.base) and self.headers.get("Host") == urlsplit(self.server.base).netloc
                if ADMIN_TOKEN:
                    authorized &= hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {ADMIN_TOKEN}")
                if not authorized:
                    return self.respond(403, {"error": "Admin access denied"})
                return self.admin(path.path, site_id)
            with closing(connect()) as db:
                site = db.execute("SELECT * FROM sites WHERE site_id=?", (site_id,)).fetchone()
            if not site:
                return self.respond(404, {"error": "Unknown site"})
            settings = json.loads(site["settings"])
            if path.path == "/v1/server-events" and self.command == "POST":
                key = site["server_key"]
                if origin or not key or not hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {key}"):
                    return self.respond(403, {"error": "Server credentials required"})
                return self.ingest(site_id, True)
            if origin and origin != settings["origin"]:
                return self.respond(403, {"error": "Origin not allowed"})
            cors = origin if origin == settings["origin"] else ""
            if self.command == "OPTIONS" and path.path in ("/v1/config", "/v1/offers", "/v1/events"):
                return self.respond(204, origin=cors)
            if self.command == "GET" and path.path == "/v1/config":
                return self.respond(200, {key: settings[key] for key in ("platform", "mount", "enabled")}, origin=cors)
            if self.command == "GET" and path.path == "/v1/offers":
                product = query.get("product", [""])[0]
                return self.respond(200, offers(settings, product), origin=cors)
            if self.command == "POST" and path.path == "/v1/events":
                if not cors:
                    return self.respond(403, {"error": "Store origin required"})
                return self.ingest(site_id, False, cors)
            self.respond(404, {"error": "Unknown endpoint"})
        except (ValueError, TypeError) as error:
            self.respond(400, {"error": str(error)}, origin=origin if locals().get("cors") else "")
        except sqlite3.Error:
            self.respond(503, {"error": "Database or partner catalog unavailable"}, origin=origin if locals().get("cors") else "")

    def read_json(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
            raise ValueError("Expected a JSON body up to 64 KB")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value

    def ingest(self, site, server_side, origin=""):
        event = validate_event(self.read_json(), server_side)
        with closing(connect()) as db, db:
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

    def admin(self, path, site):
        with closing(connect()) as db, db:
            if path == "/admin/sites" and self.command == "GET":
                return self.respond(200, [{"site_id": row["site_id"], **json.loads(row["settings"])}
                                          for row in db.execute("SELECT site_id, settings FROM sites ORDER BY site_id")])
            if path == "/admin/partners" and self.command == "GET":
                with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as catalog:
                    rows = catalog.execute("""
                        SELECT p.network, p.merchant_id, p.name, p.advertiser_status,
                            (EXISTS (SELECT 1 FROM storefront_items s WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.kind='product')
                             OR (p.network='rakuten' AND EXISTS (SELECT 1 FROM products r WHERE r.mid=p.merchant_id)))
                        FROM active_partners p ORDER BY p.network, p.name COLLATE NOCASE
                    """).fetchall()
                return self.respond(200, [{"network": network, "id": mid, "name": name, "status": status, "has_products": bool(products)}
                                          for network, mid, name, status, products in rows])
            if path == "/admin/sites" and self.command == "POST":
                body = self.read_json()
                site = body.get("site_id", "")
                if not isinstance(site, str) or not ID.fullmatch(site):
                    raise ValueError("Enter a valid store ID")
                settings = clean_settings(body)
                key = body.get("server_key", "")
                if key and (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{32,256}", key)):
                    raise ValueError("Use 32–256 letters, digits or _, ., ~, -")
                db.execute("""
                    INSERT INTO sites VALUES (?, ?, ?) ON CONFLICT(site_id) DO UPDATE SET
                    settings=excluded.settings, server_key=COALESCE(NULLIF(excluded.server_key, ''), sites.server_key)
                """, (site, json.dumps(settings), key))
                db.commit()
                return self.respond(200, {"site_id": site})
            if path == "/admin/analytics" and self.command == "GET":
                since = int(time.time()) - 30 * 86400
                counts = db.execute("""SELECT event_type, COUNT(*) AS events, COUNT(DISTINCT NULLIF(session_id, '')) AS sessions
                    FROM events WHERE site_id=? AND received_at>=? GROUP BY event_type ORDER BY event_type""", (site, since)).fetchall()
                products = db.execute("""SELECT product_id,
                    SUM(event_type='product_viewed') AS views, SUM(event_type='product_added_to_cart') AS adds,
                    SUM(event_type='offer_clicked') AS clicks, SUM(event_type='collection_item_saved') AS saves
                    FROM events WHERE site_id=? AND received_at>=? AND product_id!=''
                    GROUP BY product_id ORDER BY views DESC, product_id LIMIT 100""", (site, since)).fetchall()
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
                return self.respond(200, {"days": 30, "events": [dict(row) for row in counts],
                                          "products": [dict(row) for row in products], "offers": [dict(row) for row in offer_counts],
                                          "engagement": dict(engagement), "actions": [dict(row) for row in actions],
                                          "recent": [dict(row) for row in recent]})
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
