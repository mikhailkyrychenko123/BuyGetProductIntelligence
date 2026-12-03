"""Read models and audit records for the BuyGet operator."""

import json
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from decimal import Decimal


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS operator_audit (
        id INTEGER PRIMARY KEY, happened INTEGER NOT NULL, actor TEXT NOT NULL, site TEXT NOT NULL,
        action TEXT NOT NULL, details TEXT NOT NULL
    )""")


def audit(db, scope, site, action, changes):
    if changes:
        db.execute("INSERT INTO operator_audit(happened,actor,site,action,details) VALUES (?,?,?,?,?)",
                   (int(time.time()), "store:" + scope if scope else "operator", site, action, json.dumps(changes)))


def settings_audit(db, scope, site, previous, current):
    defaults = {"offer_source": "shared", "scenarios_enabled": True, "analytics_enabled": True,
                "operator_paused": False, "merchant_paused": False, "layout": "carousel", "saved_panel": "auto"}
    keys = (*defaults, "selected_scenarios", "enabled", "preview", "market", "own_sid")
    changes = {}
    for key in keys:
        before = previous.get(key, defaults.get(key))
        after = current.get(key, defaults.get(key))
        if before != after:
            changes[key] = {"before": before, "after": after}
    audit(db, scope, site, "Store settings", changes)


def feed_health(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        state = dict(db.execute("SELECT merchant_id,observed_at FROM rakuten_snapshot_state")) if "rakuten_snapshot_state" in tables else {}
        feeds = {
            row["merchant_id"]: dict(row) for row in db.execute("""SELECT p.merchant_id,p.name,
                COUNT(i.item_id) AS products,MAX(i.source_updated_at) AS imported
                FROM active_partners p LEFT JOIN storefront_items i ON i.network=p.network AND i.merchant_id=p.merchant_id
                    AND i.source='product-catalog' AND i.kind='product'
                WHERE p.network='rakuten' GROUP BY p.merchant_id,p.name""")
        }
        changes = defaultdict(dict)
        if "rakuten_product_history" in tables:
            for row in db.execute("""SELECT h.merchant_id,h.change_type,COUNT(*) AS total FROM rakuten_product_history h
                JOIN rakuten_snapshot_state s ON s.merchant_id=h.merchant_id AND s.observed_at=h.observed_at
                WHERE h.change_type IN ('added','removed') GROUP BY h.merchant_id,h.change_type"""):
                changes[row["merchant_id"]][row["change_type"]] = row["total"]
        files = defaultdict(list)
        if "rakuten_sync_results" in tables:
            for row in db.execute("SELECT * FROM rakuten_sync_results ORDER BY feed"):
                files[row["merchant"]].append(dict(row))
        for mid in dict.fromkeys([*feeds, *state, *files]):
            row = feeds.setdefault(mid, {"merchant_id": mid, "name": f"Rakuten advertiser {mid}", "products": 0})
            row.update(imported=state.get(mid, row.get("imported")), files=files[mid],
                       added=changes[mid].get("added", 0) if mid in state else None,
                       removed=changes[mid].get("removed", 0) if mid in state else None)
        return list(feeds.values())


def reports(db, days):
    since = int(time.time()) - days * 86400
    activity = db.execute("""SELECT COUNT(*) AS events,COUNT(DISTINCT site_id) AS stores,
        COUNT(CASE WHEN event_type='product_viewed' THEN 1 END) AS views,
        COUNT(CASE WHEN event_type='offer_clicked' THEN 1 END) AS clicks,
        COUNT(CASE WHEN event_type='collection_item_saved' THEN 1 END) AS saves
        FROM events WHERE received_at>=? AND source='browser'""", (since,)).fetchone()
    orders = defaultdict(lambda: {"orders": 0, "with_revenue": 0, "revenue": Decimal(0)})
    for row in db.execute("""SELECT json_extract(payload,'$.currency') AS currency,
        json_extract(payload,'$.revenue') AS revenue FROM events
        WHERE received_at>=? AND event_type='purchase_completed' AND source='server'""", (since,)):
        totals = orders[row["currency"] or "Unknown"]
        totals["orders"] += 1
        if row["revenue"] is not None:
            totals["revenue"] += Decimal(str(row["revenue"]))
            totals["with_revenue"] += 1
    rakuten = db.execute("""WITH ranked AS (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY sid,transaction_id ORDER BY rowid DESC) AS preference
        FROM rakuten_report_rows
    )
    SELECT currency,COUNT(*) AS transactions,SUM(sales_minor)/10000.0 AS sales,SUM(commission_minor)/10000.0 AS commission
    FROM ranked WHERE preference=1 AND report_date>=date('now',?) GROUP BY currency ORDER BY currency""",
                         (f"-{days - 1} days",)).fetchall()
    return {"activity": dict(activity),
            "orders": [{"currency": currency, **totals, "revenue": str(totals["revenue"])} for currency, totals in sorted(orders.items())],
            "rakuten": [dict(row) for row in rakuten]}
