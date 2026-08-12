#!/usr/bin/env bash
# Creates local bare git repos under fixtures/remotes/ that stand in for a
# real GitHub org in mock mode. Each repo is seeded with a real initial
# commit and source files whose packages match the stack trace in
# fixtures/logs/app-2026-08-10.log, so log-to-repo mapping (Phase 5) and
# clone/branch/commit (Phase 7) have something real to operate on.
#
# Safe to re-run: skips any repo whose bare .git already exists.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
REMOTES_DIR="${PROJECT_ROOT}/fixtures/remotes"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--help]

Creates fixtures/remotes/{payments-service,checkout-web,common-lib}.git
(bare repos) seeded with realistic source files. Idempotent.
EOF
}

if [ "${1:-}" = "--help" ]; then
  usage
  exit 0
fi

mkdir -p "$REMOTES_DIR"

# --- helpers ---------------------------------------------------------------

seed_repo() {
  local repo_name="$1"
  local bare_path="${REMOTES_DIR}/${repo_name}.git"

  if [ -d "$bare_path" ]; then
    log_info "fixtures/remotes/${repo_name}.git already exists, skipping"
    return 0
  fi

  local staging
  staging="$(mktemp -d)"
  trap 'rm -rf "$staging"' RETURN

  log_info "seeding ${repo_name} in staging dir"
  "seed_${repo_name//-/_}" "$staging"

  (
    cd "$staging"
    git init -q -b main
    git add -A
    git -c user.name="defect-resolver fixtures" \
        -c user.email="fixtures@defect-resolver.local" \
        commit -q -m "Initial commit: seed ${repo_name} fixture repo"
  )

  git clone -q --bare "$staging" "$bare_path"
  log_info "created ${bare_path}"
}

write_file() {
  # write_file <path> reads content from stdin so callers can use heredocs.
  local path="$1"
  mkdir -p "$(dirname "$path")"
  cat > "$path"
}

# --- payments-service --------------------------------------------------------

