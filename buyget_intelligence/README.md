# BuyGet Intelligence

## Run locally

Double-click `start_local.bat` or run `python -B buyget_intelligence/server.py` from the workspace.

- Merchant console: http://127.0.0.1:8870/admin
- Storefront demo: http://127.0.0.1:8870/demo
- Partner catalog: run `rakuten_catalog/start_local.bat` and open http://127.0.0.1:8765/
- The WooCommerce pilot uses product ID `26` ([Hoodies](https://demo.basturma.kiev.ua/product/hoodies-landing-demo/)).

The demo uses the existing Rakuten database in read-only mode. No network API token is needed for already imported products. Enable analytics in the demo, open the bundle, and save a store item and a partner offer. The collection stays in the same browser tab after a refresh. An affiliate click and a confirmed conversion are separate events.

## Merchant setup

### CJ Shopping feeds

List an advertiser's available feeds from the repository root:

```powershell
python rakuten_catalog/cj_feed.py --company YOUR_CJ_CID --advertiser 6260179
```

Choose a feed Ad ID from the results and import it into the existing shared catalog:

```powershell
python rakuten_catalog/cj_feed.py --company YOUR_CJ_CID --advertiser 6260179 --feed FEED_AD_ID --pid YOUR_CJ_PID --db rakuten_catalog/data/rakuten_catalog.sqlite3
```

The importer prompts for the CJ Personal Access Token or reads `BUYGET_CJ_TOKEN` from the process environment. In the operator console, open **Partners → Refresh partner data → Shared CJ Shopping feeds**. First sync joined advertisers with the Publisher Company CID and PAT; then choose an advertiser, discover its feeds, and import selected feeds with the intended Publisher PID. The partner catalog shows the source network for each advertiser, and the CJ feed chooser labels each feed as CJ. Repeating an import replaces that feed's snapshot. Imported products enter the shared catalog and become selectable for stores as `cj:<advertiser CID>` after checking approval and destination links in preview. The importer uses offset paging for feeds up to 10,000 records and CJ cursor paging for larger feeds, and keeps the original CJ click URL.

Create a store record with its exact storefront origin, local widget selector and platform. Pick eligible partner catalogs from the list. IDs include the network, such as `rakuten:44432` and `cj:123456`. Old numeric IDs continue to identify Rakuten. Partner API credentials belong to the BuyGet operator.

An operator can issue a single store-scoped merchant key. It is shown once on issue and stored only as a hash. Reissuing replaces the previous key. Merchants use the same console with their key and can view only their store, preview saved rules, edit rule settings and view reporting. Partner approval, origin, preview/live mode and server signing keys remain operator-controlled. Use the product-rule form for standard edits and the advanced JSON editor for batch changes.

Enable a default product rule to show the same recommendation strategy on detected items without an individual rule. Saved product rules take precedence. Without a default rule, offers appear only on explicitly configured items.

The Partners panel shows full feed dates, the last Product Search update and the number of imported creatives. If the catalog worker is installed and the catalog database is writable, an operator can run Partnerships, Product Search or Link Locator with a temporary Rakuten token for BuyGet. The token passes to the worker over standard input for a single refresh. Product Search can cover a subset of a merchant's catalog and refreshes available prices and stock fields for exact matches. Full assortment and merchant-supplied stock status come from Product Catalog snapshots. Neither source is assumed to report units on hand. [Product Search](https://developers.rakutenadvertising.com/guides/product_search) · [Partnerships](https://developers.rakutenadvertising.com/guides/partnerships) · [Link Locator](https://developers.rakutenadvertising.com/guides/link_locator)

For a custom storefront, include the installation tag and a product marker:

```html
<div id="buyget-offers" data-buyget-product-id="sku-123"
     data-buyget-product-title="Coffee brewer" data-buyget-checkout-url="/checkout"></div>
<script src="https://buyget.example/sdk.js" data-site="my-store" defer></script>
```

Use stable product IDs. Product JSON-LD with a SKU or productID is the fallback. For an SPA pass `BuyGet.setProduct({id, title, url, image, price, currency, checkoutUrl})` on navigation and `BuyGet.setProduct(null)` when leaving product pages. In custom markup, provide amount and ISO currency as `data-buyget-product-price` and `data-buyget-product-currency`. Connected products appear after their pages load the widget. An example rule is `{"sku-123":{"title":"Complete your setup","keywords":"coffee","bundle":true}}`.

For WooCommerce, select WooCommerce in Store settings and download the installable plugin ZIP from Connection. Upload and activate it in WordPress and copy the BuyGet server URL and Site ID into Settings → BuyGet Intelligence. The classic product template mounts automatically and the shortcode `[buyget_offers]` is available for custom templates. The plugin sends the WooCommerce product ID, title, product URL and native checkout URL. In Connection, enter the product page path and open the generated test link. The console checks whether the SDK identified the shop's product and found the configured widget container.

## Partner destinations

**Rakuten advertiser links.** BuyGet opens the official Rakuten page in a new tab for manual applications. Include `url` in the sanitized directory for **Store website** and an independently verified `rakuten_site_id` when there is an exact `/sites/{id}/overview` mapping. Without a verified site ID or known offer URL, BuyGet opens advertiser search. A Rakuten merchant ID (MID) is not assumed to be a site ID.

**Shop by occasion** runs locally. BuyGet scans eligible in-stock listings for each store's approved catalogs. A catalog revision or the next five-minute cache window triggers a lazy refresh. Named occasions appear only when the eligible inventory contains matches. The displayed order favors the current store product, diversity of matching merchants, and store-specific saves once there is enough evidence. Editable English themes and matching terms live in `scenarios.py`; new listings can activate existing themes without adding a merchant ID. Turning off the occasion control stops scenario selection on the storefront.

### Rakuten Product Catalog over SFTP

Release archives for BuyGet must include both top-level directories, `buyget_intelligence` and `rakuten_catalog`. The admin refresh worker lives in `rakuten_catalog/server.py`; packaging only the BuyGet app disables **Start refresh** on the server.

Configure an OpenSSH host alias named `rakuten-catalog` for the BuyGet service account, with unattended authentication and Rakuten's verified host key in that account's known hosts. Set `BUYGET_RAKUTEN_SFTP_SID` in the BuyGet service environment. Optional variables are `BUYGET_RAKUTEN_SFTP_HOST` (alias override) and `BUYGET_RAKUTEN_SFTP_DIR` (remote directory, default `.`).

Use **Partners → Refresh Rakuten data → Check and import SFTP feeds** for an on-demand run. For scheduled refreshes, use the same service account and catalog database to run this command via a systemd timer or cron:

```sh
python3 rakuten_catalog/sync_sftp.py --host rakuten-catalog --sid YOUR_SID --db /path/to/rakuten_catalog.sqlite3
```

The sync lists full snapshots for the chosen SID, downloads them to a temporary directory, and imports only newer snapshots by the feed header time. A failed file keeps its previously imported snapshot. Missing remote files do not delete catalogs. Product history records changes observed in accepted snapshots and is visible under each Rakuten partner. It does not infer sales from availability.

In **Store overview**, **Feed health** shows shared catalog snapshots and the last result per SFTP file. Retry one Rakuten advertiser or check all configured feeds. Market and stage filters help find storefronts. Operator pauses apply independently of the merchant's own pause. **Reports** separates browser activity, confirmed store orders, and imported Rakuten figures by currency. **Change history** records changes by operator or store account and starts recording after this version is installed.

### Store-owned Rakuten channels

In **Rakuten Partnerships**, enter the storefront's Rakuten SID and that channel's Bearer token to sync active partners. BuyGet stores the SID and returned partner IDs, and uses the token only for the request. The advertiser directory uses the existing `rakuten_catalog/data/advertisers.csv`; supply this file in the release if it is excluded from Git. Use **Apply** to open the advertiser profile by MID in a new tab. Submit the application and accept the terms in Rakuten.

To enable a private product catalog, provision a fresh SQLite file per store and SID using `rakuten_catalog.server.init_db()` with `RAKUTEN_CATALOG_DB` set to its absolute path and `rakuten_catalog` on the Python module path. Configure a separate OpenSSH alias and schedule `sync_sftp.py` with this file and that store's SID. Store the manifest outside Git and set `BUYGET_RAKUTEN_WORKSPACE_MANIFEST` to its path in the BuyGet service environment:

```json
{"my-store": {"sid": "123456", "database": "/var/lib/buyget/rakuten/my-store-123456.sqlite3"}}
```

Check that the token, SFTP export and approved storefront placement belong to the same channel before provisioning. Use separate database files for each store. The storefront uses the intersection of the last synced active partnerships and the private snapshot list when that catalog is provisioned. Existing store rules and Preview mode still apply.

The operator explicitly approves settling a live storefront on either source. A store can switch while in Preview. After selecting its own source, BuyGet pins the SID and suppresses partner offers if the private catalog is unavailable or the synced SID changes. Select Shared explicitly to return to the BuyGet catalog.

In **Analytics → Rakuten transactions and commission**, use the connected SID's Signature Orders report. Export the Transaction ID column, normalize the CSV headers to `transaction_id,date,mid,sku,currency,sales,commission`, and use ISO dates and signed amounts. Import in batches under 64 KiB per request. Transaction IDs are scoped by store and SID and repeat imports replace matching rows. Figures stay separate by currency. The report describes channel activity and reported commission, not payout or storefront attribution for shared BuyGet links. The dashboard's partner clicks and store-confirmed orders are separate measurements.

The retailer button opens a normal browser tab at `/v1/go` on the BuyGet domain. The service looks up the current item in an approved catalog for that store and returns a temporary redirect with the original Rakuten product tracking URL unchanged. The route accepts catalog item IDs and ignores user-provided destinations. Preview and paused stores cannot redirect. CJ requires a publisher property and an authenticated import before enabling its own destinations.

For the BuyGet site, use the registered domain at `https://basturma.kiev.ua/buyget/`. Confirm the channel and advertiser placement permissions for WooCommerce subdomains or customer storefronts before enabling live retailer buttons there. Keep the external retailer checkout in a top-level tab. Use Rakuten reporting to validate the click and any conversion attribution separately. [Rakuten marketing channel and website tracking](https://pubhelp.rakutenadvertising.com/hc/en-us/articles/10973855060749-Track-Link-Performance-on-Websites) · [Rakuten link test](https://pubhelp.rakutenadvertising.com/hc/en-us/articles/4402564419085-Test-Affiliate-Links)

Analytics is enabled by default and managed in Store settings and Connected products. The Connected products list records product metadata independently of visitor analytics. The WooCommerce hooks report successful add, remove and quantity-change operations. The checkout route records entry separately. Starting checkout, clicking through from a saved collection and completing payment are distinct events.

## Catalog scenarios and Giftcards

The general recommendation mode rotates across enabled catalogs. Up to twelve cards are delivered as three slides of four. The fourteen deterministic scenarios match against the current feeds using merchant-specific search terms. Some intentionally combine multiple catalogs, including Cozy Night In and New Home. Narrow scenarios display their actual matching assortment. Listing images are loaded from the source image URLs over HTTPS. When the browser cannot load one, the SDK can use the bounded fallback cache for supported catalog hosts. A store can disable affiliate destinations while leaving catalog previews enabled.

Giftcards.com US (MID 44432) and Giftcards CA (MID 54021) are separate marketplaces. In the imported snapshots there are 7,378 US rows and 1,744 Canadian rows, with no populated discount or sale-price fields. Rows can represent different retailer brands, currencies, editions, languages and denominations. Card groups normalize display suffixes within a market and keep each denomination tied to its own exact feed record and URL.

The card's redemption scope and a promotion's purchase eligibility are separate. Retail Therapy Choice in the US feed names Gap, Macy's, Nordstrom, Panera Bread, The Cheesecake Factory, Ulta Beauty and Wayfair. The official card page supports that list. One4all Ultimate Holiday has a different card record and the short feed description refers to a participating-brand list without enumerating it. The widget displays named retailers only when supplied for that card and shows the exact description or a prompt to check terms for other cards. [Retail Therapy card terms](https://wakefern.giftcards.com/product/oneall-retail-therapy-gift-card) · [Multi-brand cards](https://www.giftcards.com/multistore-gift-cards)

To publish an offer after verifying it, preview a saved rule in the operator console and select its exact Giftcards variant. Record the consumer-facing label, optional code, start/end, monetary or quantity restrictions and official source. It appears only on that variant within the recorded dates and can be ended from the operator console. The base price, network link and network commission rate are kept separate from promotions. The operator can pull the first page of candidates from the [Rakuten Coupon Feed API](https://developers.rakutenadvertising.com/guides/coupon/reference) with a temporary publisher token. Reading candidates does not store the token or publish any campaign. Confirm the eligible brand, denomination, country and affiliate eligibility before saving.

## Events and deployment

The SDK announces `buyget:ready`. Call `BuyGet.track("product_added_to_cart", {quantity: 1})` after a successful cart operation, and `BuyGet.track("product_removed_from_cart")` or `BuyGet.track("checkout_started")` at the corresponding steps. Mark supported interactions such as `data-buyget-action="description_opened"` or call `BuyGet.track("product_action", {action: "variant_selected"})`.

Send confirmed orders to `POST /v1/server-events?site=SITE` using the site's private Bearer key. Include version 1, type purchase_completed, event_id, order_id, currency, revenue and items with product_id and quantity. The WooCommerce plugin queues this after payment through Action Scheduler when the merchant's consent integration allows it via `buyget_order_analytics_consent`.

Use `BUYGET_DB`, `BUYGET_CATALOG_DB`, and `BUYGET_ADMIN_TOKEN` for host configuration. The listener binds to loopback. A reverse proxy can forward the public Host with `--public-url https://buyget.example`. Before a wider rollout add account recovery, rate limits, retention controls, and production-tested integrations. The versioned event contract can be retained when the analytics store moves from SQLite to ClickHouse.
