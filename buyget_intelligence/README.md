# BuyGet Intelligence

## Run locally

Double-click `start_local.bat` or run `python -B buyget_intelligence/server.py` from the workspace.

- Merchant console: http://127.0.0.1:8870/admin
- Storefront demo: http://127.0.0.1:8870/demo
- Partner catalog: run `rakuten_catalog/start_local.bat` and open http://127.0.0.1:8765/

The demo uses the existing Rakuten database in read-only mode. No network API token is needed for already imported products. Enable analytics in the demo, open the bundle, and save a store item and a partner offer. The collection stays in memory while the page is open. Real affiliate links lead directly to the partner through the original network URL. An affiliate click and a confirmed conversion are separate events.

## Merchant setup

Create a store record with its exact storefront origin, local widget selector and platform. Pick eligible partner catalogs from the list. IDs include the network, such as `rakuten:44432` and `cj:123456`. Old numeric IDs continue to identify Rakuten. Partner API credentials belong to the BuyGet operator. The current local console is operator-only. Hosted merchant accounts and roles are proposed for the next stage.

For a custom storefront, include the installation tag and a product marker:

```html
<div id="buyget-offers" data-buyget-product-id="sku-123"
     data-buyget-product-title="Coffee brewer" data-buyget-checkout-url="/checkout"></div>
<script src="https://buyget.example/sdk.js" data-site="my-store" defer></script>
```

Use stable product IDs. Product JSON-LD with a SKU or productID is the fallback. For an SPA pass `BuyGet.setProduct({id, title, url, checkoutUrl})` on navigation and `BuyGet.setProduct(null)` when leaving product pages. Same-origin product and checkout URLs are supported. An example rule is `{"sku-123":{"title":"Complete your setup","keywords":"coffee","bundle":true}}`.

For WooCommerce, place the `woocommerce` directory under `wp-content/plugins/buyget-intelligence`. Activate the plugin and configure the BuyGet URL and store ID. The classic product template mounts automatically and the shortcode `[buyget_offers]` is available for custom templates. The plugin sends the WooCommerce product ID, title, product URL and native checkout URL.

## Events and deployment

Call `BuyGet.setConsent(true)` through your consent manager and `BuyGet.setConsent(false)` after withdrawal. The SDK announces `buyget:ready`. Call `BuyGet.track("product_added_to_cart", {quantity: 1})` after a successful cart operation, and `BuyGet.track("product_removed_from_cart")` or `BuyGet.track("checkout_started")` at the corresponding steps. Mark supported interactions such as `data-buyget-action="description_opened"` or call `BuyGet.track("product_action", {action: "variant_selected"})`.

Send confirmed orders to `POST /v1/server-events?site=SITE` using the site's private Bearer key. Include version 1, type purchase_completed, event_id, order_id, currency, revenue and items with product_id and quantity. The WooCommerce plugin queues this after payment through Action Scheduler when the merchant's consent integration allows it via `buyget_order_analytics_consent`.

Use `BUYGET_DB`, `BUYGET_CATALOG_DB`, and `BUYGET_ADMIN_TOKEN` for host configuration. The listener binds to loopback. A reverse proxy can forward the public Host with `--public-url https://buyget.example`. Before a public rollout add authenticated merchant accounts with store-scoped roles, rate limits, retention controls, and production-tested integrations. The versioned event contract can be retained when the analytics store moves from SQLite to ClickHouse.
