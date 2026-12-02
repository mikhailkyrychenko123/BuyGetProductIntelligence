"""Read-only Giftcards campaign candidates from the Rakuten Coupon Feed."""

import http.client
import re
from contextlib import closing
from urllib.parse import urlencode
from xml.etree import ElementTree


SUPPORTED_MIDS = {"44432", "54021"}


def candidate_rows(payload, advertiser_id):
    if b"<!DOCTYPE" in payload.upper():
        raise ValueError("Unexpected document type in the coupon feed")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as error:
        raise ValueError("Rakuten returned an unreadable coupon feed") from error
    if root.tag != "couponfeed" or root.find("errorstring") is not None:
        raise ValueError("Rakuten did not grant access to this coupon feed")
    rows = []
    seen = set()
    for link in root.findall("link"):
        if (link.findtext("advertiserid") or "").strip() != advertiser_id:
            continue
        item = {
            "description": (link.findtext("offerdescription") or "").strip()[:700],
            "code": (link.findtext("couponcode") or "").strip()[:50],
            "restrictions": (link.findtext("couponrestriction") or "").strip()[:700],
            "starts_at": (link.findtext("offerstartdate") or "").strip()[:30],
            "ends_at": (link.findtext("offerenddate") or "").strip()[:30],
        }
        identity = tuple(item.values())
        if item["description"] and identity not in seen:
            seen.add(identity)
            rows.append(item)
    try:
        pages = int(root.findtext("TotalPages") or 0)
    except ValueError:
        pages = 0
    return {"candidates": rows, "more_pages": pages > 1}


def giftcard_coupon_candidates(advertiser_id, token):
    if advertiser_id not in SUPPORTED_MIDS:
        raise ValueError("Choose Giftcards US or Giftcards Canada")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{10,8192}", token):
        raise ValueError("Enter a Rakuten publisher Bearer token")
    query = urlencode({"mid": advertiser_id, "resultsperpage": 50, "pagenumber": 1})
    try:
        with closing(http.client.HTTPSConnection("api.linksynergy.com", timeout=8)) as conn:
            conn.request("GET", "/coupon/1.0?" + query, headers={
                "Authorization": "Bearer " + token, "Accept": "application/xml",
            })
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"Rakuten returned HTTP {response.status} for this publisher account")
            payload = response.read(2 * 1024 * 1024 + 1)
    except (OSError, http.client.HTTPException) as error:
        raise ValueError("Rakuten Coupon Feed is currently unreachable") from error
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("Rakuten returned an unexpectedly large coupon feed")
    return candidate_rows(payload, advertiser_id)
