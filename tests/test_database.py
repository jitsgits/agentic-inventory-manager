import sqlite3
import pytest
from src.database import init_db
from reflex_app.reflex_app import get_inventory, get_purchase_orders, get_order_by_id

def test_init_db():
    # Calling init_db should build tables and seed them (skipped if they have data)
    init_db()
    
    # Assert database tables exist
    conn = sqlite3.connect("test_inventory.db")
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='inventory'")
    assert cursor.fetchone() is not None
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='purchase_orders'")
    assert cursor.fetchone() is not None
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='agent_prompts'")
    assert cursor.fetchone() is not None
    
    # Assert inventory table has unit_cost and model_year columns
    cursor.execute("PRAGMA table_info(inventory)")
    columns = [row[1] for row in cursor.fetchall()]
    assert "unit_cost" in columns
    assert "model_year" in columns
    
    conn.close()

def test_get_inventory():
    items = get_inventory()
    assert len(items) == 8  # 3 original + 5 new
    skus = [x.sku for x in items]
    assert "APP-01" in skus
    assert "APP-05" in skus
    assert "APP-08" in skus

def test_get_purchase_orders_empty():
    orders = get_purchase_orders()
    assert isinstance(orders, list)

def test_insert_and_get_purchase_order():
    conn = sqlite3.connect("test_inventory.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO purchase_orders (order_id, po_text) VALUES ('po_test_123', 'Markdown PO Text')"
    )
    conn.commit()
    conn.close()

    orders = get_purchase_orders()
    assert len(orders) >= 1
    assert any(o.order_id == "po_test_123" for o in orders)

    order = get_order_by_id("po_test_123")
    assert order is not None
    assert order["order_id"] == "po_test_123"
    assert order["po_text"] == "Markdown PO Text"

    # Test get non-existent order
    non_existent = get_order_by_id("po_none")
    assert non_existent is None

def test_purchase_order_created_at_iso_format():
    """get_purchase_orders converts SQLite timestamps to ISO 8601 UTC strings (ends with Z)."""
    conn = sqlite3.connect("test_inventory.db")
    cursor = conn.cursor()
    # Insert a row with a known SQLite-style timestamp (space separator, no Z)
    cursor.execute(
        "INSERT INTO purchase_orders (order_id, po_text, created_at) VALUES (?, ?, ?)",
        ("po_ts_iso", "ISO Test PO", "2026-06-26 10:30:00"),
    )
    conn.commit()
    conn.close()

    orders = get_purchase_orders()
    po = next((o for o in orders if o.order_id == "po_ts_iso"), None)
    assert po is not None, "Inserted PO not found in get_purchase_orders()"
    # Must be ISO 8601 with T separator and Z suffix
    assert po.created_at == "2026-06-26T10:30:00Z", (
        f"Expected ISO 8601 UTC string, got: {po.created_at}"
    )

def test_get_order_by_id_created_at_iso_format():
    """get_order_by_id also returns ISO 8601 UTC string for created_at."""
    order = get_order_by_id("po_ts_iso")
    assert order is not None
    assert order["created_at"] == "2026-06-26T10:30:00Z", (
        f"Expected ISO 8601 UTC string, got: {order['created_at']}"
    )
