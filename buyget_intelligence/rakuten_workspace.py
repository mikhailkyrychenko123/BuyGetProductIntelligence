"""Store-scoped Rakuten connection metadata and advertiser shortlist."""

import csv
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
from urllib.error import HTTPError, URLError


def init_workspace(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rakuten_workspaces (
        site_id TEXT PRIMARY KEY, sid TEXT NOT NULL, partners TEXT NOT NULL, queued TEXT NOT NULL
    )""")


def active_partners(token):
    """Read the full relationship list, including pending and declined requests."""
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{10,4096}", token):
        raise ValueError("Enter a Rakuten channel Bearer token.")
    partners = {}
    for page in range(1, 101):
        params = urlencode({"limit": 200, "page": page})
        request = Request(f"https://api.linksynergy.com/v1/partnerships?{params}",
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        try:
            with build_opener(NoRedirect).open(request, timeout=8) as response:
                payload = json.load(response)
        except HTTPError as error:
            if error.code in (401, 403):
                raise ValueError("Rakuten rejected this token. Generate a fresh API access token with access to the intended channel.") from None
            raise ValueError("Rakuten could not complete the partnership sync. Try again later.") from None
        except (URLError, TimeoutError, ValueError):
            raise ValueError("Unable to read Rakuten partnerships. Check the selected channel token.") from None
        rows = payload.get("partnerships")
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            raise ValueError("Rakuten returned an unexpected partnership list.")
        for row in rows:
            advertiser = row.get("advertiser") or {}
            mid = str(advertiser.get("id", ""))
            if re.fullmatch(r"[0-9]{1,20}", mid):
                partners[mid] = {"name": str(advertiser.get("name") or f"MID {mid}"),
                                 "status": str(row.get("status") or "unknown").lower(),
                                 "advertiser_status": str(advertiser.get("status") or "").lower(),
                                 "applied_at": row.get("apply_datetime")}
        metadata = payload.get("metadata") or payload.get("_metadata") or {}
        links = metadata.get("links") or metadata.get("_links") or {}
        total = metadata.get("total")
        if total is not None and len(partners) >= int(total):
            return {"complete": True, "records": partners}
        if not links.get("next") and len(rows) < 200 and total is None and rows:
            return {"complete": False, "records": partners}
        if not rows:
            break
    raise ValueError("Rakuten did not return a complete partnership list.")


def unpack_relationships(snapshot):
    if isinstance(snapshot.get("records"), dict):
        return snapshot.get("complete") is True, snapshot["records"]
    return False, {mid: {"name": name, "status": "active"} for mid, name in snapshot.items()}


def directory(path):
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        markets = {"1": "US", "3": "UK", "5": "Canada", "7": "France", "8": "Brazil", "9": "Germany", "11": "Japan", "41": "Australia"}
        return {
            row["advertiser_id"]: {"name": row["name"], "feed_offered": row.get("product_feed", "").lower() == "true",
                                   "market": markets.get(row.get("network"), "Unknown"),
                                   "ships_to": row.get("ships_to") or "Unknown", "website": advertiser_website(row.get("url")),
                                   "rakuten_site_id": row.get("rakuten_site_id", "")}
            for row in csv.DictReader(source) if re.fullmatch(r"[0-9]{1,20}", row.get("advertiser_id", ""))
        }


def advertiser_website(value):
    value = (value or "").strip()
    if not value or any(char.isspace() for char in value):
        return ""
    if "://" not in value:
        value = "https://" + value
    try:
        url = urlsplit(value)
        return value if url.scheme in ("http", "https") and url.hostname and "." in url.hostname and url.username is None else ""
    except ValueError:
        return ""


def private_catalog(site, sid):
    """Resolve only an operator-provisioned catalog for this store and SID."""
    manifest = os.environ.get("BUYGET_RAKUTEN_WORKSPACE_MANIFEST")
    if not manifest or not sid:
        return None
    try:
        entry = json.loads(Path(manifest).read_text(encoding="utf-8"))[site]
        path = Path(entry["database"])
        if entry["sid"] == sid and path.is_absolute() and path.is_file():
            return path
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def feed_dates(path):
    if path is None:
        return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return dict(db.execute("SELECT merchant_id, observed_at FROM rakuten_snapshot_state"))
    except sqlite3.Error:
        return {}
