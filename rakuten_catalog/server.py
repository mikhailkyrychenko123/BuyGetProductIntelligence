#!/usr/bin/env python3
"""Local Rakuten advertiser and product catalog viewer."""

from __future__ import annotations

import csv
import io
import json
import re
import os
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from catalog import backfill_partner_profiles, catalog_price, init_catalog, import_text_feed, original_url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


ROOT = Path(__file__).resolve().parent
CSV_PATH = ROOT / "data" / "advertisers.csv"
DB_PATH = Path(os.environ.get("RAKUTEN_CATALOG_DB", ROOT / "data" / "rakuten_catalog.sqlite3"))
HOST, PORT = "127.0.0.1", 8765
PRODUCTS_URL = "https://api.linksynergy.com/productsearch/1.0"
PARTNERSHIPS_URL = "https://api.linksynergy.com/v1/partnerships"
PAGE_SIZE = 100
MIN_REQUEST_INTERVAL = 0.62  # Product Search limit: 100 requests per minute.
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)

NETWORK_NAMES = {
    "1": "US", "3": "UK", "5": "Canada", "7": "France",
    "8": "Brazil", "9": "Germany", "11": "Japan", "41": "Australia",
}

progress_lock = threading.Lock()
progress = {
    "running": False, "cancel_requested": False, "phase": "idle",
    "current_mid": None, "current_store": "", "done": 0, "total": 0,
    "products_saved": 0, "empty": 0, "unmatched_mid": 0, "errors": [], "message": "",
    "started_at": None,
}
request_lock = threading.Lock()
last_api_request = 0.0
admin_sessions: dict[str, float] = {}
admin_sessions_lock = threading.Lock()
ADMIN_SESSION_TTL = 60 * 60


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def advertisers() -> list[dict]:
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    try:
        with db_connect() as db:
            profiles = {(row["network_id"], row["merchant_id"]): dict(row) for row in db.execute("""
                SELECT advertiser_profiles.merchant_id, advertiser_profiles.network_id,
                       advertiser_profiles.url, advertiser_profiles.logo_url, advertiser_profiles.description,
                       advertiser_profiles.ships_to, advertiser_profiles.product_feed, advertiser_profiles.premium_advertiser,
                       active_partners.category,
                       advertiser_profiles.dsa, advertiser_profiles.dsa_specs, advertiser_profiles.media_opt_report,
                       advertiser_profiles.cross_device_tracking, advertiser_profiles.deep_links, advertiser_profiles.itp_compliant
                FROM advertiser_profiles LEFT JOIN active_partners
                    ON active_partners.network=advertiser_profiles.network
                    AND active_partners.merchant_id=advertiser_profiles.merchant_id
                    AND active_partners.network_id=advertiser_profiles.network_id
                WHERE advertiser_profiles.network='rakuten'
            """)}
    except sqlite3.Error:
        profiles = {}
    for row in rows:
        row.pop("contact_name", None)
        row.pop("contact_job_title", None)
        row.pop("contact_email", None)
        row.pop("contact_phone", None)
        row.pop("contact_country", None)
        profile = profiles.get((row.get("network", ""), row.get("advertiser_id", "")), {})
        for key, value in profile.items():
            if value:
                row[key] = value
        row["network_name"] = NETWORK_NAMES.get(row.get("network", ""), f"Network {row.get('network', '?')}")
    return rows


@contextmanager
def db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db_connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                mid TEXT NOT NULL,
                network TEXT NOT NULL DEFAULT '',
                merchantname TEXT NOT NULL DEFAULT '',
                linkid TEXT NOT NULL DEFAULT '',
                createdon TEXT NOT NULL DEFAULT '',
                sku TEXT NOT NULL DEFAULT '',
                productname TEXT NOT NULL DEFAULT '',
                category_primary TEXT NOT NULL DEFAULT '',
                category_secondary TEXT NOT NULL DEFAULT '',
                price_value TEXT NOT NULL DEFAULT '',
                price_currency TEXT NOT NULL DEFAULT '',
                saleprice_value TEXT NOT NULL DEFAULT '',
                saleprice_currency TEXT NOT NULL DEFAULT '',
                upccode TEXT NOT NULL DEFAULT '',
                description_short TEXT NOT NULL DEFAULT '',
                description_long TEXT NOT NULL DEFAULT '',
                keywords TEXT NOT NULL DEFAULT '',
                linkurl TEXT NOT NULL DEFAULT '',
                imageurl TEXT NOT NULL DEFAULT '',
                raw_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mid, linkid, sku)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_products_mid_name ON products(mid, productname)")
        init_catalog(db)
        db.execute("""
            CREATE TABLE IF NOT EXISTS sync_state (
                mid TEXT PRIMARY KEY,
                match_total INTEGER NOT NULL DEFAULT 0,
                total_pages INTEGER NOT NULL DEFAULT 0,
                fetched_pages INTEGER NOT NULL DEFAULT 0,
                product_count INTEGER NOT NULL DEFAULT 0,
                complete INTEGER NOT NULL DEFAULT 0,
                last_synced_at TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS global_sync_checkpoint (
                id INTEGER PRIMARY KEY CHECK(id=1),
                last_page INTEGER NOT NULL DEFAULT 0,
                total_pages INTEGER NOT NULL DEFAULT 0,
                total_matches INTEGER NOT NULL DEFAULT 0,
                complete INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            )
        """)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def child(parent: ET.Element, name: str) -> ET.Element | None:
    return next((e for e in list(parent) if local_name(e.tag) == name.lower()), None)