seed_payments_service() {
  local dir="$1"
  local pkg="${dir}/src/main/java/com/acme/payments"
  local model="${pkg}/model"
  local repo="${pkg}/repository"
  mkdir -p "$model" "$repo"

  write_file "${dir}/pom.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.acme.payments</groupId>
  <artifactId>payments-service</artifactId>
  <version>2026.07.2</version>
  <packaging>jar</packaging>
  <properties>
    <maven.compiler.source>17</maven.compiler.source>
    <maven.compiler.target>17</maven.compiler.target>
  </properties>
</project>
EOF

  write_file "${dir}/README.md" <<'EOF'
# payments-service

Checkout, discount, and payment authorization for the acme storefront.

Owned by team-payments. Package root: `com.acme.payments`.
EOF

  write_file "${pkg}/CheckoutController.java" <<'EOF'
package com.acme.payments;

import com.acme.payments.model.Order;
import com.acme.payments.model.CheckoutRequest;
import com.acme.payments.model.CheckoutResponse;
import com.acme.common.MetricsPublisher;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * HTTP entry point for the checkout flow.
 *
 * Delegates all business logic to {@link CheckoutService}; this class is
 * intentionally thin -- request/response mapping and logging only.
 *
 * Routing:
 *   POST /checkout  -> checkout(CheckoutRequest)
 *
 * This controller is fronted by checkout-web's CheckoutProxyController,
 * which forwards the browser's request here unchanged aside from adding
 * the trace id header used to correlate logs across services.
 */
@RestController
@RequestMapping("/checkout")
public class CheckoutController {

    private static final Logger log = LoggerFactory.getLogger(CheckoutController.class);

    private final CheckoutService checkoutService;
    private final MetricsPublisher metricsPublisher;

    @Autowired
    public CheckoutController(CheckoutService checkoutService, MetricsPublisher metricsPublisher) {
        this.checkoutService = checkoutService;
        this.metricsPublisher = metricsPublisher;
    }

    /**
     * Handles a checkout submission.
     *
     * On failure, CheckoutService is expected to throw; we intentionally do
     * not catch broadly here so unexpected errors surface with a full stack
     * trace instead of being masked.
     *
     * @param request the parsed checkout payload (orderId, cart snapshot,
     *                 payment method reference)
     * @return 200 with the completed checkout response, or propagates the
     *         underlying exception for the framework's error handling to map
     */
    @PostMapping
    public ResponseEntity<CheckoutResponse> checkout(@RequestBody CheckoutRequest request) {
        long startedAt = System.currentTimeMillis();
        log.info("received checkout request orderId={}", request.getOrderId());

        try {
            CheckoutResponse response = checkoutService.checkout(request.getOrderId());
            return ResponseEntity.ok(response);
        } catch (RuntimeException e) {
            log.error("returning 500 to client for orderId={}", request.getOrderId(), e);
            throw e;
        } finally {
            long elapsedMs = System.currentTimeMillis() - startedAt;
            metricsPublisher.publish("checkout.latency.ms", elapsedMs);
        }
    }
}
EOF

  write_file "${pkg}/CheckoutService.java" <<'EOF'
package com.acme.payments;

import com.acme.payments.model.CheckoutResponse;
import com.acme.payments.model.Order;
import com.acme.payments.model.Promotion;
import com.acme.payments.repository.OrderRepository;
import com.acme.common.RetryUtils;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.math.BigDecimal;

/**
 * Core checkout business logic: loads the order, validates inventory,
 * applies any eligible discount, and authorizes payment.
 *
 * Ownership: team-payments. Changes to applyDiscount() should be paired
 * with a regression test covering orders with no associated promotion --
 * see DEF-1234 for the historical incident that motivated this note.
 */
@Service
public class CheckoutService {

    private static final Logger log = LoggerFactory.getLogger(CheckoutService.class);

    private final OrderRepository orderRepository;
    private final InventoryClient inventoryClient;
    private final PaymentGatewayClient paymentGatewayClient;

    @Autowired
    public CheckoutService(
            OrderRepository orderRepository,
            InventoryClient inventoryClient,
            PaymentGatewayClient paymentGatewayClient) {
        this.orderRepository = orderRepository;
        this.inventoryClient = inventoryClient;
        this.paymentGatewayClient = paymentGatewayClient;
    }

    /**
     * Loads the order, computes totals, applies discount, and authorizes
     * payment. Throws on any failure -- callers should not attempt to
     * partially complete a checkout.
     */
    public CheckoutResponse checkout(String orderId) {
        Order order = orderRepository.findById(orderId);
        log.debug("loaded order orderId={} createdAt={}", orderId, order.getCreatedAt());

        inventoryClient.checkAvailability(order);
        log.info("computing totals for orderId={} itemCount={}", orderId, order.getItemCount());

        BigDecimal subtotal = computeSubtotal(order);

        log.debug("applying discount for orderId={}", orderId);
        BigDecimal discount = applyDiscount(order);
        BigDecimal total = subtotal.subtract(discount);

        RetryUtils.withRetry(() -> paymentGatewayClient.authorize(orderId, total));
        log.info("authorized payment orderId={} amount={}", orderId, total);

        log.info("checkout completed successfully orderId={} total={}", orderId, total);
        return new CheckoutResponse(orderId, total);
    }

    private BigDecimal computeSubtotal(Order order) {
        return order.getLineItems().stream()
                .map(item -> item.getUnitPrice().multiply(BigDecimal.valueOf(item.getQuantity())))
                .reduce(BigDecimal.ZERO, BigDecimal::add);
    }

    /**
     * Computes the discount amount for an order's associated promotion.
     *
     * Orders placed before the promotions feature launched (2026-06-01)
     * have no Promotion record -- Order.getPromotion() returns null for
     * those rather than an empty/default Promotion, since the reconciliation
     * job needs to distinguish "no promotion" from "promotion expired".
     *
     * KNOWN GAP (DEF-1234): this method does not currently guard against
     * that null case and throws a NullPointerException for legacy orders.
     */
    public BigDecimal applyDiscount(Order order) {
        Promotion promotion = order.getPromotion();
        return promotion.getDiscountAmount();
    }
}
EOF

  write_file "${pkg}/InventoryClient.java" <<'EOF'
package com.acme.payments;

import com.acme.payments.model.Order;
import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

@Component
public class InventoryClient {

    private static final Logger log = LoggerFactory.getLogger(InventoryClient.class);

    public void checkAvailability(Order order) {
        log.info("inventory check ok orderId={}", order.getId());
    }
}
EOF

  write_file "${pkg}/PaymentGatewayClient.java" <<'EOF'
package com.acme.payments;

import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.math.BigDecimal;

@Component
public class PaymentGatewayClient {

    private static final Logger log = LoggerFactory.getLogger(PaymentGatewayClient.class);

    public void authorize(String orderId, BigDecimal amount) {
        log.info("authorized payment orderId={} amount={}", orderId, amount);
    }
}
EOF

  write_file "${model}/Order.java" <<'EOF'
package com.acme.payments.model;

import java.time.Instant;
import java.util.List;

public class Order {

    private final String id;
    private final Instant createdAt;
    private final List<LineItem> lineItems;
    private final Promotion promotion; // null for orders placed before 2026-06-01

    public Order(String id, Instant createdAt, List<LineItem> lineItems, Promotion promotion) {
        this.id = id;
        this.createdAt = createdAt;
        this.lineItems = lineItems;
        this.promotion = promotion;
    }

    public String getId() {
        return id;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }

    public int getItemCount() {
        return lineItems.size();
    }

    public List<LineItem> getLineItems() {
        return lineItems;
    }

    /** May return null; see CheckoutService.applyDiscount for the historical gap. */
    public Promotion getPromotion() {
        return promotion;
    }
}
EOF

  write_file "${model}/Promotion.java" <<'EOF'
package com.acme.payments.model;

import java.math.BigDecimal;

public class Promotion {

    private final String code;
    private final BigDecimal discountAmount;

    public Promotion(String code, BigDecimal discountAmount) {
        this.code = code;
        this.discountAmount = discountAmount;
    }

    public String getCode() {
        return code;
    }

    public BigDecimal getDiscountAmount() {
        return discountAmount;
    }
}
EOF

  write_file "${model}/LineItem.java" <<'EOF'
package com.acme.payments.model;

import java.math.BigDecimal;

public class LineItem {

    private final String sku;
    private final int quantity;
    private final BigDecimal unitPrice;

    public LineItem(String sku, int quantity, BigDecimal unitPrice) {
        this.sku = sku;
        this.quantity = quantity;
        this.unitPrice = unitPrice;
    }

    public String getSku() {
        return sku;
    }

    public int getQuantity() {
        return quantity;
    }

    public BigDecimal getUnitPrice() {
        return unitPrice;
    }
}
EOF

  write_file "${model}/CheckoutRequest.java" <<'EOF'
package com.acme.payments.model;

public class CheckoutRequest {

    private String orderId;
    private String paymentMethodRef;

    public String getOrderId() {
        return orderId;
    }

    public void setOrderId(String orderId) {
        this.orderId = orderId;
    }

    public String getPaymentMethodRef() {
        return paymentMethodRef;
    }

    public void setPaymentMethodRef(String paymentMethodRef) {
        this.paymentMethodRef = paymentMethodRef;
    }
}
EOF

  write_file "${model}/CheckoutResponse.java" <<'EOF'
package com.acme.payments.model;

import java.math.BigDecimal;

public class CheckoutResponse {

    private final String orderId;
    private final BigDecimal total;

    public CheckoutResponse(String orderId, BigDecimal total) {
        this.orderId = orderId;
        this.total = total;
    }

    public String getOrderId() {
        return orderId;
    }

    public BigDecimal getTotal() {
        return total;
    }
}
EOF

  write_file "${repo}/OrderRepository.java" <<'EOF'
package com.acme.payments.repository;

import com.acme.payments.model.Order;
import org.springframework.stereotype.Repository;

@Repository
public class OrderRepository {

    public Order findById(String orderId) {
        // Backed by the orders table; JPA/JDBC wiring omitted from this
        // fixture repo -- see the real payments-service repo for the
        // full persistence layer.
        throw new UnsupportedOperationException("not implemented in fixture repo");
    }
}
EOF
}

