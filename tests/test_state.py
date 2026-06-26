import pytest
import sqlite3
from reflex_app.reflex_app import State, get_inventory, get_purchase_orders

def test_state_inventory_loading():
    state = State()
    state.load_inventory()
    assert len(state.inventory_items) == 8
    
    # APP-01 starts with stock = 4, threshold = 10
    app1 = next(x for x in state.inventory_items if x.sku == "APP-01")
    assert app1.current_stock == 4
    assert app1.reorder_point == 10

def test_state_temp_inputs():
    state = State()
    state.set_temp_stock("APP-01", "15")
    state.set_temp_threshold("APP-01", "5")
    
    assert state.edit_stock["APP-01"] == "15"
    assert state.edit_threshold["APP-01"] == "5"

def test_state_save_row():
    state = State()
    state.load_inventory()
    
    state.set_temp_stock("APP-01", "20")
    state.set_temp_threshold("APP-01", "7")
    state.save_row("APP-01")
    
    # Verify local state is updated
    app1 = next(x for x in state.inventory_items if x.sku == "APP-01")
    assert app1.current_stock == 20
    assert app1.reorder_point == 7
    
    # Verify DB is updated
    conn = sqlite3.connect("test_inventory.db")
    cursor = conn.cursor()
    cursor.execute("SELECT current_stock, reorder_point FROM inventory WHERE sku='APP-01'")
    row = cursor.fetchone()
    assert row == (20, 7)
    conn.close()

def test_state_delete_purchase_order():
    # Insert a dummy PO
    conn = sqlite3.connect("test_inventory.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO purchase_orders (order_id, po_text) VALUES ('po_to_delete', 'Delete Me')"
    )
    conn.commit()
    conn.close()

    state = State()
    state.load_purchase_orders()
    assert any(o.order_id == "po_to_delete" for o in state.purchase_orders)
    
    # Delete it
    state.delete_purchase_order("po_to_delete")
    assert not any(o.order_id == "po_to_delete" for o in state.purchase_orders)

def test_state_prompt_handling():
    state = State()
    state.load_prompts_from_db()
    
    # Save a custom prompt
    state.set_inventory_prompt("Custom Inventory Prompt")
    state.set_procurement_prompt("Custom Procurement Prompt")
    state.save_prompts()
    
    # Verify in DB and state
    state.load_prompts_from_db()
    assert state.inventory_prompt == "Custom Inventory Prompt"
    assert state.procurement_prompt == "Custom Procurement Prompt"
    
    # Reset prompts
    state.reset_prompts()
    assert state.inventory_prompt != "Custom Inventory Prompt"
    assert state.procurement_prompt != "Custom Procurement Prompt"

def test_state_edit_mode_defaults():
    """Both cards start in read-only mode."""
    state = State()
    assert state.inventory_editing is False
    assert state.procurement_editing is False

def test_state_toggle_inventory_edit():
    """Pencil click enters edit mode; cancel reloads DB and exits."""
    state = State()
    assert state.inventory_editing is False

    # Toggle into edit mode
    state.toggle_inventory_edit()
    assert state.inventory_editing is True
    # Procurement card is unaffected
    assert state.procurement_editing is False

    # Cancel returns to read-only
    state.cancel_inventory_edit()
    assert state.inventory_editing is False

def test_state_toggle_procurement_edit():
    """Procurement card toggle works independently."""
    state = State()
    state.toggle_procurement_edit()
    assert state.procurement_editing is True
    assert state.inventory_editing is False

    state.cancel_procurement_edit()
    assert state.procurement_editing is False

def test_state_per_agent_save_exits_edit():
    """Saving inventory constraints exits edit mode."""
    state = State()
    state.load_prompts_from_db()

    state.toggle_inventory_edit()
    assert state.inventory_editing is True

    state.set_inventory_prompt("Per-Agent Test Rule")
    state.save_inventory_prompt()

    # Edit mode should be closed after save
    assert state.inventory_editing is False
    assert state.inventory_prompt == "Per-Agent Test Rule"

def test_state_per_agent_reset_exits_edit():
    """Resetting procurement constraints exits edit mode and restores default."""
    state = State()
    state.load_prompts_from_db()

    state.toggle_procurement_edit()
    assert state.procurement_editing is True

    state.reset_procurement_prompt()

    # Edit mode should be closed after reset
    assert state.procurement_editing is False
    # Constraint should be the default (not empty)
    assert len(state.procurement_prompt.strip()) > 0

def test_state_audit_report_modal_open_close():
    """Audit report modal state toggles correctly."""
    state = State()
    assert state.audit_report_open is False

    state.open_audit_report()
    assert state.audit_report_open is True

    state.close_audit_report()
    assert state.audit_report_open is False

def test_state_po_details_modal_default_closed():
    """PO details modal starts closed with empty fields."""
    state = State()
    assert state.po_details_open is False
    assert state.po_text == ""
    assert state.po_created_at == ""
    assert state.po_order_id == ""

def test_state_inventory_agent_model_ollama(monkeypatch):
    """inventory_agent_model returns Ollama label when LLM_PROVIDER=ollama."""
    import os
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.2:3b")
    state = State()
    assert state.inventory_agent_model == "llama3.2:3b (Ollama)"

def test_state_inventory_agent_model_cerebras(monkeypatch):
    """inventory_agent_model returns Cerebras label when LLM_PROVIDER=cerebras."""
    monkeypatch.setenv("LLM_PROVIDER", "cerebras")
    state = State()
    assert state.inventory_agent_model == "zai-glm-4.7 (Cerebras)"

def test_state_inventory_agent_model_github(monkeypatch):
    """inventory_agent_model returns GitHub label when LLM_PROVIDER=github."""
    monkeypatch.setenv("LLM_PROVIDER", "github")
    state = State()
    assert state.inventory_agent_model == "gpt-4o-mini (GitHub)"

def test_state_procurement_agent_model_ollama(monkeypatch):
    """procurement_agent_model returns Ollama label when LLM_PROVIDER=ollama."""
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "gemma4:e2b")
    state = State()
    assert state.procurement_agent_model == "gemma4:e2b (Ollama)"

def test_state_procurement_agent_model_cerebras(monkeypatch):
    """procurement_agent_model returns Cerebras label when LLM_PROVIDER=cerebras."""
    monkeypatch.setenv("LLM_PROVIDER", "cerebras")
    state = State()
    assert state.procurement_agent_model == "zai-glm-4.7 (Cerebras)"