def text_of(parent: ET.Element | None, name: str) -> str:
    if parent is None:
        return ""
    node = child(parent, name)
    return (node.text or "").strip() if node is not None else ""


def nested_text(parent: ET.Element | None, group: str, name: str) -> str:
    return text_of(child(parent, group) if parent is not None else None, name)


def parse_product_item(item: ET.Element, mid: str, network: str, merchantname: str, advertiser_lookup: dict | None = None) -> dict:
    category = child(item, "category")
    description = child(item, "description")
    price, saleprice = child(item, "price"), child(item, "saleprice")
    item_mid = text_of(item, "mid") or mid
    matched_advertiser = (advertiser_lookup or {}).get(item_mid, {})
    result = {
        "mid": item_mid,
        "network": str(matched_advertiser.get("network", network)),
        "merchantname": text_of(item, "merchantname") or matched_advertiser.get("name") or merchantname,
        "linkid": text_of(item, "linkid"),
        "createdon": text_of(item, "createdon"),
        "sku": text_of(item, "sku"),
        "productname": text_of(item, "productname"),
        "category_primary": text_of(category, "primary"),
        "category_secondary": text_of(category, "secondary"),
        "price_value": catalog_price(price.text or "") if price is not None else "",
        "price_currency": price.attrib.get("currency", "").strip().upper() if price is not None else "",
        "saleprice_value": catalog_price(saleprice.text or "") if saleprice is not None else "",
        "saleprice_currency": saleprice.attrib.get("currency", "").strip().upper() if saleprice is not None else "",
        "upccode": text_of(item, "upccode"),
        "description_short": text_of(description, "short"),
        "description_long": text_of(description, "long"),
        "keywords": text_of(item, "keywords"),
        "linkurl": original_url(text_of(item, "linkurl")),
        "imageurl": original_url(text_of(item, "imageurl")),
        "availability": text_of(item, "availability"),
    }
    return result


def parse_product_response(xml_bytes: bytes, mid: str, advertiser: dict, advertiser_lookup: dict | None = None) -> tuple[int, int, int, list[dict], str]:
    root = ET.fromstring(xml_bytes)
    total_matches = int(text_of(root, "TotalMatches") or 0)
    total_pages = int(text_of(root, "TotalPages") or 0)
    page_number = int(text_of(root, "PageNumber") or 0)
    errors = [e for e in root.iter() if local_name(e.tag) in ("error", "errortext")]
    error_text = "; ".join((e.text or "").strip() for e in errors if e.text and e.text.strip())
    items = [e for e in root.iter() if local_name(e.tag) == "item"]
    products = [parse_product_item(e, mid, str(advertiser.get("network", "")), advertiser.get("name", ""), advertiser_lookup) for e in items]
    if mid and any(product["mid"] != mid for product in products):
        raise ValueError("Product Search returned a different advertiser")
    return total_matches, total_pages, page_number, products, error_text


def api_get(mid: str | None, page: int, token: str) -> bytes:
    global last_api_request
    with request_lock:
        wait = MIN_REQUEST_INTERVAL - (time.monotonic() - last_api_request)
        if wait > 0:
            time.sleep(wait)
        query = {"max": PAGE_SIZE, "pagenumber": page}
        if mid:
            query["mid"] = mid
        params = urllib.parse.urlencode(query)
        req = urllib.request.Request(
            f"{PRODUCTS_URL}?{params}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/xml"},
            method="GET",
        )
        try:
            with DIRECT_OPENER.open(req, timeout=45) as response:
                data = response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read(800).decode("utf-8", "replace").replace(token, "[redacted]")
            if exc.code == 429:
                time.sleep(2)
                with DIRECT_OPENER.open(req, timeout=45) as response:
                    data = response.read()
            else:
                raise RuntimeError(f"Rakuten API HTTP {exc.code}: {body}") from exc
        last_api_request = time.monotonic()
        return data


def api_json_get(url: str, token: str) -> dict:
    """Call a Rakuten JSON API endpoint with the same throttling and proxy bypass."""
    global last_api_request
    with request_lock:
        wait = MIN_REQUEST_INTERVAL - (time.monotonic() - last_api_request)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json",
        }, method="GET")
        try:
            with DIRECT_OPENER.open(req, timeout=45) as response:
                data = response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read(800).decode("utf-8", "replace").replace(token, "[redacted]")
            raise RuntimeError(f"Rakuten Partnerships API HTTP {exc.code}: {body}") from exc
        last_api_request = time.monotonic()
    try:
        return json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise RuntimeError("Rakuten Partnerships API вернул некорректный JSON") from exc


