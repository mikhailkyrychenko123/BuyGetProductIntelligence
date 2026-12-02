<?php
/**
 * Plugin Name: BuyGet Intelligence
 * Description: Connect WooCommerce product pages to the BuyGet storefront SDK.
 * Version: 0.2.0
 * Requires Plugins: woocommerce
 */

defined( 'ABSPATH' ) || exit;

add_action( 'admin_init', 'buyget_register_settings' );
function buyget_register_settings() {
	register_setting( 'buyget_connection', 'buyget_endpoint', array( 'sanitize_callback' => 'esc_url_raw' ) );
	register_setting( 'buyget_connection', 'buyget_site_id', array( 'sanitize_callback' => 'sanitize_text_field' ) );
	register_setting( 'buyget_connection', 'buyget_server_key', array( 'sanitize_callback' => 'buyget_sanitize_server_key' ) );
	register_setting( 'buyget_connection', 'buyget_pilot_consent', array( 'sanitize_callback' => 'rest_sanitize_boolean' ) );
}

function buyget_sanitize_server_key( $value ) {
	if ( '' === $value ) {
		return get_option( 'buyget_server_key', '' );
	}
	if ( preg_match( '/^[A-Za-z0-9_.~-]{32,256}$/D', $value ) ) {
		return $value;
	}
	add_settings_error( 'buyget_server_key', 'buyget_invalid_key', 'Enter a valid server event key.' );
	return get_option( 'buyget_server_key', '' );
}

add_action( 'admin_menu', 'buyget_settings_menu' );
function buyget_settings_menu() {
	add_options_page( 'BuyGet Intelligence', 'BuyGet Intelligence', 'manage_options', 'buyget-intelligence', 'buyget_settings_page' );
}

function buyget_settings_page() {
	if ( ! current_user_can( 'manage_options' ) ) {
		return;
	}
	$endpoint = untrailingslashit( get_option( 'buyget_endpoint', '' ) );
	?>
	<div class="wrap">
		<h1>BuyGet Intelligence</h1>
		<?php if ( $endpoint ) : ?>
			<p><a class="button" href="<?php echo esc_url( $endpoint . '/admin' ); ?>" target="_blank" rel="noopener noreferrer">Open BuyGet console</a></p>
		<?php else : ?>
			<p>Copy the BuyGet server URL and Site ID from your store’s Connection panel.</p>
		<?php endif; ?>
		<form method="post" action="options.php">
			<?php settings_fields( 'buyget_connection' ); ?>
			<table class="form-table">
				<tr><th><label for="buyget_endpoint">BuyGet server URL</label></th>
					<td><input id="buyget_endpoint" name="buyget_endpoint" type="url" class="regular-text" value="<?php echo esc_attr( get_option( 'buyget_endpoint' ) ); ?>"></td></tr>
				<tr><th><label for="buyget_site_id">Site ID</label></th>
					<td><input id="buyget_site_id" name="buyget_site_id" class="regular-text" value="<?php echo esc_attr( get_option( 'buyget_site_id' ) ); ?>"></td></tr>
				<tr><th><label for="buyget_server_key">Server event key</label></th>
					<td><input id="buyget_server_key" name="buyget_server_key" type="password" autocomplete="new-password" class="regular-text"></td></tr>
				<tr><th>Pilot analytics</th><td>
					<input type="hidden" name="buyget_pilot_consent" value="0">
					<label><input type="checkbox" name="buyget_pilot_consent" value="1" <?php checked( get_option( 'buyget_pilot_consent' ) ); ?>> Show an opt-in checkbox on test product pages</label>
				</td></tr>
			</table>
			<?php submit_button(); ?>
		</form>
		<p>Use the <code>[buyget_offers]</code> shortcode for a custom product template.</p>
	</div>
	<?php
}

add_action( 'woocommerce_single_product_summary', 'buyget_render_mount', 35 );
function buyget_render_mount() {
	echo buyget_product_mount(); // phpcs:ignore WordPress.Security.EscapeOutput.OutputNotEscaped -- Escaped by the renderer.
}

