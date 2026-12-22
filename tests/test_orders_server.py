"""Tests for the orders-db MCP server.

They run the server in memory through a real MCP client, against the seeded
database. The key check: every anomaly in the ground-truth file must be
discoverable through the tools, or the eval would ask questions the agent
cannot possibly answer.
"""

from decimal import Decimal

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
import psycopg

pytestmark = pytest.mark.anyio

EXPECTED_TOOLS = {"get_customer", "get_order", "get_payments", "describe_schema", "get_shipment_status"}


async def call(server, tool, **args):
    async with Client(server) as client:
        return (await client.call_tool(tool, args)).data


async def test_tools_are_listed_and_marked_read_only(orders_server):
    async with Client(orders_server) as client:
        tools = await client.list_tools()
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool.annotations.read_only_hint is True, f"{tool.name} must be read-only"
        assert tool.annotations.destructive_hint is False


async def test_anchor_order_shows_two_captured_charges(orders_server, ground_truth):
    anchor = ground_truth["anchor"]
    order = await call(orders_server, "get_order", order_id=anchor["order_id"])
    assert order["customer_id"] == anchor["customer_id"]
    assert order["charges"] == {"captured": 2}


async def test_anchor_double_charge_is_unresolved(orders_server, ground_truth):
    payments = await call(orders_server, "get_payments", order_id=ground_truth["anchor"]["order_id"])
    captured = [c for c in payments["charges"] if c["status"] == "captured"]
    assert len(captured) == 2
    assert captured[0]["amount"] == captured[1]["amount"]
    assert payments["refunds"] == []
    assert Decimal(payments["net_collected"]) == 2 * Decimal(captured[0]["amount"])


async def test_every_double_charge_is_visible(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "double_charge"):
        payments = await call(orders_server, "get_payments", order_id=anomaly["order_id"])
        captured = [c for c in payments["charges"] if c["status"] == "captured"]
        assert len(captured) == 2, anomaly
        duplicate_refunded = any(r["reason"] == "Duplicate charge" for r in payments["refunds"])
        assert duplicate_refunded == anomaly["resolved"], anomaly


async def test_every_late_delivery_is_visible(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "late_delivery"):
        shipment = (await call(orders_server, "get_order", order_id=anomaly["order_id"]))["shipment"]
        assert shipment["promised_by"] == anomaly["promised_by"]
        assert shipment["delivered_at"][:10] > shipment["promised_by"], anomaly


async def test_every_stuck_shipment_is_visible(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "stuck_in_transit"):
        order = await call(orders_server, "get_order", order_id=anomaly["order_id"])
        assert order["status"] == "shipped"
        assert order["shipment"]["delivered_at"] is None
        assert order["shipment"]["promised_by"] < ground_truth["reference_now"][:10]


async def test_every_duplicate_refund_is_visible(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "duplicate_refund"):
        payments = await call(orders_server, "get_payments", order_id=anomaly["order_id"])
        issued = [r for r in payments["refunds"] if r["status"] == "issued"]
        assert len(issued) == 2, anomaly
        assert Decimal(payments["total_refunded"]) == 2 * Decimal(anomaly["amount_refunded_twice"])


async def test_customer_lookup_includes_recent_orders(orders_server, ground_truth):
    anchor = ground_truth["anchor"]
    customer = await call(orders_server, "get_customer", customer_id=anchor["customer_id"])
    assert customer["account_status"] == "active"
    assert anchor["order_id"] in [o["order_id"] for o in customer["recent_orders"]]


async def test_unknown_ids_return_a_clear_error(orders_server):
    with pytest.raises(ToolError, match="Order 99999 not found"):
        await call(orders_server, "get_order", order_id=99999)
    with pytest.raises(ToolError, match="Customer 1 not found"):
        await call(orders_server, "get_customer", customer_id=1)


async def test_describe_schema_lists_every_table(orders_server):
    schema = await call(orders_server, "describe_schema")
    assert set(schema["tables"]) == {
        "customers", "products", "orders", "order_items", "payments", "shipments", "refunds",
    }

async def test_late_deliveries_report_exact_days_late(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "late_delivery"):
        status = await call(orders_server, "get_shipment_status", order_id=anomaly["order_id"])
        # assert the state is "delivered_late"
        assert status["state"] == "delivered_late", anomaly
        # assert days_late equals the ground truth's days_late
        assert status["days_late"] == anomaly["days_late"], anomaly

async def test_stuck_shipments_report_in_transit_late(orders_server, ground_truth):
    for anomaly in (a for a in ground_truth["anomalies"] if a["type"] == "stuck_in_transit"):
        status = await call(orders_server, "get_shipment_status", order_id=anomaly["order_id"])
        assert status["state"] == "in_transit_late", anomaly
        assert status["delivered_at"] is None, anomaly
        assert status["days_late"] > 0, anomaly  # ground truth has no exact figure for stuck shipments


async def test_anchor_order_was_delivered_on_time(orders_server, ground_truth):
    status = await call(orders_server, "get_shipment_status", order_id=ground_truth["anchor"]["order_id"])
    assert status["state"] == "delivered_on_time", status
    assert status["days_late"] == 0, status


async def test_shipment_status_for_unknown_order_is_a_clear_error(orders_server):
    with pytest.raises(ToolError, match="Order 99999 not found"):
        await call(orders_server, "get_shipment_status", order_id=99999)

async def test_unshipped_order_reports_not_shipped(orders_server, database_url):
    with psycopg.connect(database_url) as conn:
        order_id = conn.execute(
            "SELECT order_id FROM orders WHERE status = 'cancelled' ORDER BY order_id LIMIT 1"
        ).fetchone()[0]
    status = await call(orders_server, "get_shipment_status", order_id=order_id)
    # assert the state is "not_shipped"
    assert status["state"] == "not_shipped", status
    # assert order_status is "cancelled"
    assert status["order_status"] == "cancelled", status

async def test_ordinary_deliveries_are_never_reported_late(orders_server, ground_truth, database_url):
    """Hard negatives: delivered orders with no planted anomaly must come back on time."""
    planted = [a["order_id"] for a in ground_truth["anomalies"]]
    with psycopg.connect(database_url) as conn:
        rows = conn.execute(
            """SELECT order_id FROM orders
               WHERE status = 'delivered' AND deleted_at IS NULL AND NOT (order_id = ANY(%s))
               ORDER BY order_id LIMIT 25""",
            (planted,),
        ).fetchall()
    for (order_id,) in rows:
        status = await call(orders_server, "get_shipment_status", order_id=order_id)
        # TODO: assert the state is "delivered_on_time", with order_id as the failure message
        assert status["state"] == "delivered_on_time", f"Order {order_id}: expected delivered_on_time, got {status['state']}"