def sync_creatives(token: str, mid: str) -> int:
    global last_api_request
    records = []
    for kind, method, size in (("text", "getTextLinks", ""), ("banner", "getBannerLinks", "/-1")):
        seen = {}
        for page in range(1, 201):
            url = f"https://api.linksynergy.com/linklocator/1.0?{method}/{mid}/-1//{size}/-1/{page}"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/xml"})
            with request_lock:
                time.sleep(max(0, MIN_REQUEST_INTERVAL - (time.monotonic() - last_api_request)))
                try:
                    with DIRECT_OPENER.open(req, timeout=30) as response:
                        root = ET.fromstring(response.read())
                finally:
                    last_api_request = time.monotonic()
            expected = f"{method}Response".lower()
            payload = next((node for node in root.iter() if local_name(node.tag) == expected), None)
            if payload is None:
                raise ValueError("Unexpected Link Locator response")
            entries = [node for node in payload if local_name(node.tag) == "return"]
            if not entries:
                break
            first_count = len(seen)
            for entry in entries:
                item_id = text_of(entry, "linkID")
                href = original_url(text_of(entry, "clickURL"))
                if not item_id or not href or text_of(entry, "mid") != mid:
                    raise ValueError("Invalid Link Locator creative")
                image = original_url(text_of(entry, "imgURL") or text_of(entry, "iconURL"))
                pixel = original_url(text_of(entry, "showURL"))
                title = text_of(entry, "textDisplay") or text_of(entry, "linkName") or item_id
                seen[item_id] = (mid, kind, item_id, title, text_of(entry, "categoryName"), href, image, pixel)
            if len(seen) == first_count:
                raise ValueError("Link Locator repeated a page")
        else:
            raise ValueError("Link Locator pagination did not finish")
        records.extend(seen.values())
    with db_connect() as db:
        db.execute("DELETE FROM storefront_items WHERE network='rakuten' AND merchant_id=? AND source='link-locator'", (mid,))
        db.executemany("""
            INSERT INTO storefront_items
                (network, merchant_id, source, kind, item_id, title, category, affiliate_url, image_url, impression_url)
            VALUES ('rakuten', ?, 'link-locator', ?, ?, ?, ?, ?, ?, ?)
        """, records)
    return len(records)


def fetch_active_partnerships(token: str) -> tuple[int, int, int, list[dict[str, str]], list[dict[str, str]]]:
    """Return active partnership count, API-reported total, and count whose MIDs are in the CSV."""
    query = urllib.parse.urlencode({
        "partner_status": "active", "advertiser_status": "active", "limit": 200, "page": 1,
    })
    url = f"{PARTNERSHIPS_URL}?{query}"
    ads = {str(a["advertiser_id"]): a for a in advertisers()} if CSV_PATH.is_file() else {}
    with db_connect() as db:
        previous = {row["merchant_id"]: row["name"] for row in db.execute(
            "SELECT merchant_id,name FROM active_partners WHERE network='rakuten'")}
    seen: set[str] = set()
    partners = {}
    active_count = api_total = 0
    page_number = 1
    for _ in range(100):
        payload = api_json_get(url, token)
        rows = payload.get("partnerships")
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            raise RuntimeError("Неожиданный формат списка партнёрств Rakuten")
        for row in rows:
            advertiser = row.get("advertiser") or {}
            mid = str(advertiser.get("id", ""))
            if mid.isascii() and mid.isdecimal():
                categories = advertiser.get("categories") or []
                category = json.dumps([value for value in categories if isinstance(value, str)], ensure_ascii=False) if isinstance(categories, list) and categories else ""
                name = advertiser.get("name") or ads.get(mid, {}).get("name") or f"MID {mid}"
                network_id = str(advertiser.get("network", "")).strip()
                partners[mid] = (mid, network_id, name, category if isinstance(category, str) else "")
            key = mid or json.dumps(row, sort_keys=True)
            if key not in seen:
                seen.add(key)
                active_count += 1
        meta = payload.get("metadata") or payload.get("_metadata") or {}
        if not rows and not seen and str(meta.get("total", "")) != "0":
            raise RuntimeError("Rakuten did not confirm an empty partner list")
        api_total = int(meta.get("total") or api_total or active_count)
        links = meta.get("links") or meta.get("_links") or {}
        next_ref = links.get("next")
        if next_ref:
            next_url = urllib.parse.urljoin(PARTNERSHIPS_URL, next_ref)
            parsed = urllib.parse.urlparse(next_url)
            if parsed.scheme != "https" or parsed.netloc != "api.linksynergy.com" or parsed.path != "/v1/partnerships":
                raise RuntimeError("Rakuten API вернул неожиданный URL следующей страницы")
            params = dict(urllib.parse.parse_qsl(parsed.query))
            params.update(partner_status="active", advertiser_status="active")
            url = parsed._replace(query=urllib.parse.urlencode(params)).geturl()
        elif len(rows) >= 200 and active_count < api_total:
            page_number += 1
            url = f"{PARTNERSHIPS_URL}?{urllib.parse.urlencode({'partner_status':'active','advertiser_status':'active','limit':200,'page':page_number})}"
        else:
            break
    if len(partners) < api_total or len(partners) != active_count:
        raise RuntimeError("Список активных партнёров получен не полностью")
    current = {mid: value[2] for mid, value in partners.items()}
    added = [{"mid": mid, "name": current[mid]} for mid in sorted(current.keys() - previous.keys())]
    removed = [{"mid": mid, "name": previous[mid]} for mid in sorted(previous.keys() - current.keys())]
    with db_connect() as db:
        db.execute("DELETE FROM active_partners WHERE network='rakuten'")
        db.executemany("INSERT INTO active_partners (network, merchant_id, network_id, name, category) VALUES ('rakuten', ?, ?, ?, ?)", partners.values())
        backfill_partner_profiles(db)
    feed_count = sum(1 for mid in seen if mid in ads and ads[mid].get("product_feed", "").lower() == "true")
    return active_count, api_total, feed_count, added, removed