add_shortcode( 'buyget_offers', 'buyget_product_mount' );
function buyget_product_mount() {
	static $rendered = false;
	if ( $rendered || ! function_exists( 'is_product' ) || ! is_product() ) {
		return '';
	}
	$product = wc_get_product( get_queried_object_id() );
	if ( ! $product || ! get_option( 'buyget_endpoint' ) || ! get_option( 'buyget_site_id' ) ) {
		return '';
	}
	$rendered = true;
	$image = $product->get_image_id() ? wp_get_attachment_image_url( $product->get_image_id(), 'woocommerce_thumbnail' ) : '';
	$mount = sprintf( '<div id="buyget-offers" data-buyget-product-id="%s" data-buyget-product-title="%s" data-buyget-product-url="%s" data-buyget-checkout-url="%s" data-buyget-product-image="%s"></div>',
		esc_attr( $product->get_id() ), esc_attr( $product->get_name() ), esc_url( $product->get_permalink() ), esc_url( wc_get_checkout_url() ), esc_url( $image ) );
	if ( get_option( 'buyget_pilot_consent' ) ) {
		$mount = '<label><input type="checkbox" data-buyget-analytics-consent> Allow BuyGet pilot analytics</label>' . $mount;
	}
	return $mount;
}

add_action( 'wp_enqueue_scripts', 'buyget_enqueue_sdk' );
function buyget_enqueue_sdk() {
	if ( ! class_exists( 'WooCommerce' ) ) {
		return;
	}
	$endpoint = untrailingslashit( get_option( 'buyget_endpoint', '' ) );
	$site = get_option( 'buyget_site_id', '' );
	if ( ! $endpoint || ! preg_match( '/^[A-Za-z0-9_.:@-]{1,160}$/D', $site ) ) {
		return;
	}
	wp_enqueue_script( 'buyget-intelligence', $endpoint . '/sdk.js', array(), null, true );
}

add_filter( 'wp_script_attributes', 'buyget_sdk_attributes' );
function buyget_sdk_attributes( $attributes ) {
	if ( isset( $attributes['id'] ) && 'buyget-intelligence-js' === $attributes['id'] ) {
		$attributes['data-site'] = get_option( 'buyget_site_id', '' );
		$attributes['data-buyget-cart-events'] = WC_AJAX::get_endpoint( 'buyget_cart_events' );
		if ( get_option( 'buyget_pilot_consent' ) ) {
			$attributes['data-buyget-pilot-consent'] = '1';
		}
		if ( is_checkout() && ! is_order_received_page() ) {
			$attributes['data-buyget-checkout'] = '1';
		}
		$attributes['defer'] = true;
	}
	return $attributes;
}

function buyget_session_cookie() {
	$value = isset( $_COOKIE['buyget_cart_analytics'] ) ? sanitize_text_field( wp_unslash( $_COOKIE['buyget_cart_analytics'] ) ) : '';
	return preg_match( '/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/D', $value ) ? $value : '';
}

function buyget_store_cart_event( $type, $product_id, $quantity ) {
	if ( ! function_exists( 'WC' ) || ! WC()->session || ! buyget_session_cookie() || ! $product_id || $quantity < 1 ) {
		return;
	}
	$events = (array) WC()->session->get( 'buyget_cart_events', array() );
	$events[] = array(
		'event_id' => wp_generate_uuid4(), 'type' => $type, 'product_id' => (string) $product_id,
		'quantity' => (int) $quantity, 'session_id' => buyget_session_cookie(),
	);
	WC()->session->set( 'buyget_cart_events', array_slice( $events, -25 ) );
}

add_action( 'woocommerce_add_to_cart', 'buyget_woocommerce_added', 10, 3 );
function buyget_woocommerce_added( $cart_item_key, $product_id, $quantity ) {
	buyget_store_cart_event( 'product_added_to_cart', $product_id, $quantity );
}

add_action( 'woocommerce_cart_item_removed', 'buyget_woocommerce_removed', 10, 2 );
function buyget_woocommerce_removed( $cart_item_key, $cart ) {
	$item = $cart->get_removed_cart_contents()[ $cart_item_key ] ?? array();
	buyget_store_cart_event( 'product_removed_from_cart', $item['product_id'] ?? 0, $item['quantity'] ?? 0 );
}

add_action( 'woocommerce_after_cart_item_quantity_update', 'buyget_woocommerce_quantity', 10, 4 );
function buyget_woocommerce_quantity( $cart_item_key, $quantity, $previous, $cart ) {
	if ( $quantity === $previous ) {
		return;
	}
	$item = $cart->get_cart_item( $cart_item_key );
	buyget_store_cart_event( 'cart_quantity_changed', $item['product_id'] ?? 0, $quantity );
}

