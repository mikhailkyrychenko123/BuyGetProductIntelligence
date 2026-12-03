"""Opt-in store introductions and aggregate bundle signals."""

import time


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS network_profiles (
            site TEXT PRIMARY KEY, name TEXT NOT NULL, market TEXT NOT NULL, category TEXT NOT NULL, enabled INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS network_requests (
            first TEXT NOT NULL, second TEXT NOT NULL, sender TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
            PRIMARY KEY(first, second)
        );
        CREATE TABLE IF NOT EXISTS network_messages (
            id INTEGER PRIMARY KEY, first TEXT NOT NULL, second TEXT NOT NULL, sender TEXT NOT NULL,
            text TEXT NOT NULL, sent INTEGER NOT NULL
        );
    """)


def profile(db, site):
    row = db.execute("SELECT * FROM network_profiles WHERE site=?", (site,)).fetchone()
    return dict(row) if row else {"site": site, "enabled": 0, "name": "", "market": "", "category": ""}


def overview(db, site):
    own = profile(db, site)
    if not own["enabled"]:
        return {"profile": own, "matches": [], "requests": []}
    signals = {}
    since = int(time.time()) - 90 * 86400
    for row in db.execute("""SELECT e.site_id, json_extract(e.payload,'$.offer_id') AS offer
        FROM events e JOIN network_profiles p ON p.site=e.site_id AND p.enabled=1
        WHERE e.received_at>=? AND e.event_type='collection_item_saved' AND offer IS NOT NULL
        GROUP BY e.site_id, offer HAVING COUNT(DISTINCT NULLIF(e.session_id,''))>=3""", (since,)):
        signals.setdefault(row["site_id"], set()).add(row["offer"])
    matches = []
    for peer in db.execute("SELECT * FROM network_profiles WHERE enabled=1 AND site!=?", (site,)):
        common = len(signals.get(site, set()) & signals.get(peer["site"], set()))
        reasons = []
        if common:
            reasons.append("Shoppers saved some of the same partner offers")
        if own["market"].casefold() == peer["market"].casefold():
            reasons.append("Same declared market")
        if own["category"].casefold() == peer["category"].casefold():
            reasons.append("Related store category")
        if reasons:
            matches.append({"site": peer["site"], "name": peer["name"], "market": peer["market"],
                            "category": peer["category"], "reasons": reasons,
                            "strength": "Strong match" if common >= 2 and len(reasons) >= 2 else "Possible match",
                            "score": min(common, 5) * 3 + len(reasons)})
    matches.sort(key=lambda row: (-row["score"], row["name"].casefold()))
    requests = []
    for row in db.execute("""SELECT r.*, p.name AS peer_name FROM network_requests r
        JOIN network_profiles p ON p.site=CASE WHEN r.first=? THEN r.second ELSE r.first END AND p.enabled=1
        WHERE (r.first=? OR r.second=?) ORDER BY r.status, p.name""", (site, site, site)):
        peer = row["second"] if row["first"] == site else row["first"]
        requests.append({"peer": peer, "name": row["peer_name"], "incoming": row["sender"] != site,
                         "status": row["status"], "note": row["note"]})
    return {"profile": own, "matches": matches[:30], "requests": requests}


def update(db, site, body):
    action = body.get("action")
    if action == "profile":
        values = [body.get(key, "") for key in ("name", "market", "category")]
        enabled = body.get("enabled") is True
        if any(not isinstance(value, str) or len(value) > 80 for value in values) or (enabled and not all(value.strip() for value in values)):
            raise ValueError("Enter a store name, market and category.")
        db.execute("INSERT OR REPLACE INTO network_profiles VALUES (?, ?, ?, ?, ?)",
                   (site, *(value.strip() for value in values), enabled))
        return {}
    peer = body.get("peer")
    if not isinstance(peer, str) or site == peer or not (profile(db, site)["enabled"] and profile(db, peer)["enabled"]):
        raise ValueError("Both stores must opt in to introductions.")
    first, second = sorted((site, peer))
    pair = (first, second)
    row = db.execute("SELECT * FROM network_requests WHERE first=? AND second=?", pair).fetchone()
    if action == "request":
        note = body.get("text", "")
        if not isinstance(note, str) or not 0 < len(note.strip()) <= 500:
            raise ValueError("Add a short introduction (up to 500 characters).")
        db.execute("INSERT OR IGNORE INTO network_requests VALUES (?, ?, ?, 'pending', ?)", (*pair, site, note.strip()))
    elif action in ("accept", "decline"):
        if not row or row["status"] != "pending" or row["sender"] == site:
            raise ValueError("Only the recipient can respond to a pending request.")
        db.execute("UPDATE network_requests SET status=? WHERE first=? AND second=?",
                   ("accepted" if action == "accept" else "declined", *pair))
    elif action in ("messages", "send"):
        if not row or row["status"] != "accepted":
            raise ValueError("Accept the introduction before messaging.")
        if action == "send":
            content = body.get("text", "")
            if not isinstance(content, str) or not 0 < len(content.strip()) <= 2000:
                raise ValueError("Enter a message of up to 2,000 characters.")
            db.execute("INSERT INTO network_messages(first,second,sender,text,sent) VALUES (?,?,?,?,?)",
                       (*pair, site, content.strip(), int(time.time())))
        messages = db.execute("""SELECT sender,text,sent FROM (SELECT id,sender,text,sent FROM network_messages
            WHERE first=? AND second=? ORDER BY id DESC LIMIT 100) ORDER BY id""", pair)
        return {"messages": [dict(message) for message in messages]}
    else:
        raise ValueError("Choose a valid introduction action.")
    return {}


def bundle_insights(db, site, since):
    return [dict(row) for row in db.execute("""WITH filtered AS (
        SELECT session_id,product_id,event_type,json_extract(payload,'$.offer_id') AS offer
        FROM events WHERE site_id=? AND received_at>=? AND session_id!='' AND product_id!=''
        AND event_type IN ('offer_impression','collection_item_saved','product_added_to_cart')
    ), carts AS (
        SELECT DISTINCT session_id,product_id FROM filtered WHERE event_type='product_added_to_cart'
    )
    SELECT f.product_id,f.offer AS offer_id,
           COALESCE(NULLIF(MAX(p.title),''),f.product_id) AS product_title,
           COUNT(DISTINCT CASE WHEN f.event_type='offer_impression' THEN f.session_id END) AS impressions,
           COUNT(DISTINCT CASE WHEN f.event_type='collection_item_saved' THEN f.session_id END) AS saves,
           COUNT(DISTINCT CASE WHEN f.event_type='collection_item_saved' AND c.session_id IS NOT NULL
                               THEN f.session_id END) AS paired_cart
    FROM filtered f LEFT JOIN carts c USING(session_id,product_id)
    LEFT JOIN connected_products p ON p.site_id=?1 AND p.product_id=f.product_id
    WHERE f.offer IS NOT NULL GROUP BY f.product_id,f.offer
    ORDER BY paired_cart DESC,saves DESC,impressions DESC LIMIT 50""", (site, since))]