# --- checkout-web -------------------------------------------------------------

seed_checkout_web() {
  local dir="$1"
  local pkg="${dir}/src/main/java/com/acme/checkout/web"
  mkdir -p "$pkg"

  write_file "${dir}/pom.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.acme.checkout</groupId>
  <artifactId>checkout-web</artifactId>
  <version>2026.07.2</version>
  <packaging>jar</packaging>
  <properties>
    <maven.compiler.source>17</maven.compiler.source>
    <maven.compiler.target>17</maven.compiler.target>
  </properties>
</project>
EOF

  write_file "${dir}/README.md" <<'EOF'
# checkout-web

Browser-facing BFF that fronts payments-service for the checkout flow.

Owned by team-checkout. Package root: `com.acme.checkout.web`.
EOF

  write_file "${pkg}/CheckoutProxyController.java" <<'EOF'
package com.acme.checkout.web;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Browser-facing BFF endpoint. Forwards checkout submissions to
 * payments-service unchanged, aside from attaching the trace id used to
 * correlate logs across services. Any error response from payments-service
 * is surfaced to the client as-is.
 */
@RestController
public class CheckoutProxyController {

    private static final Logger log = LoggerFactory.getLogger(CheckoutProxyController.class);

    private final PaymentsServiceClient paymentsServiceClient;

    @Autowired
    public CheckoutProxyController(PaymentsServiceClient paymentsServiceClient) {
        this.paymentsServiceClient = paymentsServiceClient;
    }

    @PostMapping("/checkout")
    public ResponseEntity<String> checkout(@RequestBody String body) {
        log.info("proxying checkout request to payments-service");
        try {
            return paymentsServiceClient.forwardCheckout(body);
        } catch (RuntimeException e) {
            log.warn("payments-service returned an error, surfacing to client", e);
            throw e;
        }
    }
}
EOF

  write_file "${pkg}/PaymentsServiceClient.java" <<'EOF'
package com.acme.checkout.web;

import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;

@Component
public class PaymentsServiceClient {

    public ResponseEntity<String> forwardCheckout(String body) {
        throw new UnsupportedOperationException("not implemented in fixture repo");
    }
}
EOF

  write_file "${pkg}/SessionFilter.java" <<'EOF'
package com.acme.checkout.web;

import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

@Component
public class SessionFilter {

    private static final Logger log = LoggerFactory.getLogger(SessionFilter.class);

    public void validate(String userId) {
        log.debug("session validated userId={}", userId);
    }
}
EOF

  write_file "${pkg}/CartService.java" <<'EOF'
package com.acme.checkout.web;

import org.springframework.stereotype.Service;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

@Service
public class CartService {

    private static final Logger log = LoggerFactory.getLogger(CartService.class);

    public void recomputeTotals(String cartId) {
        log.debug("cart totals recomputed cartId={}", cartId);
    }
}
EOF
}

