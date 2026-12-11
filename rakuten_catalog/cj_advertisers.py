"""Import joined CJ advertiser profiles into the shared affiliate catalog."""

import argparse
import getpass
import json
import os
import re
import sqlite3
from contextlib import closing
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

try:  # Also importable by the BuyGet operator API as a namespace package.
    from .catalog import init_catalog
except ImportError:  # Direct execution from this folder.
    from catalog import init_catalog


ENDPOINT = "https://advertiser-lookup.api.cj.com/v2/advertiser-lookup"


def numeric_id(value):
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise argparse.ArgumentTypeError("Expected a numeric CJ ID")
    return value


def lookup_page(token, cid, page):
    params = urlencode({
        "requestor-cid": cid,
        "advertiser-ids": "joined",
        "page-number": page,
        "records-per-page": 100,
    })
    request = Request(ENDPOINT + "?" + params, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/xml",
    })
    with urlopen(request, timeout=45) as response:
        root = ElementTree.fromstring(response.read())
    advertisers = root.find("advertisers")
    if advertisers is None:
        raise ValueError("CJ returned an unexpected Advertiser Lookup response")
    total = int(advertisers.attrib.get("total-matched", "0"))
    return total, [parse_advertiser(node) for node in advertisers.findall("advertiser")]


def text(node, path):
    value = node.findtext(path, default="")
    return " ".join(value.split())


def parse_advertiser(node):
    category = node.find("primary-category")
    parent = text(category, "parent") if category is not None else ""
    child = text(category, "child") if category is not None else ""
    actions = []
    for action in node.findall("./actions/action"):
        commissions = []
        commission = action.find("commission")
        if commission is not None:
            default = text(commission, "default")
            if default:
                commissions.append({"type": "default", "value": default})
            for item_list in commission.findall("itemlist"):
                commissions.append({
                    "type": "itemlist",
                    "name": item_list.attrib.get("name", ""),
                    "id": item_list.attrib.get("id", ""),
                    "value": " ".join((item_list.text or "").split()),
                })
        actions.append({"name": text(action, "name"), "type": text(action, "type"),
                        "commission": commissions})
    fields = (
        "account-status", "seven-day-epc", "three-month-epc", "language", "advertiser-name",
        "program-url", "relationship-status", "mobile-supported", "mobile-tracking-certified",
        "cookieless-tracking-enabled", "network-rank", "performance-incentives",
    )
    profile = {key.replace("-", "_"): text(node, key) for key in fields}
    profile.update({
        "category_parent": parent,
        "category_child": child,
        "link_types": [text(x, ".") for x in node.findall("./link-types/link-type") if text(x, ".")],
        "actions": actions,
        "source": "CJ Advertiser Lookup API",
    })
    cid = text(node, "advertiser-id")
    name = profile["advertiser_name"]
    if not re.fullmatch(r"[0-9]{1,20}", cid) or not name:
        raise ValueError("CJ returned an advertiser without a valid CID or name")
    return cid, profile


def import_profiles(db_path, cid, token):
    page = 1
    total = None
    entries = []
    while total is None or len(entries) < total:
        page_total, batch = lookup_page(token, cid, page)
        if total is not None and page_total != total:
            raise ValueError("CJ advertiser results changed during pagination; retry the sync")
        total = page_total
        if not batch and len(entries) < total:
            raise ValueError("CJ returned an incomplete advertiser page; retry the sync")
        entries.extend(batch)
        page += 1

    with closing(sqlite3.connect(db_path, timeout=30)) as db, db:
        init_catalog(db)
        for advertiser_id, profile in entries:
            name = profile["advertiser_name"]
            category = " · ".join(filter(None, (profile["category_parent"], profile["category_child"])))
            website = profile["program_url"]
            summary = " · ".join(filter(None, [
                f"CJ joined advertiser · {profile['account_status']}" if profile["account_status"] else "CJ joined advertiser",
                category,
                f"7-day EPC {profile['seven_day_epc']}" if profile["seven_day_epc"] else "",
                f"3-month EPC {profile['three_month_epc']}" if profile["three_month_epc"] else "",
                "Links: " + ", ".join(profile["link_types"]) if profile["link_types"] else "",
            ]))[:500]
            encoded = json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
            raw_status = profile["account_status"].strip().casefold()
            advertiser_status = "active" if raw_status in ("joined", "active") else raw_status or "active"
            db.execute("""INSERT INTO advertiser_profiles
                (network, merchant_id, network_id, name, url, description, profile_data)
                VALUES ('cj', ?, '', ?, ?, ?, ?)
                ON CONFLICT(network, network_id, merchant_id) DO UPDATE SET
                    name=excluded.name,
                    url=CASE WHEN excluded.url!='' THEN excluded.url ELSE advertiser_profiles.url END,
                    description=CASE WHEN excluded.description!='' THEN excluded.description ELSE advertiser_profiles.description END,
                    profile_data=excluded.profile_data""",
                       (advertiser_id, name, website, summary, encoded))
            db.execute("""INSERT INTO active_partners
                (network, merchant_id, network_id, name, category, advertiser_status, url, description)
                VALUES ('cj', ?, '', ?, ?, ?, ?, ?)
                ON CONFLICT(network, merchant_id) DO UPDATE SET
                    name=excluded.name, category=excluded.category, advertiser_status=excluded.advertiser_status,
                    url=CASE WHEN excluded.url!='' THEN excluded.url ELSE active_partners.url END,
                    description=CASE WHEN excluded.description!='' THEN excluded.description ELSE active_partners.description END""",
                       (advertiser_id, name, category, advertiser_status, website, summary))
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True, type=numeric_id, help="Publisher CID shown in your CJ account URL")
    parser.add_argument("--db", help="Path to the shared SQLite catalog")
    args = parser.parse_args()
    db_path = args.db or os.environ.get("BUYGET_CATALOG_DB")
    if not db_path:
        parser.error("Provide --db or set BUYGET_CATALOG_DB")
    token = os.environ.get("BUYGET_CJ_TOKEN") or getpass.getpass("CJ Personal Access Token: ")
    try:
        count = import_profiles(db_path, args.company, token)
        print(f"Synchronized {count} joined CJ advertiser profiles into {db_path}.")
    except HTTPError as error:
        # CJ may include credentials in legacy REST authentication errors.
        # Show a useful diagnostic while ensuring the submitted PAT is never echoed.
        try:
            detail = error.read().decode("utf-8", errors="replace").strip()
        except OSError:
            detail = ""
        if token:
            detail = detail.replace(token, "[REDACTED]")
        detail = " ".join(detail.split())[:1000]
        suffix = f" Response: {detail}" if detail else ""
        parser.exit(1, f"CJ advertiser sync failed (HTTP {error.code}).{suffix}\n")
    except (URLError, ValueError, KeyError, sqlite3.Error, ElementTree.ParseError) as error:
        parser.exit(1, f"CJ advertiser sync failed: {error}\n")


if __name__ == "__main__":
    main()