add_action( 'wc_ajax_buyget_cart_events', 'buyget_pop_cart_events' );
function buyget_pop_cart_events() {
	if ( 'POST' !== ( $_SERVER['REQUEST_METHOD'] ?? '' ) || '1' !== ( $_SERVER['HTTP_X_BUYGET_EVENTS'] ?? '' ) ) {
		wp_send_json_error( null, 403 );
	}
	$session_id = buyget_session_cookie();
	if ( ! $session_id || ! WC()->session ) {
		wp_send_json_success( array() );
	}
	$events = (array) WC()->session->get( 'buyget_cart_events', array() );
	$body = json_decode( file_get_contents( 'php://input', false, null, 0, 8192 ), true );
	$ack = is_array( $body['ack'] ?? null ) ? array_slice( array_filter( $body['ack'], 'is_string' ), 0, 25 ) : array();
	if ( $ack ) {
		$events = array_values( array_filter( $events, static function ( $event ) use ( $session_id, $ack ) {
			return ( $event['session_id'] ?? '' ) !== $session_id || ! in_array( $event['event_id'] ?? '', $ack, true );
		} ) );
		WC()->session->set( 'buyget_cart_events', $events );
	}
	$events = array_values( array_filter( $events, static function ( $event ) use ( $session_id ) {
		return ( $event['session_id'] ?? '' ) === $session_id;
	} ) );
	wp_send_json_success( $events );
}

add_action( 'woocommerce_checkout_create_order', 'buyget_record_order_consent' );
add_action( 'woocommerce_store_api_checkout_update_order_meta', 'buyget_record_order_consent' );
function buyget_record_order_consent( $order ) {
	if ( true === apply_filters( 'buyget_order_analytics_consent', (bool) buyget_session_cookie(), $order ) ) {
		$order->update_meta_data( '_buyget_analytics_consent', 'yes' );
		$order->update_meta_data( '_buyget_analytics_session', buyget_session_cookie() );
	} else {
		$order->delete_meta_data( '_buyget_analytics_consent' );
		$order->delete_meta_data( '_buyget_analytics_session' );
	}
}

add_action( 'woocommerce_payment_complete', 'buyget_queue_purchase' );
function buyget_queue_purchase( $order_id ) {
	if ( ! function_exists( 'as_enqueue_async_action' ) || ! get_option( 'buyget_server_key' ) ) {
		return;
	}
	$order = wc_get_order( $order_id );
	if ( $order && 'yes' === $order->get_meta( '_buyget_analytics_consent' ) ) {
		as_enqueue_async_action( 'buyget_deliver_purchase', array( (int) $order_id, 0 ), 'buyget', true );
	}
}

add_action( 'buyget_deliver_purchase', 'buyget_deliver_purchase', 10, 2 );
function buyget_deliver_purchase( $order_id, $attempt ) {
	$key = get_option( 'buyget_server_key', '' );
	$site = get_option( 'buyget_site_id', '' );
	$endpoint = untrailingslashit( get_option( 'buyget_endpoint', '' ) );
	$order = wc_get_order( $order_id );
	if ( ! $key || ! $site || ! $endpoint || ! $order || ! $order->get_date_paid() || 'yes' !== $order->get_meta( '_buyget_analytics_consent' ) ) {
		return;
	}
	$items = array();
	foreach ( $order->get_items() as $item ) {
		$items[] = array( 'product_id' => (string) $item->get_product_id(), 'quantity' => (int) $item->get_quantity() );
	}
	$response = wp_remote_post(
		add_query_arg( 'site', $site, $endpoint . '/v1/server-events' ),
		array(
			'timeout' => 8,
			'redirection' => 0,
			'headers' => array( 'Content-Type' => 'application/json', 'Authorization' => 'Bearer ' . $key ),
			'body' => wp_json_encode( array(
				'version' => 1,
				'type' => 'purchase_completed',
				'event_id' => 'woo-paid-' . $order_id,
				'session_id' => (string) $order->get_meta( '_buyget_analytics_session' ),
				'order_id' => (string) $order_id,
				'currency' => $order->get_currency(),
				'revenue' => (string) $order->get_total(),
				'items' => $items,
			) ),
		)
	);
	$status = (int) wp_remote_retrieve_response_code( $response );
	if ( ( is_wp_error( $response ) || 429 === $status || $status >= 500 ) && $attempt < 4 ) {
		as_schedule_single_action( time() + 60 * ( 2 ** $attempt ), 'buyget_deliver_purchase', array( $order_id, $attempt + 1 ), 'buyget', true );
	}
}
