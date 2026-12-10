"""Local-only photomosaic test page backed by the imported Rakuten catalog."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT.parent / "rakuten_catalog" / "data" / "rakuten_catalog.sqlite3"
PALETTE_DB_PATH = ROOT / "labs" / "mosaic-palettes.sqlite3"
PAGE_PATH = ROOT / "labs" / "mosaic-lab.html"
HOST = "127.0.0.1"
PORT = int(os.environ.get("BUYGET_MOSAIC_PORT", "8795"))
IMAGE_ROWS: dict[str, tuple[str, str]] = {}
LOCAL_IMAGES: dict[str, tuple[bytes, str]] = {}
ALLOWED_HOSTS: set[str] = set()
LOCK = threading.Lock()


def load_products(limit: int, cached_only: bool = False) -> list[dict[str, str]]:
    """Select distinct catalog art, sampled evenly across available advertisers."""
    if not DB_PATH.is_file():
        return []
    uri = DB_PATH.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5) as db:
        rows = db.execute("""
            SELECT i.network, i.merchant_id, i.source, i.item_id, i.title, i.image_url,
                   i.price, i.currency, i.affiliate_url, COALESCE(NULLIF(p.name, ''), i.merchant_id)
            FROM storefront_items AS i
            LEFT JOIN active_partners AS p ON p.network=i.network AND p.merchant_id=i.merchant_id
            WHERE i.kind='product' AND i.image_url LIKE 'https://%'
              AND lower(i.title) NOT LIKE '%do not place%' AND lower(i.title) NOT LIKE '%test%'
            ORDER BY i.merchant_id, i.item_id
        """).fetchall()

    by_merchant: dict[str, list[tuple[str, str, str, str, str, str, bool]]] = {}
    seen: set[str] = set()
    for network, merchant, source, item, title, image_url, price, currency, visit_url, merchant_name in rows:
        if image_url in seen:
            continue
        seen.add(image_url)
        host = (urlsplit(image_url).hostname or "").lower()
        if not host:
            continue
        ALLOWED_HOSTS.add(host)
        digest = hashlib.sha256(image_url.encode("utf-8")).hexdigest()
        cache_file = ROOT / "thumbnail_cache" / digest[:2]
        cached = False
        try:
            raw = cache_file.read_bytes()
            if raw[:64].decode("ascii", "ignore") == digest:
                image_data = raw[64:]
                mime = ("image/png" if image_data.startswith(b"\x89PNG\r\n\x1a\n") else
                        "image/jpeg" if image_data.startswith(b"\xff\xd8\xff") else
                        "image/webp" if image_data.startswith(b"RIFF") and image_data[8:12] == b"WEBP" else "")
                if mime:
                    cached = True
                    local_id = hashlib.sha256("\x1f".join((network, merchant, source, item, image_url)).encode("utf-8")).hexdigest()[:24]
                    LOCAL_IMAGES[local_id] = (image_data, mime)
        except OSError:
            pass
        by_merchant.setdefault(merchant, []).append(
            (network, merchant, source, item, title or "Catalog item", image_url, cached,
             str(price or ""), str(currency or ""), str(visit_url or ""), str(merchant_name or merchant))
        )

    for products in by_merchant.values():
        products.sort(key=lambda row: not row[6])
        if cached_only:
            products[:] = [row for row in products if row[6]]

    selected = []
    palette_lookup: dict[str, tuple[str, list]] = {}
    palette_db = None
    if PALETTE_DB_PATH.is_file():
        try:
            palette_db = sqlite3.connect(PALETTE_DB_PATH.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
        except sqlite3.Error:
            palette_db = None
    merchant_lists = list(by_merchant.values())
    cursor = 0
    while merchant_lists and len(selected) < limit:
        merchant_lists = [products for products in merchant_lists if products]
        if not merchant_lists:
            break
        index = cursor % len(merchant_lists)
        network, merchant, source, item, title, image_url, _cached, price, currency, visit_url, merchant_name = merchant_lists[index].pop(0)
        identity = "\x1f".join((network, merchant, source, item, image_url))
        image_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        try:
            parsed_visit = urlsplit(visit_url)
            safe_visit_url = (visit_url if parsed_visit.scheme == "https" and parsed_visit.hostname
                              and parsed_visit.username is None and parsed_visit.port in (None, 443) else "")
        except ValueError:
            safe_visit_url = ""
        palette_status = "pending"
        palette_rgb = []
        if palette_db:
            palette_key = hashlib.sha256(image_url.encode("utf-8")).hexdigest()
            if palette_key not in palette_lookup:
                result = palette_db.execute(
                    "SELECT status, palette_json FROM image_palette WHERE image_key=?", (palette_key,)
                ).fetchone()
                palette_lookup[palette_key] = ((result[0], json.loads(result[1]) if result and result[1] else [])
                                               if result else ("pending", []))
                palette_status, palette_rgb = palette_lookup[palette_key]
                if palette_status == "ok":
                    palette_status = "ready"
        record = {"id": image_id, "title": title[:160], "merchant": merchant,
                  "merchant_name": merchant_name[:120], "price": price[:40], "currency": currency[:12],
                  "visit_url": safe_visit_url[:2048], "palette_status": palette_status,
                  "palette_rgb": palette_rgb}
        selected.append(record)
        with LOCK:
            IMAGE_ROWS[image_id] = (image_url, title[:160])
        cursor += 1
    if palette_db:
        palette_db.close()
    return selected


def load_palette_summary() -> dict[str, int]:
    if not PALETTE_DB_PATH.is_file():
        return {"images_total": 0, "images_ready": 0, "images_failed": 0,
                "products_ready": 0, "products_pending": 0, "products_failed": 0}
    try:
        uri = PALETTE_DB_PATH.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=3) as db:
            total, ready, failed = db.execute("""
                SELECT COUNT(*), COALESCE(SUM(status='ok'), 0), COALESCE(SUM(status='failed'), 0)
                FROM image_palette
            """).fetchone()
            products = dict(db.execute("""
                SELECT palette_status, COUNT(*) FROM product_palette_status GROUP BY palette_status
            """))
        return {"images_total": total, "images_ready": ready, "images_failed": failed,
                "products_ready": products.get("ready", 0),
                "products_pending": products.get("pending", 0),
                "products_failed": products.get("failed", 0)}
    except sqlite3.Error:
        return {"images_total": 0, "images_ready": 0, "images_failed": 0,
                "products_ready": 0, "products_pending": 0, "products_failed": 0}


class SafeRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Handler(BaseHTTPRequestHandler):
    server_version = "BuyGetMosaicLab/1.0"

    def send_bytes(self, code: int, body: bytes, content_type: str, cache: str = "no-store"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" or self.path == "/mosaic-lab.html":
            try:
                body = PAGE_PATH.read_bytes()
            except OSError:
                return self.send_bytes(404, b"Mosaic lab page not found", "text/plain; charset=utf-8")
            return self.send_bytes(200, body, "text/html; charset=utf-8")

        if self.path.startswith("/api/products"):
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query)
                limit = min(500, max(50, int(query.get("limit", ["300"])[0])))
                cached_only = query.get("cached", ["0"])[0] == "1"
                records = load_products(limit, cached_only)
            except (OSError, sqlite3.Error, ValueError):
                records = []
            body = json.dumps({"products": records, "palette_summary": load_palette_summary()},
                              ensure_ascii=False).encode("utf-8")
            return self.send_bytes(200, body, "application/json; charset=utf-8")

        if self.path.startswith("/image/"):
            image_id = self.path.removeprefix("/image/").split("?", 1)[0]
            with LOCK:
                record = IMAGE_ROWS.get(image_id)
            if not record:
                return self.send_bytes(404, b"Unknown catalog image", "text/plain; charset=utf-8")
            image_url, _ = record
            cached = LOCAL_IMAGES.get(image_id)
            if cached:
                data, mime = cached
                return self.send_bytes(200, data, mime, "public, max-age=86400")
            parsed = urlsplit(image_url)
            if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
                return self.send_bytes(403, b"Image host is not in the feed", "text/plain; charset=utf-8")
            try:
                request = Request(image_url, headers={"User-Agent": "BuyGetMosaicLab/1.0", "Accept": "image/avif,image/webp,image/*"})
                with build_opener(ProxyHandler({}), SafeRedirects()).open(request, timeout=15) as response:
                    mime = response.headers.get_content_type()
                    if not mime.startswith("image/"):
                        raise ValueError("The feed URL did not return an image")
                    data = response.read(5 * 1024 * 1024 + 1)
                    if len(data) > 5 * 1024 * 1024:
                        raise ValueError("Image is larger than 5 MB")
                    mime = response.headers.get_content_type()
                return self.send_bytes(200, data, mime, "no-store")
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                return self.send_bytes(502, b"Could not load this product image", "text/plain; charset=utf-8")

        return self.send_bytes(404, b"Not found", "text/plain; charset=utf-8")

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"BuyGet Mosaic Lab: http://{HOST}:{PORT}")
    print("Newly fetched image bytes are streamed from memory only; Ctrl+C stops the lab.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMosaic lab stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
