"""Seed the Halden Supply Co. database with deterministic synthetic data.

Every run produces the same data (fixed random seed and reference date), then
plants known anomalies and writes them to data/ground_truth/anomalies.json.
The eval harness uses that file as its answer key, so the key can never drift
from the data.

Usage:
    python db/seed.py            # rebuilds the schema and reseeds everything
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from faker import Faker

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "db" / "schema.sql"
GROUND_TRUTH_PATH = ROOT / "data" / "ground_truth" / "anomalies.json"

SEED = 42
REFERENCE_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

N_CUSTOMERS = 2500
FIRST_CUSTOMER_ID = 7000
N_PRODUCTS = 120
N_ORDERS = 6000
FIRST_ORDER_ID = 1000

# The demo question from the plan: "Customer 8812 says order 4417 was charged twice."
ANCHOR_CUSTOMER_ID = 8812
ANCHOR_ORDER_ID = 4417

CATEGORIES = {
    "Kitchen": ["Skillet", "Knife Set", "Cutting Board", "Kettle", "Mixing Bowls"],
    "Outdoor": ["Camping Lantern", "Folding Chair", "Cooler", "Hammock", "Trail Pack"],
    "Office": ["Desk Lamp", "Monitor Stand", "Notebook Set", "Desk Organizer", "Ergo Mouse"],
    "Home Decor": ["Throw Blanket", "Wall Clock", "Table Vase", "Picture Frame", "Floor Rug"],
    "Tools": ["Drill Bit Set", "Tape Measure", "Socket Wrench", "Work Gloves", "Tool Bag"],
    "Pet Supplies": ["Dog Bed", "Cat Tree", "Pet Bowl", "Leash", "Grooming Brush"],
}
CARRIERS = ["UPS", "FedEx", "USPS", "OnTrac"]
RETURN_REASONS = ["Item arrived damaged", "Wrong item shipped", "Changed mind within return window"]


def money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class Order:
    order_id: int
    customer_id: int
    placed_at: datetime
    channel: str
    status: str = "placed"
    total: Decimal = Decimal("0.00")
    deleted_at: datetime | None = None
    items: list[tuple] = field(default_factory=list)


class IdCounter:
    def __init__(self, start: int = 1) -> None:
        self.next = start

    def take(self) -> int:
        value = self.next
        self.next += 1
        return value


def messy_phone(fake: Faker, rng: random.Random) -> str | None:
    if rng.random() < 0.04:
        return None
    digits = "".join(str(rng.randint(0, 9)) for _ in range(10))
    formats = [
        f"({digits[:3]}) {digits[3:6]}-{digits[6:]}",
        f"{digits[:3]}-{digits[3:6]}-{digits[6:]}",
        f"+1{digits}",
        digits,
    ]
    return rng.choice(formats)


def build_products(rng: random.Random) -> list[tuple]:
    products = []
    product_id = 1
    while len(products) < N_PRODUCTS:
        for category, nouns in CATEGORIES.items():
            noun = rng.choice(nouns)
            adjective = rng.choice(["Classic", "Pro", "Compact", "Deluxe", "Everyday", "Heritage", "Trail"])
            sku = f"HS-{category[:3].upper()}-{product_id:04d}"
            price = money(rng.uniform(4.99, 249.99))
            discontinued = rng.random() < 0.08
            products.append((product_id, sku, f"{adjective} {noun}", category, price, discontinued))
            product_id += 1
            if len(products) == N_PRODUCTS:
                break
    return products


def build_customers(fake: Faker, rng: random.Random) -> tuple[list[tuple], dict[int, list[str]]]:
    customers, cards = [], {}
    for offset in range(N_CUSTOMERS):
        customer_id = FIRST_CUSTOMER_ID + offset
        signup = fake.date_between(start_date=date(2019, 1, 1), end_date=date(2026, 10, 1))
        status = rng.choices(["active", "suspended", "closed"], weights=[94, 4, 2])[0]
        email = None if rng.random() < 0.03 else fake.unique.email()
        city = fake.city()
        if rng.random() < 0.05:
            city = city.upper()  # legacy import shouted some city names
        legacy_ref = f"LGC-{rng.randint(100000, 999999)}" if signup.year < 2022 and rng.random() < 0.4 else None
        customers.append(
            (customer_id, fake.name(), email, messy_phone(fake, rng), city, fake.state_abbr(), signup, status, legacy_ref)
        )
        cards[customer_id] = [f"{rng.randint(0, 9999):04d}" for _ in range(rng.choice([1, 1, 2]))]
    # The anchor customer must be an ordinary, active account.
    for i, row in enumerate(customers):
        if row[0] == ANCHOR_CUSTOMER_ID:
            customers[i] = row[:7] + ("active",) + row[8:]
    return customers, cards


def build_orders(rng: random.Random, products: list[tuple]) -> list[Order]:
    customer_ids = list(range(FIRST_CUSTOMER_ID, FIRST_CUSTOMER_ID + N_CUSTOMERS))
    weights = [rng.paretovariate(2.0) for _ in customer_ids]  # some customers order far more often
    orders = []
    for offset in range(N_ORDERS):
        order_id = FIRST_ORDER_ID + offset
        customer_id = rng.choices(customer_ids, weights=weights)[0]
        placed_at = REFERENCE_NOW - timedelta(seconds=rng.randint(3600, 365 * 24 * 3600))
        channel = rng.choices(["web", "mobile", "phone"], weights=[60, 30, 10])[0]
        order = Order(order_id, customer_id, placed_at, channel)
        for product in rng.sample(products, rng.randint(1, 4)):
            quantity = rng.randint(1, 3)
            unit_price = money(float(product[4]) * rng.choice([1.0, 1.0, 1.0, 0.9, 0.85]))  # occasional discounts
            order.items.append((product[0], quantity, unit_price))
            order.total += unit_price * quantity
        orders.append(order)

    anchor = next(o for o in orders if o.order_id == ANCHOR_ORDER_ID)
    anchor.customer_id = ANCHOR_CUSTOMER_ID
    anchor.placed_at = datetime(2026, 11, 18, 15, 42, tzinfo=timezone.utc)
    anchor.channel = "web"
    for o in orders:  # give the anchor customer a little history
        if o.order_id in (1288, 2950, 3873):
            o.customer_id = ANCHOR_CUSTOMER_ID
    return orders


def main() -> None:
    load_dotenv(ROOT / ".env")
    database_url = os.environ.get("DATABASE_URL", "postgresql://halden:halden_dev@localhost:5432/halden")

    rng = random.Random(SEED)
    fake = Faker("en_US")
    Faker.seed(SEED)

    products = build_products(rng)
    customers, cards = build_customers(fake, rng)
    orders = build_orders(rng, products)

    item_ids, payment_ids, shipment_ids, refund_ids = IdCounter(), IdCounter(), IdCounter(), IdCounter()
    order_items, payments, shipments, refunds = [], [], [], []
    first_payment: dict[int, tuple] = {}

    def add_payment(order: Order, amount: Decimal, charged_at: datetime, status: str = "captured") -> tuple:
        row = (
            payment_ids.take(), order.order_id, amount, rng.choice(cards[order.customer_id]),
            status, charged_at, f"ch_{rng.getrandbits(48):012x}",
        )
        payments.append(row)
        return row

    def add_refund(order: Order, payment: tuple, amount: Decimal, reason: str, requested: datetime,
                   status: str = "issued") -> tuple:
        processed = requested + timedelta(hours=rng.randint(1, 48)) if status in ("issued", "rejected") else None
        row = (refund_ids.take(), order.order_id, payment[0], amount, reason, status, requested, processed)
        refunds.append(row)
        return row

    # --- Normal lifecycle for every order -----------------------------------
    for order in orders:
        for product_id, quantity, unit_price in order.items:
            order_items.append((item_ids.take(), order.order_id, product_id, quantity, unit_price))

        age = REFERENCE_NOW - order.placed_at
        is_anchor = order.order_id == ANCHOR_ORDER_ID
        roll = rng.random()

        if not is_anchor and rng.random() < 0.05:  # a declined card before the successful charge
            add_payment(order, order.total, order.placed_at + timedelta(seconds=5), status="failed")
        payment = add_payment(order, order.total, order.placed_at + timedelta(seconds=rng.randint(20, 90)))
        first_payment[order.order_id] = payment

        if age < timedelta(days=2) and not is_anchor:
            order.status = "placed"
            continue
        if roll < 0.03 and not is_anchor:
            order.status = "cancelled"
            add_refund(order, payment, order.total, "Order cancelled before shipment",
                       order.placed_at + timedelta(hours=rng.randint(1, 20)))
            continue

        shipped_at = order.placed_at + timedelta(hours=rng.randint(18, 48))
        promised_by = (order.placed_at + timedelta(days=rng.randint(5, 7))).date()
        latest_on_time = datetime.combine(promised_by, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=18)
        delivered_at = min(shipped_at + timedelta(hours=rng.randint(36, 120)), latest_on_time)
        if delivered_at > REFERENCE_NOW:
            delivered_at = None
        shipments.append([
            shipment_ids.take(), order.order_id, rng.choice(CARRIERS),
            f"1Z{rng.getrandbits(40):010X}", shipped_at, promised_by, delivered_at,
        ])
        order.status = "delivered" if delivered_at else "shipped"

        if delivered_at and roll > 0.97 and not is_anchor:
            order.status = "refunded"
            add_refund(order, payment, order.total, rng.choice(RETURN_REASONS),
                       delivered_at + timedelta(days=rng.randint(1, 10)))

        if not is_anchor and rng.random() < 0.005:
            order.deleted_at = order.placed_at + timedelta(minutes=rng.randint(5, 600))  # duplicate phone orders

    # --- Planted anomalies, recorded as ground truth ------------------------
    shipment_by_order = {s[1]: s for s in shipments}
    refunded_orders = {r[1] for r in refunds}

    def eligible(order: Order) -> bool:
        return (
            order.status == "delivered" and order.deleted_at is None
            and order.order_id != ANCHOR_ORDER_ID and order.order_id not in refunded_orders
        )

    pool = [o for o in orders if eligible(o)]
    rng.shuffle(pool)
    anomalies = []
    by_id = {o.order_id: o for o in orders}

    # Double charges: the anchor (unresolved) plus five more, two already refunded.
    double_charge_orders = [by_id[ANCHOR_ORDER_ID]] + [pool.pop() for _ in range(5)]
    for index, order in enumerate(double_charge_orders):
        original = first_payment[order.order_id]
        duplicate = add_payment(order, order.total, original[5] + timedelta(seconds=rng.randint(30, 180)))
        resolved = index in (1, 2)
        if resolved:
            add_refund(order, duplicate, order.total, "Duplicate charge", duplicate[5] + timedelta(days=2))
        anomalies.append({
            "type": "double_charge", "order_id": order.order_id, "customer_id": order.customer_id,
            "amount_charged_twice": str(order.total), "duplicate_payment_id": duplicate[0],
            "resolved": resolved,
        })

    # Late deliveries: delivered 2 to 6 days after the promised date.
    for order in [pool.pop() for _ in range(6)]:
        shipment = shipment_by_order[order.order_id]
        days_late = rng.randint(2, 6)
        promised = datetime.combine(shipment[5], datetime.min.time(), tzinfo=timezone.utc)
        shipment[6] = promised + timedelta(days=days_late, hours=rng.randint(9, 17))
        anomalies.append({
            "type": "late_delivery", "order_id": order.order_id, "customer_id": order.customer_id,
            "promised_by": shipment[5].isoformat(), "days_late": days_late,
        })

    # Stuck in transit: shipped, past the promised date, still not delivered.
    for order in [pool.pop() for _ in range(2)]:
        shipment = shipment_by_order[order.order_id]
        order.placed_at = REFERENCE_NOW - timedelta(days=12)
        shipment[4] = order.placed_at + timedelta(hours=30)
        shipment[5] = (order.placed_at + timedelta(days=6)).date()
        shipment[6] = None
        order.status = "shipped"
        anomalies.append({
            "type": "stuck_in_transit", "order_id": order.order_id, "customer_id": order.customer_id,
            "promised_by": shipment[5].isoformat(),
        })

    # Duplicate refunds: a legitimate return refunded twice by mistake.
    for order in [pool.pop() for _ in range(3)]:
        payment = first_payment[order.order_id]
        requested = shipment_by_order[order.order_id][6] + timedelta(days=3)
        reason = rng.choice(RETURN_REASONS)
        add_refund(order, payment, order.total, reason, requested)
        add_refund(order, payment, order.total, reason, requested + timedelta(minutes=rng.randint(2, 30)))
        order.status = "refunded"
        anomalies.append({
            "type": "duplicate_refund", "order_id": order.order_id, "customer_id": order.customer_id,
            "amount_refunded_twice": str(order.total),
        })

    # --- Write to Postgres -------------------------------------------------
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_PATH.read_text())
        cur.executemany("INSERT INTO customers VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", customers)
        cur.executemany("INSERT INTO products VALUES (%s,%s,%s,%s,%s,%s)", products)
        cur.executemany(
            "INSERT INTO orders VALUES (%s,%s,%s,%s,%s,%s,%s)",
            [(o.order_id, o.customer_id, o.placed_at, o.status, o.channel, o.total, o.deleted_at) for o in orders],
        )
        cur.executemany("INSERT INTO order_items VALUES (%s,%s,%s,%s,%s)", order_items)
        cur.executemany("INSERT INTO payments VALUES (%s,%s,%s,%s,%s,%s,%s)", payments)
        cur.executemany("INSERT INTO shipments VALUES (%s,%s,%s,%s,%s,%s,%s)", [tuple(s) for s in shipments])
        cur.executemany("INSERT INTO refunds VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", refunds)
        for table, column in [("order_items", "order_item_id"), ("payments", "payment_id"),
                              ("shipments", "shipment_id"), ("refunds", "refund_id")]:
            cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), (SELECT MAX({column}) FROM {table}))")

    GROUND_TRUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    GROUND_TRUTH_PATH.write_text(json.dumps({
        "seed": SEED,
        "reference_now": REFERENCE_NOW.isoformat(),
        "anchor": {"customer_id": ANCHOR_CUSTOMER_ID, "order_id": ANCHOR_ORDER_ID},
        "anomalies": anomalies,
    }, indent=2) + "\n")

    print(f"Seeded {len(customers)} customers, {len(products)} products, {len(orders)} orders, "
          f"{len(payments)} payments, {len(shipments)} shipments, {len(refunds)} refunds.")
    print(f"Planted {len(anomalies)} anomalies -> {GROUND_TRUTH_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
