-- Halden Supply Co. orders database
-- A fictional mid-size online retailer. All data is synthetic (see db/seed.py).
-- Deliberately a little messy, like a real client database: a legacy column,
-- soft deletes, nullable contact fields and free-text processor references.

DROP TABLE IF EXISTS refunds, shipments, payments, order_items, orders, products, customers CASCADE;

CREATE TABLE customers (
    customer_id     INTEGER PRIMARY KEY,
    full_name       TEXT NOT NULL,
    email           TEXT,                       -- nullable: some legacy accounts never had one
    phone           TEXT,                       -- inconsistent formats, as imported from old systems
    city            TEXT,
    state           CHAR(2),
    signup_date     DATE NOT NULL,
    account_status  TEXT NOT NULL CHECK (account_status IN ('active', 'suspended', 'closed')),
    legacy_ref      TEXT                        -- id from the pre-2022 system; mostly NULL
);

CREATE TABLE products (
    product_id      INTEGER PRIMARY KEY,
    sku             TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    category        TEXT NOT NULL,
    unit_price      NUMERIC(10, 2) NOT NULL,
    discontinued    BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE orders (
    order_id        INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers (customer_id),
    placed_at       TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('placed', 'shipped', 'delivered', 'cancelled', 'refunded')),
    channel         TEXT NOT NULL CHECK (channel IN ('web', 'mobile', 'phone')),
    total_amount    NUMERIC(10, 2) NOT NULL,
    deleted_at      TIMESTAMPTZ                 -- soft delete; agents must not treat these as live
);

CREATE TABLE order_items (
    order_item_id   SERIAL PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders (order_id),
    product_id      INTEGER NOT NULL REFERENCES products (product_id),
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    unit_price      NUMERIC(10, 2) NOT NULL     -- price at time of sale, may differ from products.unit_price
);

CREATE TABLE payments (
    payment_id      SERIAL PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders (order_id),
    amount          NUMERIC(10, 2) NOT NULL,
    card_last4      CHAR(4) NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('captured', 'failed', 'refunded')),
    charged_at      TIMESTAMPTZ NOT NULL,
    processor_ref   TEXT NOT NULL
);

CREATE TABLE shipments (
    shipment_id     SERIAL PRIMARY KEY,
    order_id        INTEGER NOT NULL UNIQUE REFERENCES orders (order_id),
    carrier         TEXT NOT NULL,
    tracking_number TEXT NOT NULL,
    shipped_at      TIMESTAMPTZ NOT NULL,
    promised_by     DATE NOT NULL,
    delivered_at    TIMESTAMPTZ                 -- NULL while in transit
);

CREATE TABLE refunds (
    refund_id       SERIAL PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders (order_id),
    payment_id      INTEGER REFERENCES payments (payment_id),
    amount          NUMERIC(10, 2) NOT NULL,
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('requested', 'approved', 'rejected', 'issued')),
    requested_at    TIMESTAMPTZ NOT NULL,
    processed_at    TIMESTAMPTZ
);

CREATE INDEX idx_orders_customer   ON orders (customer_id);
CREATE INDEX idx_items_order       ON order_items (order_id);
CREATE INDEX idx_payments_order    ON payments (order_id);
CREATE INDEX idx_refunds_order     ON refunds (order_id);