def save_page(mid: str, products: list[dict]) -> None:
    now = utc_now()
    fields = [
        "mid", "network", "merchantname", "linkid", "createdon", "sku", "productname",
        "category_primary", "category_secondary", "price_value", "price_currency",
        "saleprice_value", "saleprice_currency", "upccode", "description_short",
        "description_long", "keywords", "linkurl", "imageurl",
    ]
    sql = f"INSERT OR REPLACE INTO products ({','.join(fields)},raw_json,updated_at) VALUES ({','.join('?' for _ in range(len(fields)+2))})"
    values = []
    for product in products:
        values.append([product.get(k, "") for k in fields] + [json.dumps(product, ensure_ascii=False), now])
    if values:
        with db_connect() as db:
            db.executemany(sql, values)


def set_sync_state(mid: str, *, total: int, pages: int, fetched: int, complete: bool, error: str = "") -> None:
    with db_connect() as db:
        db.execute("""
            INSERT INTO sync_state(mid,match_total,total_pages,fetched_pages,product_count,complete,last_synced_at,error)
            VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(mid) DO UPDATE SET match_total=excluded.match_total,
              total_pages=excluded.total_pages,fetched_pages=excluded.fetched_pages,
              product_count=(SELECT COUNT(*) FROM products WHERE products.mid=excluded.mid),
              complete=excluded.complete,last_synced_at=excluded.last_synced_at,error=excluded.error
        """, (mid, total, pages, fetched, 0, int(complete), utc_now(), error))


def set_progress(**updates) -> None:
    with progress_lock:
        progress.update(updates)


def sync_one(advertiser: dict, token: str, force: bool) -> tuple[int, int, str]:
    mid = str(advertiser["advertiser_id"])
    with db_connect() as db:
        previous = db.execute("SELECT complete, product_count, match_total, total_pages FROM sync_state WHERE mid=?", (mid,)).fetchone()
    if previous and previous["complete"] and not force:
        return int(previous["product_count"]), int(previous["match_total"]), "cached"

    total_matches = total_pages = fetched_pages = 0
    try:
        first_data = api_get(mid, 1, token)
        total_matches, total_pages, returned_page, products, api_error = parse_product_response(first_data, mid, advertiser)
        if returned_page not in (0, 1):
            raise ValueError("Unexpected Product Search page")
        if api_error and not products:
            set_sync_state(mid, total=0, pages=0, fetched=0, complete=True, error=api_error.replace(token, "[redacted]"))
            return 0, 0, "empty"
        save_page(mid, products)
        fetched_pages = 1
        set_progress(products_saved=progress["products_saved"] + len(products))
        requested_pages = max(1, total_pages) if total_matches else 1
        for page in range(2, requested_pages + 1):
            with progress_lock:
                if progress["cancel_requested"]:
                    break
            data = api_get(mid, page, token)
            _, _, returned_page, page_products, page_error = parse_product_response(data, mid, advertiser)
            if returned_page not in (0, page):
                raise ValueError("Unexpected Product Search page")
            if page_error and not page_products:
                raise RuntimeError(page_error)
            save_page(mid, page_products)
            fetched_pages = page
            set_progress(products_saved=progress["products_saved"] + len(page_products))
        complete = fetched_pages >= max(1, total_pages) if total_matches else True
        set_sync_state(mid, total=total_matches, pages=total_pages, fetched=fetched_pages, complete=complete)
        return total_matches, total_matches, "ok" if total_matches else "empty"
    except Exception as exc:
        error = str(exc).replace(token, "[redacted]")
        set_sync_state(mid, total=total_matches, pages=total_pages, fetched=fetched_pages, complete=False, error=error)
        return 0, 0, error


