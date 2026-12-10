"""Resumable, memory-only color scan for unique product image URLs in the lab."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from PIL import Image, ImageOps

from thumbnails import HOSTS


ROOT = Path(__file__).resolve().parent
CATALOG_DB = Path(os.environ.get("BUYGET_PALETTE_CATALOG_DB", ROOT.parent / "rakuten_catalog" / "data" / "rakuten_catalog.sqlite3"))
PALETTE_DB = Path(os.environ.get("BUYGET_PALETTE_DB", ROOT / "labs" / "mosaic-palettes.sqlite3"))
THUMB_CACHE = Path(os.environ.get("BUYGET_PALETTE_THUMB_CACHE", ROOT / "thumbnail_cache"))
BATCH_DEFAULT = 25
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
PALETTE_SIZE = 5
SAMPLE_SIZE = 32


class SafeRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in HOSTS:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def valid_image_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == "https" and (parsed.hostname or "").lower() in HOSTS
                and parsed.port in (None, 443) and parsed.username is None and not parsed.fragment)
    except ValueError:
        return False


def image_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def open_db(path: Path, readonly: bool = False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if readonly:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    return sqlite3.connect(path, timeout=10)


def init_palette_db(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS image_palette (
            image_key TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK(status IN ('ok','failed')),
            palette_json TEXT,
            width INTEGER,
            height INTEGER,
            source_bytes INTEGER,
            scanned_at INTEGER NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1,
            error TEXT NOT NULL DEFAULT ''
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_image_palette_status ON image_palette(status)")
    db.execute("""
        CREATE TABLE IF NOT EXISTS product_image (
            network TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            source TEXT NOT NULL,
            item_id TEXT NOT NULL,
            image_key TEXT NOT NULL,
            PRIMARY KEY (network, merchant_id, source, item_id)
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_product_image_key ON product_image(image_key)")
    db.execute("DROP VIEW IF EXISTS product_palette_status")
    db.execute("""
        CREATE VIEW product_palette_status AS
        SELECT p.network, p.merchant_id, p.source, p.item_id, p.image_key,
               CASE i.status WHEN 'ok' THEN 'ready' WHEN 'failed' THEN 'failed' ELSE 'pending' END AS palette_status
        FROM product_image p LEFT JOIN image_palette i USING (image_key)
    """)
    db.execute("PRAGMA user_version = 1")
    db.commit()


def list_unique_urls() -> list[tuple[str, str]]:
    with open_db(CATALOG_DB, readonly=True) as catalog:
        urls = [row[0] for row in catalog.execute("""
            SELECT DISTINCT image_url FROM storefront_items
            WHERE kind='product' AND image_url LIKE 'https://%'
            ORDER BY image_url
        """)]
    return [(image_hash(url), url) for url in urls if valid_image_url(url)]


def sync_product_map(db: sqlite3.Connection, urls: list[tuple[str, str]]) -> int:
    keys = {url: key for key, url in urls}
    with open_db(CATALOG_DB, readonly=True) as catalog:
        rows = catalog.execute("""
            SELECT network, merchant_id, source, item_id, image_url FROM storefront_items
            WHERE kind='product' AND image_url LIKE 'https://%'
        """).fetchall()
    mapped = []
    for network, merchant_id, source, item_id, image_url in rows:
        key = keys.get(image_url)
        if key:
            mapped.append((network, merchant_id, source, item_id, key))
    db.execute("DELETE FROM product_image")
    db.executemany("""
        INSERT INTO product_image(network, merchant_id, source, item_id, image_key)
        VALUES (?,?,?,?,?)
    """, mapped)
    db.commit()
    return len(mapped)


def cached_image(key: str) -> bytes | None:
    cache_path = THUMB_CACHE / key[:2]
    try:
        data = cache_path.read_bytes()
        return data[64:] if data[:64].decode("ascii", "ignore") == key else None
    except OSError:
        return None


def fetch_image(url: str) -> bytes:
    if not valid_image_url(url):
        raise ValueError("image URL is outside the feed host allowlist")
    request = Request(url, headers={"User-Agent": "BuyGetMosaicPalette/1.0", "Accept": "image/webp,image/png,image/jpeg,image/*"})
    # The desktop runner exports a dead localhost proxy. Feed image hosts are
    # explicitly allowlisted above, so fetch these HTTPS URLs directly.
    with build_opener(ProxyHandler({}), SafeRedirects()).open(request, timeout=12) as response:
        content_type = response.headers.get_content_type()
        if not content_type.startswith("image/"):
            raise ValueError("feed URL did not return an image")
        data = response.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("image exceeded the 4 MB scan limit")
    return data


def extract_palette(data: bytes) -> tuple[str, int, int]:
    with Image.open(io.BytesIO(data)) as opened:
        width, height = opened.size
        if width * height > MAX_IMAGE_PIXELS:
            raise ValueError(f"image exceeded the {MAX_IMAGE_PIXELS // 1_000_000} megapixel scan limit")
        # Shrink before converting to RGBA so large feed images do not create
        # several full-resolution copies in memory. Rotation does not affect
        # the overall color distribution used by the mosaic.
        opened.thumbnail((SAMPLE_SIZE, SAMPLE_SIZE), Image.Resampling.LANCZOS)
        image = opened.convert("RGBA")
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        background.alpha_composite(image)
        rgb = background.convert("RGB")
        quantized = rgb.quantize(colors=PALETTE_SIZE, method=Image.Quantize.MEDIANCUT)
        palette = quantized.getpalette()
        colors = quantized.getcolors(maxcolors=SAMPLE_SIZE * SAMPLE_SIZE) or []
        total = max(1, sum(count for count, _ in colors))
        result = []
        for count, index in sorted(colors, reverse=True):
            start = index * 3
            result.append([palette[start], palette[start + 1], palette[start + 2], round(count * 255 / total)])
        result = result[:PALETTE_SIZE]
        if not result:
            raise ValueError("no visible color samples")
        return json.dumps(result, separators=(",", ":")), width, height


def candidates(db: sqlite3.Connection, urls: list[tuple[str, str]], batch: int,
               cached_only: bool, retry_failed: bool) -> list[tuple[str, str]]:
    statuses = {row[0]: row[1] for row in db.execute("SELECT image_key,status FROM image_palette")}
    picked = []
    for key, url in urls:
        status = statuses.get(key)
        if status == "ok" or (status == "failed" and not retry_failed):
            continue
        if cached_only and cached_image(key) is None:
            continue
        picked.append((key, url))
        if len(picked) >= batch:
            break
    return picked


def write_result(db: sqlite3.Connection, key: str, status: str, palette: str | None,
                 width: int | None, height: int | None, source_bytes: int | None, error: str = "") -> None:
    db.execute("""
        INSERT INTO image_palette(image_key,status,palette_json,width,height,source_bytes,scanned_at,attempts,error)
        VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(image_key) DO UPDATE SET
          status=excluded.status, palette_json=excluded.palette_json,
          width=excluded.width, height=excluded.height, source_bytes=excluded.source_bytes,
          scanned_at=excluded.scanned_at, attempts=image_palette.attempts+1, error=excluded.error
    """, (key, status, palette, width, height, source_bytes, int(time.time()), 1, error[:180]))


def analyze_candidate(key: str, url: str, cached_only: bool) -> tuple[str, str, str | None, int | None, int | None, int | None, str]:
    try:
        data = cached_image(key)
        if data is None and not cached_only:
            data = fetch_image(url)
        if data is None:
            raise ValueError("image is not present in the existing cache")
        palette, width, height = extract_palette(data)
        return key, "ok", palette, width, height, len(data), ""
    except (OSError, ValueError, HTTPError, URLError, TimeoutError) as error:
        return key, "failed", None, None, None, None, type(error).__name__ + ": " + str(error)


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan product image colors in resumable batches; image bytes are never written to disk.")
    parser.add_argument("--batch-size", type=int, default=BATCH_DEFAULT, help="maximum images for this run (default: 25)")
    parser.add_argument("--cached-only", action="store_true", help="analyze only images already in the application's thumbnail cache")
    parser.add_argument("--retry-failed", action="store_true", help="retry URLs marked failed in earlier batches")
    parser.add_argument("--network", action="store_true", help="fetch missing images into RAM for this scan; never saves the image bytes")
    parser.add_argument("--workers", type=int, default=4, help="concurrent image fetches (1-6, default: 4)")
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 200:
        parser.error("--batch-size must be between 1 and 200")
    if not 1 <= args.workers <= 6:
        parser.error("--workers must be between 1 and 6")
    if not args.cached_only and not args.network:
        parser.error("choose --cached-only or explicitly enable fetches with --network")

    urls = list_unique_urls()
    with open_db(PALETTE_DB) as db:
        init_palette_db(db)
        mapped_products = sync_product_map(db, urls)
        todo = candidates(db, urls, args.batch_size, args.cached_only, args.retry_failed)
        if not todo:
            success, failed = db.execute("""
                SELECT SUM(status='ok'), SUM(status='failed') FROM image_palette
            """).fetchone()
            success, failed = success or 0, failed or 0
            print(f"No eligible images in this batch. Products mapped: {mapped_products}; unique URLs: {len(urls)}; palettes ready: {success}; retryable failures: {failed}; pending: {max(0, len(urls)-success-failed)}")
            return 0

        ok = failed = 0
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = [pool.submit(analyze_candidate, key, url, args.cached_only) for key, url in todo]
            for number, job in enumerate(as_completed(jobs), 1):
                key, status, palette, width, height, source_bytes, error = job.result()
                write_result(db, key, status, palette, width, height, source_bytes, error)
                db.commit()
                if status == "ok":
                    ok += 1
                else:
                    failed += 1
                print(f"batch {number}/{len(todo)} - {'palette saved' if status == 'ok' else 'fetch/parse failed'}")

        done, failed_total = db.execute("""
            SELECT SUM(status='ok'), SUM(status='failed') FROM image_palette
        """).fetchone()
        done, failed_total = done or 0, failed_total or 0
        ready_products = db.execute("SELECT COUNT(*) FROM product_palette_status WHERE palette_status='ready'").fetchone()[0]
        print(f"Batch complete: +{ok} palettes, {failed} failures. Products mapped: {mapped_products}; unique URLs: {len(urls)}; ready images: {done}; products marked ready: {ready_products}; failed: {failed_total}; pending images: {max(0, len(urls)-done-failed_total)}")
        print(f"Palette DB: {PALETTE_DB} ({PALETTE_DB.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
