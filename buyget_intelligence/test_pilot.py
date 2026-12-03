"""Regression tests for the public and authenticated pilot boundaries."""

import json
import csv
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import server
import partner_refresh
from rakuten_promotions import candidate_rows
from rakuten_catalog.catalog import import_text_feed, init_catalog
from scenarios import gift_group, redemption_details


class CatalogTests(unittest.TestCase):
    def test_full_feed_prices_and_newer_api_values_preserve_the_tracking_link(self):
        folder = server.ROOT / f".env.test-feed-{uuid4().hex}"
        folder.mkdir()
        self.addCleanup(folder.rmdir)
        path = folder / "123_456_mp.txt"
        self.addCleanup(path.unlink, missing_ok=True)
        url = "https://click.linksynergy.com/link?id=fixture&offerid=123.1&murl=https%3A%2F%2Fretailer.example"
        row = [""] * 38
        for index, value in {0: "111", 1: "Fixture item", 2: "SKU-111", 5: url, 12: "19,99",
                             13: "25.00", 22: "in-stock", 25: "USD"}.items():
            row[index] = value

        def write_snapshot(timestamp):
            with path.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream, delimiter="|").writerows((["HDR", "123", "456", timestamp], row, ["TRL", 1]))

        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("""CREATE TABLE products(
                mid TEXT, sku TEXT, updated_at TEXT, linkid TEXT, productname TEXT, category_primary TEXT,
                linkurl TEXT, imageurl TEXT, saleprice_value TEXT, price_value TEXT, saleprice_currency TEXT,
                price_currency TEXT, raw_json TEXT
            )""")
            init_catalog(db)
            write_snapshot("12/02/2026 00:00:00")
            with db:
                self.assertEqual(import_text_feed(db, path), ("123", 1))
            query = "SELECT price, currency, availability, affiliate_url FROM storefront"
            self.assertEqual(db.execute(query).fetchone(), ("19.99", "USD", "in-stock", url))
            write_snapshot("12/01/2026 00:00:00")
            with self.assertRaisesRegex(ValueError, "newer"):
                with db:
                    import_text_feed(db, path)
            self.assertEqual(db.execute(query).fetchone(), ("19.99", "USD", "in-stock", url))
            db.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "123", "SKU-111", "2026-12-02T01:00:00+00:00", "link", "Fixture item", "", "", "",
                "17.50", "22.00", "", "USD", '{"availability":"out-of-stock"}',
            ))
            self.assertEqual(db.execute(query).fetchone(), ("17.50", "USD", "out-of-stock", url))

    def test_affiliate_tracking_url_stays_byte_for_byte(self):
        url = "https://click.linksynergy.com/link?id=fixture&offerid=1&type=15&murl=https%3A%2F%2Fretailer.example%2Fp%3Fx%3D1%26y%3D2"
        self.assertEqual(server.tracking_url("rakuten", url), url)
        self.assertEqual(server.tracking_url("cj", url), "")
        for bad in (url.replace("click.linksynergy.com", "click.linksynergy.com.attacker.example"),
                    url + "&id=other", url + "#extra", url + "\r\nLocation: https://elsewhere.example"):
            self.assertEqual(server.tracking_url("rakuten", bad), "")

    def test_card_names_and_redemption_scope(self):
        self.assertEqual(gift_group("1800Flowers. com eGift Card"), "1800Flowers.com")
        self.assertEqual(gift_group("Retail Therapy Choice eGift Card - Giftcards. com"), "Retail Therapy Choice")
        details = redemption_details(
            "United States", "Retail Therapy Choice", "One4all", "Use at one or more of these brands: Gap, Macy's, Hotels.com."
        )
        self.assertEqual(details["retailers"], ["Gap", "Macy's", "Hotels.com"])
        self.assertTrue(details["terms_url"])
        self.assertEqual(redemption_details("Canada", "Retail Therapy Choice", "", "")["terms_url"], "")

    def test_coupon_reader_filters_market_and_deduplicates(self):
        coupon = b"<link><advertiserid>44432</advertiserid><offerdescription>Example</offerdescription><couponcode>CODE</couponcode></link>"
        other = b"<link><advertiserid>54021</advertiserid><offerdescription>Canada</offerdescription></link>"
        result = candidate_rows(b"<couponfeed><TotalPages>2</TotalPages>" + coupon + coupon + other + b"</couponfeed>", "44432")
        self.assertTrue(result["more_pages"])
        self.assertEqual([item["code"] for item in result["candidates"]], ["CODE"])
        with self.assertRaises(ValueError):
            candidate_rows(b"<couponfeed><errorstring>Denied</errorstring></couponfeed>", "44432")

    def test_partner_refresh_uses_standard_input_and_public_status(self):
        refresh = partner_refresh.PartnerRefresh(server.CATALOG)
        refresh.state = {"status": "running", "action": "products", "mid": "44432"}
        child = SimpleNamespace(stdout='{"count": 24, "pages": 1, "complete": true}')
        with patch.object(partner_refresh.subprocess, "run", return_value=child) as launch:
            refresh.run("products", "44432", "secret-fixture")
        args, options = launch.call_args
        self.assertNotIn("secret-fixture", args[0])
        self.assertEqual(json.loads(options["input"])["token"], "secret-fixture")
        self.assertNotIn("BUYGET_ADMIN_TOKEN", options["env"])
        self.assertEqual(refresh.status()["count"], 24)
        self.assertNotIn("secret-fixture", json.dumps(refresh.status()))