# --- common-lib -----------------------------------------------------------

seed_common_lib() {
  local dir="$1"
  local pkg="${dir}/src/main/java/com/acme/common"
  mkdir -p "$pkg"

  write_file "${dir}/pom.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.acme.common</groupId>
  <artifactId>common-lib</artifactId>
  <version>1.9.0</version>
  <packaging>jar</packaging>
  <properties>
    <maven.compiler.source>17</maven.compiler.source>
    <maven.compiler.target>17</maven.compiler.target>
  </properties>
</project>
EOF

  write_file "${dir}/README.md" <<'EOF'
# common-lib

Shared utilities (retry, metrics, config) used by payments-service and
checkout-web.

Owned by team-platform. Package root: `com.acme.common`.
EOF

  write_file "${pkg}/RetryUtils.java" <<'EOF'
package com.acme.common;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Shared retry helper used across services. Deliberately simple -- fixed
 * attempt count, no backoff -- see knowledge-base pattern
 * retry-storm-without-backoff if this ever needs to survive a real outage.
 */
public final class RetryUtils {

    private static final Logger log = LoggerFactory.getLogger(RetryUtils.class);

    private RetryUtils() {
    }

    public static void withRetry(Runnable action) {
        log.debug("invoking downstream call attempt=1");
        action.run();
    }
}
EOF

  write_file "${pkg}/MetricsPublisher.java" <<'EOF'
package com.acme.common;

import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

@Component
public class MetricsPublisher {

    private static final Logger log = LoggerFactory.getLogger(MetricsPublisher.class);

    public void publish(String metricName, long value) {
        log.debug("published metric {} value={}", metricName, value);
    }
}
EOF
}

# --- main --------------------------------------------------------------------

seed_repo "payments-service"
seed_repo "checkout-web"
seed_repo "common-lib"

log_info "fixture remotes ready under ${REMOTES_DIR}"
