"""orders-db MCP server for Halden Supply Co.

Curated, read-only tools over the orders database. Week 1 scope: no roles yet.
Week 3 adds per-employee authorization, PII masking and a guarded SQL tool.

Run it:
    python servers/orders/server.py                 # stdio, for MCP Inspector and local agents
    MCP_TRANSPORT=http python servers/orders/server.py   # streamable HTTP on port 8001
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from subprocess import call
from typing import Any

import pytest

import psycopg
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from psycopg.rows import dict_row

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://halden:halden_dev@localhost:5432/halden")
AS_OF = date.fromisoformat(os.environ.get("HALDEN_AS_OF", "2026-12-01"))
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

mcp = FastMCP(
    name="orders-db",
    instructions=(
        "Read-only access to Halden Supply Co.'s orders database: customers, orders, "
        "payments, shipments and refunds. Amounts are USD strings. Timestamps are UTC. "
        "Orders with deleted=true were soft-deleted and are not live orders."
    ),
)


def _plain(value: Any) -> Any:
    """Make database values JSON-friendly: money as exact strings, times as ISO 8601."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    # A read-only transaction is a second safety net behind the read-only database role (week 3).
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        conn.read_only = True
        return conn.execute(sql, params).fetchall()


@mcp.tool(annotations=READ_ONLY)
def get_customer(customer_id: int) -> dict:
    """Look up a customer: profile, account status, order count and their 10 most recent orders.

    Use this when a question names a customer but not a specific order.
    """
    rows = _query(
        """SELECT customer_id, full_name, email, phone, city, state, signup_date, account_status
           FROM customers WHERE customer_id = %s""",
        (customer_id,),
    )
    if not rows:
        raise ToolError(f"Customer {customer_id} not found.")
    customer = rows[0]
    stats = _query(
        "SELECT COUNT(*) AS order_count FROM orders WHERE customer_id = %s AND deleted_at IS NULL",
        (customer_id,),
    )[0]
    recent = _query(
        """SELECT order_id, placed_at, status, total_amount
           FROM orders WHERE customer_id = %s AND deleted_at IS NULL
           ORDER BY placed_at DESC LIMIT 10""",
        (customer_id,),
    )
    return _plain({**customer, "order_count": stats["order_count"], "recent_orders": recent})


@mcp.tool(annotations=READ_ONLY)
def get_order(order_id: int) -> dict:
    """Look up one order: status, line items, shipment and a summary of its charges.

    Charge amounts are not included here; use get_payments for amounts and refunds.
    """
    rows = _query(
        """SELECT order_id, customer_id, placed_at, status, channel, total_amount,
                  deleted_at IS NOT NULL AS deleted
           FROM orders WHERE order_id = %s""",
        (order_id,),
    )
    if not rows:
        raise ToolError(f"Order {order_id} not found.")
    order = rows[0]
    items = _query(
        """SELECT p.sku, p.name, i.quantity, i.unit_price
           FROM order_items i JOIN products p USING (product_id)
           WHERE i.order_id = %s ORDER BY i.order_item_id""",
        (order_id,),
    )
    shipment = _query(
        """SELECT carrier, tracking_number, shipped_at, promised_by, delivered_at
           FROM shipments WHERE order_id = %s""",
        (order_id,),
    )
    charges = _query(
        "SELECT status, COUNT(*) AS n FROM payments WHERE order_id = %s GROUP BY status ORDER BY status",
        (order_id,),
    )
    return _plain({
        **order,
        "items": items,
        "shipment": shipment[0] if shipment else None,
        "charges": {row["status"]: row["n"] for row in charges},
    })


@mcp.tool(annotations=READ_ONLY)
def get_payments(order_id: int) -> dict:
    """List every charge and refund on an order, with amounts, card last four and timestamps.

    Use this to check for double charges, duplicate refunds or what a customer is owed.
    """
    if not _query("SELECT 1 FROM orders WHERE order_id = %s", (order_id,)):
        raise ToolError(f"Order {order_id} not found.")
    charges = _query(
        """SELECT payment_id, amount, card_last4, status, charged_at, processor_ref
           FROM payments WHERE order_id = %s ORDER BY charged_at""",
        (order_id,),
    )
    refunds = _query(
        """SELECT refund_id, payment_id, amount, reason, status, requested_at, processed_at
           FROM refunds WHERE order_id = %s ORDER BY requested_at""",
        (order_id,),
    )
    captured = sum((c["amount"] for c in charges if c["status"] == "captured"), Decimal("0.00"))
    refunded = sum((r["amount"] for r in refunds if r["status"] == "issued"), Decimal("0.00"))
    return _plain({
        "order_id": order_id,
        "charges": charges,
        "refunds": refunds,
        "total_captured": captured,
        "total_refunded": refunded,
        "net_collected": captured - refunded,
    })


@mcp.tool(annotations=READ_ONLY)
def get_shipment_status(order_id: int) -> dict:
    """Check whether an order has shipped, where it is, and whether it is late.

    Use this for questions like "Where is my package?" or "Is my order late?".
    Returns a state (delivered_on_time, delivered_late, in_transit, in_transit_late
    or not_shipped) and days_late, both measured against the as_of date it returns.
    """
    orders = _query("SELECT status FROM orders WHERE order_id = %s", (order_id,))
    if not orders:
        raise ToolError(f"Order {order_id} not found.")

    rows = _query(
        """SELECT carrier, tracking_number, shipped_at, promised_by, delivered_at
           FROM shipments WHERE order_id = %s""",
        (order_id,),
    )
    if not rows:
        return _plain({
            "order_id": order_id,
            "order_status": orders[0]["status"],
            "state": "not_shipped",
            "days_late": 0,
        })
    shipment = rows[0]

    promised_by = shipment["promised_by"]
    delivered_at = shipment["delivered_at"]
    if delivered_at is not None:
        delivered_on = delivered_at.astimezone(timezone.utc).date()
        days_late = max((delivered_on - promised_by).days, 0)
        state = "delivered_late" if days_late else "delivered_on_time"
    else:
        days_late = max((AS_OF - promised_by).days, 0)
        state = "in_transit_late" if days_late else "in_transit"

    return _plain({
        "order_id": order_id,
        "carrier": shipment["carrier"],
        "tracking_number": shipment["tracking_number"],
        "shipped_at": shipment["shipped_at"],
        "promised_by": promised_by,
        "delivered_at": delivered_at,
        "state": state,
        "days_late": days_late,
        "as_of": AS_OF,
    })
@mcp.tool(annotations=READ_ONLY)
def describe_schema() -> dict:
    """List the database's tables and columns, with types. Returns no records.

    Use this only to understand how Halden's data is organized."""
    rows = _query(
        """SELECT table_name, column_name, data_type, is_nullable
           FROM information_schema.columns
           WHERE table_schema = 'public'
           ORDER BY table_name, ordinal_position"""
    )
    tables: dict[str, list[dict]] = {}
    for row in rows:
        tables.setdefault(row["table_name"], []).append({
            "column": row["column_name"],
            "type": row["data_type"],
            "nullable": row["is_nullable"] == "YES",
        })
    return {"tables": tables}




if __name__ == "__main__":
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    if transport == "http":
        mcp.run(transport="http", host="0.0.0.0", port=int(os.environ.get("PORT", "8001")))
    else:
        mcp.run(show_banner=False)