class PilotAccessTests(unittest.TestCase):
    def setUp(self):
        db_path = server.ROOT / f".env.test-{uuid4().hex}.sqlite3"
        self.addCleanup(db_path.unlink, missing_ok=True)
        self.enterContext(patch.object(server, "connect", lambda: open_db(db_path)))
        self.enterContext(patch.object(server, "ADMIN_TOKEN", "operator-fixture"))
        self.http = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), server.Handler))
        self.http.daemon_threads = False
        self.http.base = f"http://127.0.0.1:{self.http.server_port}"
        self.http.prefix = "/buyget"
        server.initialize(self.http.base)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.http.shutdown)
        self.operator = "operator-fixture"

    def request(self, path, key="", body=None, origin=None):
        headers = {}
        if key:
            headers["Authorization"] = "Bearer " + key
        if body is not None:
            headers["Content-Type"] = "application/json"
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(self.http.base + self.http.prefix + path,
                                     None if body is None else json.dumps(body).encode(), headers)
        try:
            result = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as error:
            result = error
        with result:
            return result.status, json.load(result)

    def merchant_key(self):
        status, response = self.request("/admin/merchant-key", self.operator, {"site_id": "local-demo"})
        self.assertEqual(status, 200)
        return response["merchant_key"]

    def test_self_service_rakuten_path_and_source_isolation(self):
        origin = "https://pilot-store.example"
        status, registered = self.request("/register", body={"origin": origin, "platform": "custom"}, origin=self.http.base)
        self.assertEqual(status, 201)
        site, key = registered["site_id"], registered["merchant_key"]
        query = f"?site={site}"
        settings = self.request("/admin/sites", key)[1][0]
        self.assertTrue(settings["preview"] and settings["analytics_enabled"] and settings["default_rule"])
        self.assertIn("rakuten:44432", settings["merchants"])
        _, issued = self.request("/admin/connection" + query, key, {"product_path": "/product/example"})
        challenge = parse_qs(urlsplit(issued["url"]).query)["buyget_check"][0]
        self.assertEqual(self.request("/v1/connection" + query, origin=origin, body={
            "challenge": challenge, "mount_found": True, "product_detected": True, "product_id": "sku-123",
        })[0], 200)
        workspace = "/admin/rakuten-workspace" + query
        relationships = {"complete": True, "records": {
            "44432": {"name": "Giftcards.com", "status": "active"},
            "44433": {"name": "Awaiting approval", "status": "pending"},
        }}
        with patch.object(server, "read_rakuten_partners", return_value=relationships):
            self.assertEqual(self.request(workspace, key, {"action": "sync", "sid": "12345", "token": "fixture"},
                                          origin=self.http.base)[0], 200)
        self.assertEqual(self.request(workspace, key, {"action": "queue", "mids": ["44433"], "state": "queued"},
                                      origin=self.http.base)[0], 200)
        self.assertEqual(self.request(workspace, key)[1]["queued"], {"44433": "queued"})
        self.assertEqual(self.request(workspace, key)[1]["partners"]["44433"]["status"], "pending")
        switch = {"action": "source", "source": "own"}
        self.assertEqual(self.request(workspace, key, switch, origin=self.http.base)[0], 400)
        private = server.ROOT / "fixture-private-catalog.sqlite3"
        with patch.object(server, "private_catalog", return_value=private), patch.object(server, "feed_dates", return_value={"44433": "2026-12-03"}):
            self.assertEqual(self.request(workspace, key, switch, origin=self.http.base)[0], 400)
        with patch.object(server, "private_catalog", return_value=private), patch.object(server, "feed_dates", return_value={"44432": "2026-12-03"}):
            self.assertEqual(self.request(workspace, key, switch, origin=self.http.base)[0], 200)
        self.assertEqual(self.request(workspace, key)[1]["offer_source"], "own")
        with patch.object(server, "private_catalog", return_value=None):
            status, offers = self.request("/v1/offers" + query + "&product=sku-123", origin=origin)
            self.assertEqual((status, offers["offers"]), (200, []))
        self.assertEqual(self.request(workspace, key, {"action": "source", "source": "shared"}, origin=self.http.base)[0], 200)
        report = "/admin/rakuten-report" + query
        csv = ("transaction_id,date,mid,sku,currency,sales,commission\n"
               f"id-1,{datetime.now(timezone.utc).date()},44432,sku-123,USD,10,0.8\n"
               f"id-2,{datetime.now(timezone.utc).date()},44432,sku-123,USD,-2,-0.1")
        for _ in range(2):
            self.assertEqual(self.request(report, key, {"sid": "12345", "csv": csv}, origin=self.http.base)[0], 200)
        self.assertEqual(self.request(report, key)[1]["totals"],
                         [{"currency": "USD", "transactions": 2, "sales": 8.0, "commission": 0.7}])

    def test_landing_store_mode_deletion_and_event_pages(self):
        for path, fragment in (("/", b'public-landing'), ("/admin", b'<body class="console">'),
                               ("/landing-hero.webp", b'WEBP')):
            with urllib.request.urlopen(self.http.base + self.http.prefix + path, timeout=5) as response:
                self.assertIn(fragment, response.read())

        origin = "https://new-shop.example"
        console = self.http.base
        status, registered = self.request("/register", body={"origin": origin, "platform": "custom"}, origin=console)
        self.assertEqual(status, 201)
        site, key = registered["site_id"], registered["merchant_key"]
        query = f"?site={site}"
        mode = "/admin/store-mode" + query
        deletion = "/admin/delete-store" + query
        self.assertEqual(self.request(mode, self.operator, {"preview": False}, origin=console)[0], 400)
        self.assertEqual(self.request(mode, key, {"preview": False}, origin=console)[0], 403)

        _, issued = self.request("/admin/connection" + query, key, {"product_path": "/product/example"})
        challenge = parse_qs(urlsplit(issued["url"]).query)["buyget_check"][0]
        self.assertEqual(self.request("/v1/connection" + query, origin=origin, body={
            "challenge": challenge, "mount_found": True, "product_detected": True, "product_id": "test",
        })[0], 200)
        self.assertEqual(self.request(mode, self.operator, {"preview": False}, origin=console), (200, {"preview": False}))
        self.assertEqual(self.request(mode, self.operator, {"preview": True}, origin=console), (200, {"preview": True}))

        received = int(datetime.now(timezone.utc).timestamp())
        with closing(server.connect()) as db, db:
            db.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                (site, str(i), "product_viewed", "session", f"product-{i}", received, "browser", "{}")
                for i in range(17)
            ])
        log = "/admin/analytics-events" + query
        _, first = self.request(log, key)
        _, second = self.request(log + f"&page=2&snapshot={first['snapshot']}", key)
        self.assertEqual((len(first["rows"]), len(second["rows"]), second["total"]), (15, 2, 17))
        self.assertEqual(second["rows"][0]["product_id"], "product-1")
        self.assertEqual(self.request(deletion, key, {"confirmation": site}, origin=console)[0], 403)
        self.assertEqual(self.request(deletion, self.operator, {"confirmation": "wrong"}, origin=console)[0], 400)
        self.assertEqual(self.request(deletion, self.operator, {"confirmation": site}, origin=console)[0], 200)
        self.assertEqual(self.request("/admin/profile", key)[0], 403)
        self.assertEqual(self.request(log, self.operator)[1]["total"], 0)
        self.assertEqual(self.request("/admin/delete-store?site=local-demo", self.operator,
                                      {"confirmation": "local-demo"}, origin=console)[0], 400)

    def test_merchant_scope_preserves_operator_controls(self):
        key = self.merchant_key()
        self.assertEqual(self.request("/admin/overview", key)[0], 403)
        self.assertEqual(self.request("/admin/partner-items?network=rakuten&mid=44432", key)[0], 403)
        self.assertEqual(self.request("/admin/partner-items?network=rakuten&mid=44432&kind=invalid", self.operator)[0], 400)
        self.assertEqual(self.request("/admin/analytics?site=another-site", key)[0], 403)
        self.assertEqual(self.request("/admin/gift-promotion-candidates", key, {})[0], 403)
        self.assertEqual(self.request("/admin/partner-refresh", key)[0], 403)
        self.assertEqual(self.request("/admin/partner-refresh", key, {"action": "products", "mid": "44432"})[0], 403)
        status, _ = self.request("/admin/sites", key, {"site_id": "local-demo", "preview": False, "enabled": False,
                                                       "merchants": ["cj:1"], "merchant_paused": True})
        self.assertEqual(status, 200)
        _, sites = self.request("/admin/sites", key)
        self.assertTrue(sites[0]["enabled"])
        self.assertTrue(sites[0]["preview"])
        self.assertNotIn("cj:1", sites[0]["merchants"])
        self.assertFalse(self.request("/v1/config?site=local-demo")[1]["enabled"])
        self.merchant_key()
        self.assertEqual(self.request("/admin/profile", key)[0], 403)

    def test_partner_refresh_rejects_invalid_token_and_overlapping_job(self):
        path = "/admin/partner-refresh"
        self.assertEqual(self.request(path, self.operator)[0], 200)
        self.assertEqual(self.request(path, self.operator, {"action": "products", "mid": "44432"})[0], 400)
        with patch.object(server.PARTNER_REFRESH, "start", return_value=False):
            self.assertEqual(self.request(path, self.operator, {"action": "products", "mid": "44432",
                                                               "token": "fixture-value"})[0], 409)

    def test_connection_check_requires_origin_and_is_single_use(self):
        key = self.merchant_key()
        path = "/admin/connection?site=local-demo"
        self.assertEqual(self.request(path, key, {"product_path": "//wrong.example/"})[0], 400)
        _, issued = self.request(path, key, {"product_path": "/buyget/demo?q=old"})
        target = urlsplit(issued["url"])
        self.assertEqual(target.port, self.http.server_port)
        params = parse_qs(target.query)
        self.assertEqual(params["q"], ["old"])
        body = {"challenge": params["buyget_check"][0], "mount_found": True, "product_detected": True,
                "product_id": "demo-gift"}
        probe = "/v1/connection?site=local-demo"
        self.assertEqual(self.request(probe, body=body, origin="https://wrong.example")[0], 403)
        self.assertEqual(self.request(probe, body=body, origin=self.http.base)[0], 200)
        self.assertEqual(self.request(probe, body=body, origin=self.http.base)[0], 404)
        self.assertEqual(self.request(path, key)[1]["product_id"], "demo-gift")
        self.assertTrue(self.request("/admin/overview", self.operator)[1][0]["widget_verified"])

    def test_browser_events_require_origin_and_deduplicate(self):
        payload = {"version": 1, "event_id": "evt-one", "type": "scenario_selected",
                   "session_id": "session-one", "product_id": "product", "scenario": "movie-night"}
        path = "/v1/events?site=local-demo"
        self.assertEqual(self.request(path, body=payload)[0], 403)
        self.assertTrue(self.request(path, body=payload, origin=self.http.base)[1]["accepted"])
        self.assertFalse(self.request(path, body=payload, origin=self.http.base)[1]["accepted"])
        data = self.request("/admin/analytics?site=local-demo&days=7", self.operator)[1]
        self.assertEqual(data["scenarios"][0]["selections"], 1)

    def test_product_pairs_keep_sessions_and_confirmed_orders_separate(self):
        _, [store] = self.request("/admin/sites", self.operator)
        server_key = "fixture-test-key-for-paid-events-0000"
        self.assertEqual(self.request("/admin/sites", self.operator, {**store, "server_key": server_key})[0], 200)
        stage = "/v1/events?site=local-demo"
        for number, product in enumerate(("alpha", "alpha", "beta")):
            body = {"version": 1, "event_id": f"view-{number}", "type": "product_viewed",
                    "session_id": "session-pair", "product_id": product}
            self.assertEqual(self.request(stage, body=body, origin=self.http.base)[0], 200)
        body = {"version": 1, "event_id": "order-a", "type": "purchase_completed",
                "order_id": "one", "currency": "USD", "revenue": "10.99",
                "items": [{"product_id": sku, "quantity": 1} for sku in ("alpha", "gamma", "gamma")]}
        self.assertEqual(self.request("/v1/server-events?site=local-demo", server_key, body)[0], 200)
        result = self.request("/admin/analytics?site=local-demo&days=7", self.operator)[1]
        self.assertEqual(result["relationships"], [
            {"stage": "product_viewed", "first_product": "alpha", "second_product": "beta", "samples": 1},
            {"stage": "purchase_completed", "first_product": "alpha", "second_product": "gamma", "samples": 1},
        ])
        units = {product["product_id"]: (product["orders"], product["units"]) for product in result["products"]}
        self.assertEqual(units, {"alpha": (1, 1), "beta": (0, 0), "gamma": (1, 2)})


def open_db(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    return db


if __name__ == "__main__":
    unittest.main()