def run_global_sync(token: str, force: bool = False) -> None:
    """Walk the Product Search feed without a MID filter and attach each result by its own MID."""
    lookup = {str(a["advertiser_id"]): a for a in advertisers()}
    done = saved = unmatched = 0
    total_pages = 1
    total_matches = 0
    with db_connect() as db:
        checkpoint = db.execute("SELECT * FROM global_sync_checkpoint WHERE id=1").fetchone()
    resume = bool(checkpoint and not checkpoint["complete"] and checkpoint["last_page"] > 0 and not force)
    if resume:
        page = int(checkpoint["last_page"]) + 1
        total_pages = max(1, int(checkpoint["total_pages"]))
        total_matches = int(checkpoint["total_matches"])
    else:
        page = 1
        with db_connect() as db:
            db.execute("""INSERT INTO global_sync_checkpoint(id,last_page,total_pages,total_matches,complete,updated_at,error)
                          VALUES(1,0,0,0,0,?, '') ON CONFLICT(id) DO UPDATE SET last_page=0,total_pages=0,
                          total_matches=0,complete=0,updated_at=excluded.updated_at,error=''""", (utc_now(),))
    set_progress(running=True, phase="global", current_mid=None, current_store="Общий Product Search feed",
                 done=page - 1, total=total_pages if resume else 0, products_saved=0, empty=0, unmatched_mid=0, errors=[],
                 message=f"Продолжаю с страницы {page}" if resume else "Запрашиваю общий каталог Rakuten",
                 started_at=utc_now(), cancel_requested=False)
    try:
        set_progress(message="Проверяю активные партнёрства Rakuten…")
        partnership_count, partnership_total, partnership_feed_count, _, _ = fetch_active_partnerships(token)
        set_progress(message=(f"Активных партнёрств: {partnership_count} из {partnership_total}; "
                              f"из них MID с product_feed в локальном CSV: {partnership_feed_count}. Загружаю каталог…"))
        while page <= total_pages:
            with progress_lock:
                if progress["cancel_requested"]:
                    break
            set_progress(current_store=f"Общий каталог · страница {page}", current_mid=None)
            data = api_get(None, page, token)
            matches, pages, _, products, api_error = parse_product_response(data, "", {}, lookup)
            if api_error and not products:
                raise RuntimeError(api_error)
            if page == 1:
                total_pages = max(1, pages)
                total_matches = matches
                set_progress(total=total_pages, message=f"Общий каталог: найдено {matches:,} записей по данным API")
            # Each product carries its source MID. Missing MIDs are retained in a reserved bucket.
            for product in products:
                if not product["mid"]:
                    product["mid"] = "__UNKNOWN_MID__"
                    product["network"] = ""
                    product["merchantname"] = product.get("merchantname") or "Неизвестный магазин"
                if product["mid"] not in lookup:
                    unmatched += 1
            save_page("", products)
            count = len(products)
            saved += count
            done = page
            with db_connect() as db:
                db.execute("""INSERT INTO global_sync_checkpoint(id,last_page,total_pages,total_matches,complete,updated_at,error)
                              VALUES(1,?,?,?,?,?, '') ON CONFLICT(id) DO UPDATE SET last_page=excluded.last_page,
                              total_pages=excluded.total_pages,total_matches=excluded.total_matches,complete=0,
                              updated_at=excluded.updated_at,error=''""",
                           (page, total_pages, total_matches, 0, utc_now()))
            set_progress(done=done, products_saved=saved, unmatched_mid=unmatched)
            page += 1
        with progress_lock:
            cancelled = progress["cancel_requested"]
        complete = not cancelled and done >= total_pages
        with db_connect() as db:
            db.execute("UPDATE global_sync_checkpoint SET complete=?,updated_at=?,error='' WHERE id=1",
                       (int(complete), utc_now()))
        set_progress(phase="stopped" if cancelled else "finished",
                     message=("Остановлено пользователем; можно продолжить" if cancelled else
                              f"Общий каталог завершён: сохранено {saved} товаров; активных партнёрств {partnership_count} из {partnership_total}, product_feed MID {partnership_feed_count}."),
                     current_mid=None, current_store="")
    except Exception as exc:
        error = str(exc).replace(token, "[redacted]")
        with db_connect() as db:
            db.execute("UPDATE global_sync_checkpoint SET error=?,updated_at=? WHERE id=1", (error, utc_now()))
        set_progress(errors=[{"mid": "", "name": "Общий каталог", "error": error}],
                     phase="finished", message=f"Обрыв на странице {done + 1}; можно продолжить")
    finally:
        set_progress(running=False)


