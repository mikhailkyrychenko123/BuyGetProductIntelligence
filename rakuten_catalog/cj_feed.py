"""Discover or import one CJ Shopping feed into the shared storefront catalog."""

import argparse
import getpass
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:  # Also importable by the BuyGet operator API as a namespace package.
    from .catalog import catalog_price, init_catalog, original_url
except ImportError:  # Direct execution from this folder.
    from catalog import catalog_price, init_catalog, original_url


ENDPOINT = "https://ads.api.cj.com/query"


def numeric_id(value):
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise argparse.ArgumentTypeError("Expected a numeric CJ ID")
    return value


def query(token, graphql):
    request = Request(ENDPOINT, data=graphql.encode(), method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "text/plain", "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=45) as response:
            result = json.load(response)
    except HTTPError as error:
        # CJ returns the actionable GraphQL validation message in the response
        # body, while the status line alone only says "400 Bad Request".
        body = error.read(4096).decode("utf-8", errors="replace").strip()
        try:
            payload = json.loads(body)
            messages = [item.get("message", "") for item in payload.get("errors", [])]
            body = "; ".join(message for message in messages if message) or body
        except (TypeError, ValueError):
            pass
        body = re.sub(r"\s+", " ", body)
        raise ValueError(f"CJ API HTTP {error.code}: {body[:400] or error.reason}") from None
    if result.get("errors"):
        messages = [item.get("message", "") for item in result["errors"] if isinstance(item, dict)]
        detail = "; ".join(message for message in messages if message)
        raise ValueError(f"CJ rejected the query: {detail[:400] or 'GraphQL returned errors.'}")
    if not result.get("data"):
        raise ValueError("CJ returned no data. Check token access, Company ID, feed and PID.")
    return result["data"]


def discover(token, company, advertiser):
    return query(token, f'''{{ shoppingProductFeeds(companyId: "{company}", partnerIds: ["{advertiser}"]) {{
        totalCount resultList {{ adId advertiserId advertiserName feedName productCount advertiserCountry currency lastUpdated }}
    }} }}''')["shoppingProductFeeds"]["resultList"]


def fetch_products(token, company, advertiser, ad, pid):
    # CJ's offset is zero-based. Starting at 1 silently skips the first
    # product, so the final page is short even when totalCount is correct.
    offset = 0
    expected = None
    received = 0
    items = {}
    while expected is None or received < expected:
        page = query(token, f'''{{ shoppingProducts(companyId: "{company}", adIds: ["{ad}"],
          partnerIds: ["{advertiser}"], partnerStatus: JOINED, limit: 500, offset: {offset}) {{
          totalCount count resultList {{
            id advertiserId title brand productType googleProductCategory {{ name }} imageLink description
            price {{ amount currency }} linkCode(pid: "{pid}") {{ clickUrl }}
          }}
        }} }}''')["shoppingProducts"]
        total = int(page["totalCount"])
        if total > 10000:
            return fetch_large_products(token, company, advertiser, ad, pid)
        if expected is not None and total != expected:
            raise ValueError("The CJ feed changed during pagination. Retry the import.")
        expected = total
        batch = page["resultList"]
        if not batch and received < total:
            raise ValueError(f"CJ returned an empty page at offset {offset} of {total} records.")
        for item in batch:
            key = str(item["id"])
            if str(item["advertiserId"]) != advertiser:
                raise ValueError("CJ returned a product for an unexpected advertiser. Retry the import.")
            existing = items.get(key)
            if existing is not None and existing != item:
                raise ValueError("CJ returned conflicting records for the same product ID. The existing snapshot was kept.")
            items.setdefault(key, item)
        received += len(batch)
        offset += len(batch)
    if expected is not None and received != expected:
        raise ValueError(f"CJ returned {received} of {expected} feed records.")
    return items


def fetch_large_products(token, company, advertiser, ad, pid):
    """Use CJ's nextPage cursor for feeds above the 10,000 offset limit."""
    page_token = None
    expected = None
    received = 0
    items = {}
    while True:
        page_arg = f", page: {json.dumps(page_token)}" if page_token else ""
        page = query(token, f'''{{ products(companyId: "{company}", adIds: ["{ad}"],
          partnerIds: ["{advertiser}"], partnerStatus: JOINED, limit: 10000{page_arg}) {{
          totalCount nextPage resultList {{
            id advertiserId title brand imageLink description price {{ amount currency }}
            ... on Shopping {{ productType googleProductCategory {{ name }} }}
            linkCode(pid: "{pid}") {{ clickUrl }}
          }}
        }} }}''')["products"]
        total = int(page["totalCount"])
        if expected is not None and total != expected:
            raise ValueError("The CJ feed changed during pagination. Retry the import.")
        expected = total
        batch = page["resultList"]
        if not batch and received < total:
            raise ValueError("CJ returned an incomplete page. Retry the import.")
        for item in batch:
            key = str(item["id"])
            if str(item["advertiserId"]) != advertiser:
                raise ValueError("CJ returned a product for an unexpected advertiser. Retry the import.")
            existing = items.get(key)
            if existing is not None and existing != item:
                raise ValueError("CJ returned conflicting records for the same product ID. The existing snapshot was kept.")
            items.setdefault(key, item)
        received += len(batch)
        page_token = page.get("nextPage")
        if not page_token:
            break
    if expected is not None and received != expected:
        raise ValueError("CJ returned an incomplete product feed. Retry the import.")
    return items


def save_feed(path, feed, products, pid):
    advertiser = str(feed["advertiserId"])
    source = "cj-feed-" + str(feed["adId"])
    timestamp = datetime.now(timezone.utc).isoformat()
    rows, details = [], []
    for key, item in products.items():
        url = (item.get("linkCode") or {}).get("clickUrl") or ""
        if not re.fullmatch(r"https://(?:www\.)?(?:anrdoezrs\.net|dpbolvw\.net|jdoqocy\.com|kqzyfj\.com|tkqlhce\.com)"
                            rf"/click-{pid}-[0-9]+(?:\?[^\s#]*)?", url, flags=re.ASCII):
            continue
        price = item.get("price") or {}
        image = original_url(item.get("imageLink") or "")
        category = item.get("productType") or []
        if isinstance(category, str):
            category = [category]
        google_category = (item.get("googleProductCategory") or {}).get("name") or ""
        category = " · ".join(str(value) for value in category if value) or google_category
        rows.append((advertiser, source, key, item["title"], category[:500], url, image,
                     catalog_price(str(price.get("amount", ""))),
                     price.get("currency") or "", timestamp))
        details.append((advertiser, source, key, (item.get("brand") or "")[:200], (item.get("description") or "")[:5000]))
    if not rows:
        raise ValueError("CJ returned no usable tracked product links. The existing snapshot was kept.")
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        init_catalog(db)
        db.execute("""INSERT INTO active_partners(network, merchant_id, name, category, advertiser_status)
            VALUES ('cj', ?, ?, 'Shopping', 'active') ON CONFLICT(network, merchant_id) DO UPDATE SET
            name=excluded.name, advertiser_status='active'""",
                   (advertiser, feed["advertiserName"]))
        for table in ("storefront_items", "catalog_product_details"):
            db.execute(f"DELETE FROM {table} WHERE network='cj' AND merchant_id=? AND source=?", (advertiser, source))
        db.executemany("""INSERT INTO storefront_items(network, merchant_id, source, kind, item_id, title,
            category, affiliate_url, image_url, price, currency, source_updated_at)
            VALUES ('cj', ?, ?, 'product', ?, ?, ?, ?, ?, ?, ?, ?)""", rows)
        db.executemany("""INSERT INTO catalog_product_details(network, merchant_id, source, item_id, brand, description)
            VALUES ('cj', ?, ?, ?, ?, ?)""", details)
    return len(rows)


def import_selected(path, token, company, advertiser, feed_ids, pid):
    """Import selected Shopping feed snapshots, keeping each completed feed atomic."""
    available = {str(row["adId"]): row for row in discover(token, company, advertiser)}
    results = []
    for feed_id in feed_ids:
        feed = available.get(feed_id)
        if not feed or str(feed.get("advertiserId")) != advertiser:
            results.append({"feed_id": feed_id, "status": "failed", "error": "Feed not found for this advertiser."})
            continue
        try:
            products = fetch_products(token, company, advertiser, feed_id, pid)
            saved = save_feed(path, feed, products, pid)
            results.append({"feed_id": feed_id, "name": feed.get("feedName", ""),
                            "status": "imported", "products": saved, "received": len(products)})
        except Exception as error:
            detail = str(error).replace(token, "[REDACTED]")[:500]
            results.append({"feed_id": feed_id, "name": feed.get("feedName", ""),
                            "status": "failed", "error": detail or "CJ feed import failed."})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True, type=numeric_id)
    parser.add_argument("--advertiser", required=True, type=numeric_id)
    parser.add_argument("--feed", type=numeric_id, help="Feed Ad ID to import. Omit to list feeds.")
    parser.add_argument("--pid", type=numeric_id, help="CJ promotional property for tracked links")
    parser.add_argument("--db", help="Path to the existing shared SQLite catalog")
    args = parser.parse_args()
    if args.feed and not (args.pid and args.db):
        parser.error("--feed requires --pid and --db")
    token = os.environ.get("BUYGET_CJ_TOKEN") or getpass.getpass("CJ Personal Access Token: ")
    try:
        feeds = discover(token, args.company, args.advertiser)
        if not args.feed:
            print(json.dumps(feeds, indent=2, ensure_ascii=False))
            return
        feed = next((row for row in feeds if str(row["adId"]) == args.feed
                     and str(row["advertiserId"]) == args.advertiser), None)
        if not feed:
            raise ValueError("This Shopping feed was not found for the selected advertiser.")
        products = fetch_products(token, args.company, args.advertiser, args.feed, args.pid)
        print(f"Imported {save_feed(args.db, feed, products, args.pid)} of {len(products)} CJ products.")
    except (URLError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"CJ import failed: {error}\n")


if __name__ == "__main__":
    main()
