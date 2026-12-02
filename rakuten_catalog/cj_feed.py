"""Discover or import one CJ Shopping feed into the shared storefront catalog."""

import argparse
import getpass
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from urllib.error import URLError
from urllib.request import Request, urlopen

from catalog import catalog_price, init_catalog


ENDPOINT = "https://ads.api.cj.com/query"


def numeric_id(value):
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise argparse.ArgumentTypeError("Expected a numeric CJ ID")
    return value


def query(token, graphql):
    request = Request(ENDPOINT, data=graphql.encode(), method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "text/plain", "Accept": "application/json",
    })
    with urlopen(request, timeout=45) as response:
        result = json.load(response)
    if result.get("errors") or not result.get("data"):
        raise ValueError("CJ rejected the query. Check token access, Company ID, feed and PID.")
    return result["data"]


def discover(token, company, advertiser):
    return query(token, f'''{{ shoppingProductFeeds(companyId: "{company}", partnerIds: ["{advertiser}"]) {{
        totalCount resultList {{ adId advertiserId advertiserName feedName productCount currency lastUpdated }}
    }} }}''')["shoppingProductFeeds"]["resultList"]


def fetch_products(token, company, advertiser, ad, pid):
    offset = 1
    expected = None
    items = {}
    while expected is None or offset <= expected:
        page = query(token, f'''{{ shoppingProducts(companyId: "{company}", adIds: ["{ad}"],
          partnerIds: ["{advertiser}"], partnerStatus: joined, limit: 500, offset: {offset}) {{
          totalCount resultList {{
            id advertiserId title description price {{ amount currency }} linkCode(pid: "{pid}") {{ clickUrl }}
          }}
        }} }}''')["shoppingProducts"]
        total = int(page["totalCount"])
        if total > 10000:
            raise ValueError("This feed needs CJ cursor pagination or the full-feed subscription.")
        if expected is not None and total != expected:
            raise ValueError("The CJ feed changed during pagination. Retry the import.")
        expected = total
        batch = page["resultList"]
        if not batch and offset <= total:
            raise ValueError("CJ returned an incomplete page. Retry the import.")
        for item in batch:
            key = str(item["id"])
            if str(item["advertiserId"]) != advertiser or key in items:
                raise ValueError("CJ returned an unexpected or duplicate product. Retry the import.")
            items[key] = item
        offset += len(batch)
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
        rows.append((advertiser, source, key, item["title"], url, catalog_price(str(price.get("amount", ""))),
                     price.get("currency") or "", timestamp))
        details.append((advertiser, source, key, item.get("description") or ""))
    if not rows:
        raise ValueError("CJ returned no usable tracked product links. The existing snapshot was kept.")
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        init_catalog(db)
        db.execute("""INSERT INTO active_partners(network, merchant_id, name, category)
            VALUES ('cj', ?, ?, 'Shopping') ON CONFLICT(network, merchant_id) DO UPDATE SET name=excluded.name""",
                   (advertiser, feed["advertiserName"]))
        for table in ("storefront_items", "catalog_product_details"):
            db.execute(f"DELETE FROM {table} WHERE network='cj' AND merchant_id=? AND source=?", (advertiser, source))
        db.executemany("""INSERT INTO storefront_items(network, merchant_id, source, kind, item_id, title,
            affiliate_url, price, currency, source_updated_at) VALUES ('cj', ?, ?, 'product', ?, ?, ?, ?, ?, ?)""", rows)
        db.executemany("""INSERT INTO catalog_product_details(network, merchant_id, source, item_id, brand, description)
            VALUES ('cj', ?, ?, ?, '', ?)""", details)
    return len(rows)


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