def run_sync(token: str, mids: list[str], force: bool) -> None:
    all_ads = {str(a["advertiser_id"]): a for a in advertisers()}
    with db_connect() as db:
        for partner in db.execute("SELECT merchant_id, name FROM active_partners WHERE network='rakuten'"):
            all_ads.setdefault(partner["merchant_id"], {"advertiser_id": partner["merchant_id"], "name": partner["name"]})
    set_progress(running=True, phase="sync", current_mid=None, current_store="", done=0,
                 total=len(mids), products_saved=0, empty=0, unmatched_mid=0, errors=[], message="Синхронизация каталога",
                 started_at=utc_now(), cancel_requested=False)
    try:
        for mid in mids:
            with progress_lock:
                if progress["cancel_requested"]:
                    break
            ad = all_ads.get(mid)
            if not ad:
                continue
            set_progress(current_mid=mid, current_store=ad.get("name", ""))
            _, _, result = sync_one(ad, token, force)
            with db_connect() as db:
                backfill_partner_profiles(db)
            with progress_lock:
                progress["done"] += 1
                if result == "empty":
                    progress["empty"] += 1
                elif result not in ("ok", "cached"):
                    progress["errors"].append({"mid": mid, "name": ad.get("name", ""), "error": result})
                    if "HTTP 401" in result or "HTTP 403" in result:
                        progress["message"] = "Токен отклонён или недостаточно прав; синхронизация остановлена"
                        break
        with progress_lock:
            was_cancelled = progress["cancel_requested"]
        set_progress(phase="stopped" if was_cancelled else "finished",
                     message="Остановлено пользователем" if was_cancelled else "Синхронизация завершена",
                     current_mid=None, current_store="")
    finally:
        set_progress(running=False)


def send_json(handler: BaseHTTPRequestHandler, data, status: int = 200, headers: dict[str, str] | None = None) -> None:
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(raw)


class Handler(BaseHTTPRequestHandler):
    server_version = "RakutenLocalCatalog/1.0"

    def log_message(self, fmt, *args):
        # Do not write request headers, query data, or credentials to disk.
        return

    def send_bytes(self, data: bytes, content_type: str, status: int = 200, filename: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def create_admin_session(self) -> str:
        session = secrets.token_urlsafe(32)
        now = time.monotonic()
        with admin_sessions_lock:
            expired = [key for key, expiry in admin_sessions.items() if expiry <= now]
            for key in expired:
                admin_sessions.pop(key, None)
            admin_sessions[session] = now + ADMIN_SESSION_TTL
        return f"rakuten_catalog_admin={session}; Path=/; Max-Age={ADMIN_SESSION_TTL}; HttpOnly; SameSite=Strict"

    def is_admin_session(self) -> bool:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return False
        morsel = cookie.get("rakuten_catalog_admin")
        if not morsel:
            return False
        now = time.monotonic()
        with admin_sessions_lock:
            expiry = admin_sessions.get(morsel.value, 0)
            if expiry <= now:
                admin_sessions.pop(morsel.value, None)
                return False
            return True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/":
            return self.send_bytes((ROOT / "static" / "partners.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path == "/index.html":
            return self.send_bytes((ROOT / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path in ("/static/app.css", "/static/app.js", "/static/partners.js"):
            file = ROOT / parsed.path.lstrip("/")
            ctype = "text/css; charset=utf-8" if file.suffix == ".css" else "text/javascript; charset=utf-8"
            return self.send_bytes(file.read_bytes(), ctype)
        if parsed.path == "/api/advertisers":
            return send_json(self, advertisers())
        if parsed.path == "/api/partners":
            with db_connect() as db:
                rows = db.execute("""
                    SELECT p.*, COALESCE(NULLIF(p.category, ''), (
                        SELECT s.category FROM storefront s
                        WHERE s.network=p.network AND s.merchant_id=p.merchant_id AND s.category!=''
                        GROUP BY s.category ORDER BY COUNT(*) DESC, s.category LIMIT 1
                    ), '') AS storefront_category
                    FROM active_partners p ORDER BY p.name COLLATE NOCASE
                """).fetchall()
            return send_json(self, [dict(row) for row in rows])
        if parsed.path == "/api/admin/session":
            return send_json(self, {"authenticated": self.is_admin_session()})
        if parsed.path == "/api/storefront":
            network = qs.get("network", ["rakuten"])[0]
            mid = qs.get("mid", [""])[0]
            kind = qs.get("kind", ["product"])[0]
            try:
                offset = min(max(int(qs.get("offset", ["0"])[0]), 0), 2**63 - 1)
            except ValueError:
                return send_json(self, {"error": "Invalid offset"}, 400)
            with db_connect() as db:
                filters = (network, mid, kind)
                where = """FROM storefront s WHERE s.network=? AND s.merchant_id=? AND s.kind=?
                           AND EXISTS (SELECT 1 FROM active_partners p WHERE p.network=s.network
                               AND p.merchant_id=s.merchant_id AND p.advertiser_status='active')"""
                total = db.execute(f"SELECT COUNT(*) {where}", filters).fetchone()[0]
                rows = db.execute(f"SELECT s.* {where} ORDER BY title COLLATE NOCASE, source, item_id LIMIT 50 OFFSET ?", (*filters, offset)).fetchall()
            return send_json(self, {"total": total, "items": [dict(row) for row in rows]})
        if parsed.path == "/api/progress":
            with progress_lock:
                state = dict(progress)
            return send_json(self, state)
        if parsed.path == "/api/status":
            mid = qs.get("mid", [""])[0]
            with db_connect() as db:
                totals = db.execute("SELECT COUNT(*) AS products, COUNT(DISTINCT mid) AS stores FROM products").fetchone()
                if mid:
                    row = db.execute("SELECT * FROM sync_state WHERE mid=?", (mid,)).fetchone()
                    state = dict(row) if row else None
                    product_count = db.execute("SELECT COUNT(*) FROM products WHERE mid=?", (mid,)).fetchone()[0]
                else:
                    state, product_count = None, None
            return send_json(self, {"products": totals["products"], "stores_with_products": totals["stores"],
                                    "store": state, "selected_product_count": product_count})
        if parsed.path == "/api/products":
            mid = qs.get("mid", [""])[0]
            try:
                limit = min(max(int(qs.get("limit", ["50"])[0]), 1), 200)
                offset = max(int(qs.get("offset", ["0"])[0]), 0)
            except ValueError:
                return send_json(self, {"error": "Invalid limit or offset"}, 400)
            if not mid:
                return send_json(self, {"error": "mid is required"}, 400)
            with db_connect() as db:
                total = db.execute("SELECT COUNT(*) FROM products WHERE mid=?", (mid,)).fetchone()[0]
                rows = db.execute("SELECT * FROM products WHERE mid=? ORDER BY productname LIMIT ? OFFSET ?", (mid, limit, offset)).fetchall()
            return send_json(self, {"total": total, "offset": offset, "limit": limit, "items": [dict(r) for r in rows]})
        if parsed.path == "/api/export.csv":
            mid = qs.get("mid", [""])[0]
            with db_connect() as db:
                if mid:
                    rows = db.execute("SELECT * FROM products WHERE mid=? ORDER BY productname", (mid,)).fetchall()
                    filename = f"rakuten_products_{mid}.csv"
                else:
                    rows = db.execute("SELECT * FROM products ORDER BY mid, productname").fetchall()
                    filename = "rakuten_all_products.csv"
            out = io.StringIO(newline="")
            fields = ["mid", "network", "merchantname", "linkid", "createdon", "sku", "productname", "category_primary",
                      "category_secondary", "price_value", "price_currency", "saleprice_value", "saleprice_currency", "upccode",
                      "description_short", "description_long", "keywords", "linkurl", "imageurl", "updated_at"]
            writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore", lineterminator="\r\n")
            writer.writeheader()
            writer.writerows(dict(r) for r in rows)
            return self.send_bytes(("\ufeff" + out.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", filename=filename)
        return self.send_bytes(b"Not found", "text/plain; charset=utf-8", 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/sync/stop":
            set_progress(cancel_requested=True, message="Останавливаю после текущего запроса…")
            return send_json(self, {"ok": True})
        if parsed.path not in ("/api/sync", "/api/partners", "/api/creatives", "/api/admin/contacts"):
            return send_json(self, {"error": "Not found"}, 404)
        origin = self.headers.get("Origin", "")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return send_json(self, {"error": "Requests must come from this local app"}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 65536:
                return send_json(self, {"error": "Request too large"}, 413)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return send_json(self, {"error": "Invalid JSON"}, 400)
        if parsed.path == "/api/admin/contacts":
            if origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
                return send_json(self, {"error": "Контакты доступны только из локальной админ-панели"}, 403)
            if not self.is_admin_session():
                return send_json(self, {"error": "Сначала подтвердите админ-доступ действующим Rakuten API token"}, 401)
            mid = str(payload.get("mid", ""))
            network = str(payload.get("network", "rakuten"))
            if network not in ("rakuten", "cj") or not mid.isascii() or not mid.isdecimal():
                return send_json(self, {"error": "Некорректный ID партнёра"}, 400)
            with db_connect() as db:
                row = db.execute("""
                    SELECT contact_name, contact_job_title, contact_email, contact_phone, contact_country
                    FROM advertiser_contacts WHERE network=? AND network_id=? AND merchant_id=?
                """, (network, str(payload.get("network_id", "")), mid)).fetchone()
            return send_json(self, {"contacts": dict(row) if row else None})
        token = str(payload.get("token", "")).strip()
        if not token:
            return send_json(self, {"error": "Введите Bearer token"}, 400)
        if parsed.path == "/api/partners":
            try:
                count, _, _, _, _ = fetch_active_partnerships(token)
            except (RuntimeError, ValueError, OSError):
                return send_json(self, {"error": "Rakuten не вернул полный список активных партнёров. Проверьте доступ токена."}, 502)
            return send_json(self, {"count": count}, headers={"Set-Cookie": self.create_admin_session()})
        if parsed.path == "/api/creatives":
            mid = str(payload.get("mid", ""))
            with db_connect() as db:
                partner = db.execute("SELECT 1 FROM active_partners WHERE network='rakuten' AND merchant_id=? AND advertiser_status='active'", (mid,)).fetchone()
            if not partner or not mid.isascii() or not mid.isdecimal():
                return send_json(self, {"error": "Активный магазин не найден"}, 404)
            try:
                count = sync_creatives(token, mid)
            except (ET.ParseError, ValueError, OSError):
                return send_json(self, {"error": "Link Locator не вернул полный набор ссылок. Проверьте токен и доступ."}, 502)
            return send_json(self, {"count": count})
        force = bool(payload.get("force", False))
        mode = str(payload.get("mode", "")).strip()
        mid = str(payload.get("mid", "")).strip()
        available = advertisers()
        if mode == "global" and not mid:
            with progress_lock:
                if progress["running"]:
                    return send_json(self, {"error": "Синхронизация уже выполняется"}, 409)
            worker = threading.Thread(target=run_global_sync, args=(token, force), daemon=True)
            worker.start()
            return send_json(self, {"ok": True, "stores_queued": 0, "mode": "global"}, 202)
        if mid:
            chosen = next((a for a in available if a["advertiser_id"] == mid), None)
            if not chosen:
                with db_connect() as db:
                    partner = db.execute("SELECT name FROM active_partners WHERE network='rakuten' AND merchant_id=? AND advertiser_status='active'", (mid,)).fetchone()
                if partner:
                    chosen = {"advertiser_id": mid, "name": partner["name"]}
            if not chosen:
                return send_json(self, {"error": "Магазин не найден в CSV"}, 404)
            mids = [mid]
        else:
            mids = [a["advertiser_id"] for a in available if a.get("product_feed", "").lower() == "true"]
        with progress_lock:
            if progress["running"]:
                return send_json(self, {"error": "Синхронизация уже выполняется"}, 409)
        worker = threading.Thread(target=run_sync, args=(token, mids, force), daemon=True)
        worker.start()
        return send_json(self, {"ok": True, "stores_queued": len(mids), "mode": "store" if mid else "all_product_feed_stores"}, 202)


def main() -> None:
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Rakuten catalog is available at http://{HOST}:{PORT}")
    print("Keep this window open while using the catalog. Press Ctrl+C to stop the local server.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


def operator_refresh(action: str, mid: str, token: str) -> dict:
    if not DB_PATH.is_file():
        raise ValueError("The local Rakuten catalog has not been initialized")
    if action == "partnerships":
        active, total, feed_count, added, removed = fetch_active_partnerships(token)
        return {"count": active, "total": total, "feed_count": feed_count,
                "added": added, "removed": removed, "complete": True}
    if action not in ("products", "creatives") or not mid.isascii() or not mid.isdecimal():
        raise ValueError("Invalid catalog refresh request")
    with db_connect() as db:
        partner = db.execute("SELECT name FROM active_partners WHERE network='rakuten' AND merchant_id=? AND advertiser_status='active'", (mid,)).fetchone()
    if not partner:
        raise ValueError("This Rakuten advertiser is inactive or unknown")
    if action == "creatives":
        return {"count": sync_creatives(token, mid), "complete": True}
    sync_one({"advertiser_id": mid, "name": partner["name"]}, token, True)
    with db_connect() as db:
        result = db.execute("SELECT * FROM sync_state WHERE mid=?", (mid,)).fetchone()
    if not result or result["error"]:
        error = result["error"] if result else ""
        if re.match(r"(?:Rakuten API )?HTTP(?: Error)? 401\b", error):
            return {"error_code": "rakuten_unauthorized"}
        if re.match(r"(?:Rakuten API )?HTTP(?: Error)? 403\b", error):
            return {"error_code": "rakuten_forbidden"}
        raise RuntimeError("Rakuten Product Search did not finish")
    return {"count": result["match_total"], "pages": result["fetched_pages"], "complete": bool(result["complete"])}


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["operator-refresh"]:
        try:
            body = json.load(sys.stdin)
            print(json.dumps(operator_refresh(body["action"], body.get("mid", ""), body["token"])))
        except (KeyError, OSError, RuntimeError, ValueError, sqlite3.Error, ET.ParseError):
            sys.exit(1)
    elif len(sys.argv) > 2 and sys.argv[1] == "import-feed":
        init_db()
        for path in sys.argv[2:]:
            with db_connect() as db:
                mid, count = import_text_feed(db, path)
            print(f"MID {mid}: {count} products")
    else:
        main()
