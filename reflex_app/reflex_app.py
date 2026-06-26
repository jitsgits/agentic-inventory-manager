import reflex as rx
import sqlite3
import httpx
import json
import asyncio
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from typing import AsyncGenerator

# PubSub system for SSE events
class PubSub:
    def __init__(self):
        self.listeners = set()

    def subscribe(self) -> asyncio.Queue:
        q = asyncio.Queue()
        self.listeners.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        self.listeners.discard(q)

    async def publish(self, message: dict):
        for q in list(self.listeners):
            await q.put(message)

pubsub = PubSub()

import dataclasses
import os

# Dataclasses for DB integration
@dataclasses.dataclass
class InventoryItem:
    sku: str
    product_name: str
    current_stock: int
    reorder_point: int
    supplier_id: str
    unit_cost: float
    model_year: int

@dataclasses.dataclass
class PurchaseOrder:
    order_id: str
    po_text: str
    created_at: str

# Database helpers
def get_inventory():
    try:
        conn = sqlite3.connect("/data/inventory.db")
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT sku, product_name, current_stock, reorder_point, supplier_id, unit_cost, model_year FROM inventory")
        rows = cursor.fetchall()
        conn.close()
        return [InventoryItem(**dict(r)) for r in rows]
    except Exception as e:
        print(f"Error loading inventory: {e}")
        return []

def get_purchase_orders():
    try:
        conn = sqlite3.connect("/data/inventory.db")
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT order_id, po_text, created_at FROM purchase_orders ORDER BY created_at DESC")
        rows = cursor.fetchall()
        conn.close()
        orders = []
        for r in rows:
            d = dict(r)
            if d.get("created_at"):
                # Convert SQLite YYYY-MM-DD HH:MM:SS to ISO 8601 UTC format (ends in Z)
                # so the client-side moment component correctly formats it in the browser's local timezone.
                d["created_at"] = d["created_at"].replace(" ", "T") + "Z"
            orders.append(PurchaseOrder(**d))
        return orders
    except Exception as e:
        print(f"Error loading purchase orders: {e}")
        return []

def get_order_by_id(order_id: str):
    try:
        conn = sqlite3.connect("/data/inventory.db")
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT order_id, po_text, created_at FROM purchase_orders WHERE order_id = ?", (order_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            d = dict(row)
            if d.get("created_at"):
                d["created_at"] = d["created_at"].replace(" ", "T") + "Z"
            return d
        return None
    except Exception as e:
        print(f"Error fetching order {order_id}: {e}")
        return None

def get_prompt_text(agent_id: str) -> str:
    try:
        conn = sqlite3.connect("/data/inventory.db")
        cursor = conn.cursor()
        cursor.execute("SELECT prompt_text FROM agent_prompts WHERE agent_id = ?", (agent_id,))
        row = cursor.fetchone()
        conn.close()
        return row[0] if row else ""
    except Exception as e:
        print(f"Error reading prompt {agent_id}: {e}")
        return ""

def update_prompt_text(agent_id: str, prompt_text: str):
    try:
        conn = sqlite3.connect("/data/inventory.db")
        cursor = conn.cursor()
        cursor.execute("INSERT OR REPLACE INTO agent_prompts (agent_id, prompt_text) VALUES (?, ?)", (agent_id, prompt_text))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Error updating prompt {agent_id}: {e}")

def reset_prompts_to_defaults():
    inv_default = get_disk_prompt("data/prompts/inventory_constraints_default.txt")
    proc_default = get_disk_prompt("data/prompts/procurement_constraints_default.txt")
    update_prompt_text("inventory_constraints", inv_default)
    update_prompt_text("procurement_constraints", proc_default)

def get_disk_prompt(file_path: str) -> str:
    """
    Load a prompt file from disk. Checks /data/prompts/ (Docker volume) first,
    then falls back to relative paths for local development.
    """
    # Extract just the filename for the Docker volume path
    filename = os.path.basename(file_path)
    paths_to_try = [
        os.path.join("/data/prompts", filename),         # Docker volume (primary)
        file_path,                                        # relative to CWD (local dev)
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", file_path),  # relative to script
    ]
    for path in paths_to_try:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception:
                pass
    return ""

# State
class State(rx.State):
    inventory_items: list[InventoryItem] = []
    purchase_orders: list[PurchaseOrder] = []
    
    # User edit states
    edit_stock: dict[str, str] = {}
    edit_threshold: dict[str, str] = {}
    edit_unit_cost: dict[str, str] = {}
    edit_model_year: dict[str, str] = {}
    
    # Prompt customizer state
    inventory_prompt: str = ""
    procurement_prompt: str = ""
    
    inventory_system_prompt: str = ""
    procurement_system_prompt: str = ""
    guardrails_prompt: str = ""
    
    # Constraint edit-mode toggles
    inventory_editing: bool = False
    procurement_editing: bool = False
    
    # Execution states
    auditing_status: str = "Idle" # Idle, Analyzing, Complete, Error
    procurement_status: str = "Idle" # Idle, Busy, Complete, Error
    
    audit_report: str = ""
    order_id: str = ""
    order_summary: str = ""
    
    # Detail Modal state
    po_details_open: bool = False
    po_text: str = ""
    po_created_at: str = ""
    po_order_id: str = ""
    
    audit_report_open: bool = False
    
    def open_audit_report(self):
        self.audit_report_open = True
        
    def close_audit_report(self):
        self.audit_report_open = False

    @rx.var
    def inventory_agent_model(self) -> str:
        provider_name = os.environ.get("LLM_PROVIDER", "ollama")
        if provider_name == "github":
            return "gpt-4o-mini (GitHub)"
        elif provider_name == "cerebras":
            return "zai-glm-4.7 (Cerebras)"
        elif provider_name == "ollama":
            return f"{os.environ.get('OLLAMA_MODEL', 'gemma4:e2b')} (Ollama)"
        return "Unknown"

    @rx.var
    def procurement_agent_model(self) -> str:
        provider_name = os.environ.get("LLM_PROVIDER", "ollama")
        if provider_name == "github":
            return "gpt-4o-mini (GitHub)"
        elif provider_name == "cerebras":
            return "zai-glm-4.7 (Cerebras)"
        elif provider_name == "ollama":
            return f"{os.environ.get('OLLAMA_MODEL', 'gemma4:e2b')} (Ollama)"
        return "Unknown"

    @rx.var
    def combined_inventory_prompt(self) -> str:
        """Combined prompt text shown as agent preview (system + constraints + guardrails)."""
        return f"{self.inventory_system_prompt}\n\n[Active Constraints]:\n{self.inventory_prompt}\n\n{self.guardrails_prompt}"

    def on_load(self):
        """Initial load on page load."""
        self.load_inventory()
        self.load_purchase_orders()
        self.load_prompts_from_db()
        # Start listening for background events
        return State.listen_for_events

    def load_inventory(self):
        self.inventory_items = get_inventory()

    def load_purchase_orders(self):
        self.purchase_orders = get_purchase_orders()

    def load_prompts_from_db(self):
        # Load constraints from DB; fall back to disk default if DB returns empty
        # (handles stale DBs from before seeding was fixed)
        inv = get_prompt_text("inventory_constraints")
        if not inv.strip():
            inv = get_disk_prompt("data/prompts/inventory_constraints_default.txt")
            if inv.strip():
                update_prompt_text("inventory_constraints", inv)  # seed persistently
        self.inventory_prompt = inv

        proc = get_prompt_text("procurement_constraints")
        if not proc.strip():
            proc = get_disk_prompt("data/prompts/procurement_constraints_default.txt")
            if proc.strip():
                update_prompt_text("procurement_constraints", proc)  # seed persistently
        self.procurement_prompt = proc

        self.inventory_system_prompt = get_disk_prompt("data/prompts/inventory_system_prompt.txt")
        self.procurement_system_prompt = get_disk_prompt("data/prompts/procurement_system_prompt.txt")
        self.guardrails_prompt = get_disk_prompt("data/prompts/guardrails.txt")

    @rx.event(background=True)
    async def listen_for_events(self):
        q = pubsub.subscribe()
        try:
            while True:
                payload = await q.get()
                event = payload.get("event")
                data = payload.get("data", {})
                
                async with self:
                    if event == "inventory_analyzing":
                        self.auditing_status = "Analyzing"
                        self.procurement_status = "Idle"
                        self.audit_report = ""
                        self.order_id = ""
                        self.order_summary = ""
                    elif event == "inventory_complete":
                        self.auditing_status = "Complete"
                        self.audit_report = data.get("report", "")
                        self.load_inventory()
                    elif event == "procurement_busy":
                        self.procurement_status = "Busy"
                    elif event == "procurement_complete":
                        self.procurement_status = "Complete"
                        self.order_id = data.get("order_id", "")
                        self.order_summary = data.get("summary", "")
                        self.load_purchase_orders()
                    elif event == "procurement_failed":
                        self.procurement_status = "Error"
                        self.order_summary = f"Error: {data.get('error', '')}"
        finally:
            pubsub.unsubscribe(q)

    @rx.event(background=True)
    async def run_analysis(self):
        async with self:
            self.auditing_status = "Analyzing"
            self.procurement_status = "Idle"
            self.audit_report = ""
            self.order_id = ""
            self.order_summary = ""
            
        try:
            async with httpx.AsyncClient() as client:
                await client.post("http://inventory-agent:8000/audit", timeout=600.0)
        except Exception as e:
            async with self:
                self.auditing_status = "Error"
                self.audit_report = f"Failed to connect to inventory agent: {e}"

    def view_order_details(self, order_id: str):
        po = get_order_by_id(order_id)
        if po:
            self.po_order_id = po["order_id"]
            self.po_text = po["po_text"]
            self.po_created_at = po["created_at"]
            self.po_details_open = True

    def close_po_details(self):
        self.po_details_open = False

    def set_temp_stock(self, sku: str, val: str):
        self.edit_stock[sku] = val

    def set_temp_threshold(self, sku: str, val: str):
        self.edit_threshold[sku] = val

    def set_temp_unit_cost(self, sku: str, val: str):
        self.edit_unit_cost[sku] = val

    def set_temp_model_year(self, sku: str, val: str):
        self.edit_model_year[sku] = val

    def set_inventory_prompt(self, val: str):
        self.inventory_prompt = val

    def set_procurement_prompt(self, val: str):
        self.procurement_prompt = val

    def save_inventory_prompt(self):
        """Save only inventory constraints to DB and exit edit mode."""
        update_prompt_text("inventory_constraints", self.inventory_prompt)
        self.load_prompts_from_db()
        self.inventory_editing = False

    def save_procurement_prompt(self):
        """Save only procurement constraints to DB and exit edit mode."""
        update_prompt_text("procurement_constraints", self.procurement_prompt)
        self.load_prompts_from_db()
        self.procurement_editing = False

    def reset_inventory_prompt(self):
        """Reset inventory constraints to default from disk and exit edit mode."""
        default = get_disk_prompt("data/prompts/inventory_constraints_default.txt")
        update_prompt_text("inventory_constraints", default)
        self.load_prompts_from_db()
        self.inventory_editing = False

    def reset_procurement_prompt(self):
        """Reset procurement constraints to default from disk and exit edit mode."""
        default = get_disk_prompt("data/prompts/procurement_constraints_default.txt")
        update_prompt_text("procurement_constraints", default)
        self.load_prompts_from_db()
        self.procurement_editing = False

    def toggle_inventory_edit(self):
        """Enter edit mode for inventory constraints."""
        self.inventory_editing = True

    def cancel_inventory_edit(self):
        """Cancel edits and return to read-only view (reload from DB)."""
        self.load_prompts_from_db()
        self.inventory_editing = False

    def toggle_procurement_edit(self):
        """Enter edit mode for procurement constraints."""
        self.procurement_editing = True

    def cancel_procurement_edit(self):
        """Cancel edits and return to read-only view (reload from DB)."""
        self.load_prompts_from_db()
        self.procurement_editing = False

    def save_prompts(self):
        """Save both constraints at once (kept for backward compat)."""
        update_prompt_text("inventory_constraints", self.inventory_prompt)
        update_prompt_text("procurement_constraints", self.procurement_prompt)
        self.load_prompts_from_db()

    def reset_prompts(self):
        """Reset both constraints to defaults (kept for backward compat)."""
        reset_prompts_to_defaults()
        self.load_prompts_from_db()

    def save_row(self, sku: str):
        stock_str = self.edit_stock.get(sku)
        threshold_str = self.edit_threshold.get(sku)
        cost_str = self.edit_unit_cost.get(sku)
        year_str = self.edit_model_year.get(sku)
        
        current_item = None
        for item in self.inventory_items:
            if item.sku == sku:
                current_item = item
                break
                
        if current_item is None:
            return
            
        try:
            stock = int(stock_str) if stock_str is not None else current_item.current_stock
        except ValueError:
            stock = current_item.current_stock
            
        try:
            threshold = int(threshold_str) if threshold_str is not None else current_item.reorder_point
        except ValueError:
            threshold = current_item.reorder_point

        try:
            cost = float(cost_str) if cost_str is not None else current_item.unit_cost
        except ValueError:
            cost = current_item.unit_cost

        try:
            year = int(year_str) if year_str is not None else current_item.model_year
        except ValueError:
            year = current_item.model_year
            
        try:
            conn = sqlite3.connect("/data/inventory.db")
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE inventory SET current_stock = ?, reorder_point = ?, unit_cost = ?, model_year = ? WHERE sku = ?",
                (stock, threshold, cost, year, sku)
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Error saving row {sku}: {e}")
            
        self.load_inventory()

    def delete_purchase_order(self, order_id: str):
        try:
            conn = sqlite3.connect("/data/inventory.db")
            cursor = conn.cursor()
            cursor.execute("DELETE FROM purchase_orders WHERE order_id = ?", (order_id,))
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Error deleting PO {order_id}: {e}")
        self.load_purchase_orders()

# Layout Components
def inventory_table_row(item: InventoryItem):
    # Determine deficit and low status using rx.cond
    is_low = item.current_stock <= item.reorder_point
    
    status_badge = rx.cond(
        is_low,
        rx.badge("Low Stock", color_scheme="red", variant="solid"),
        rx.badge("Healthy", color_scheme="green", variant="surface")
    )
    
    deficit_val = rx.cond(
        is_low,
        item.reorder_point - item.current_stock,
        0
    )
    
    deficit_color = rx.cond(
        is_low,
        "red",
        "slate"
    )
    
    return rx.table.row(
        rx.table.cell(item.sku, font_weight="semibold"),
        rx.table.cell(item.product_name),
        rx.table.cell(
            rx.input(
                default_value=item.current_stock.to(str),
                on_change=lambda val: State.set_temp_stock(item.sku, val),
                width="65px",
                size="1",
                variant="surface",
            )
        ),
        rx.table.cell(
            rx.input(
                default_value=item.reorder_point.to(str),
                on_change=lambda val: State.set_temp_threshold(item.sku, val),
                width="65px",
                size="1",
                variant="surface",
            )
        ),
        rx.table.cell(
            rx.input(
                default_value=item.unit_cost.to(str),
                on_change=lambda val: State.set_temp_unit_cost(item.sku, val),
                width="70px",
                size="1",
                variant="surface",
            )
        ),
        rx.table.cell(
            rx.input(
                default_value=item.model_year.to(str),
                on_change=lambda val: State.set_temp_model_year(item.sku, val),
                width="70px",
                size="1",
                variant="surface",
            )
        ),
        rx.table.cell(deficit_val.to(str), color=deficit_color),
        rx.table.cell(item.supplier_id),
        rx.table.cell(status_badge),
        rx.table.cell(
            rx.button(
                rx.icon("save"),
                size="1",
                variant="soft",
                color_scheme="violet",
                on_click=lambda: State.save_row(item.sku),
            )
        ),
    )

def purchase_order_item(po: PurchaseOrder):
    return rx.flex(
        rx.flex(
            rx.text(po.order_id, font_weight="bold", color="violet"),
            rx.flex(
                rx.text("Created: ", size="1", color="slate"),
                rx.moment(po.created_at, format="YYYY-MM-DD HH:mm:ss", size="1", color="slate"),
                spacing="1",
            ),
            direction="column",
            spacing="1",
        ),
        rx.flex(
            rx.button(
                "View PO Details",
                size="1",
                variant="outline",
                on_click=lambda: State.view_order_details(po.order_id),
            ),
            rx.button(
                rx.icon("trash-2"),
                size="1",
                variant="ghost",
                color_scheme="red",
                on_click=lambda: State.delete_purchase_order(po.order_id),
            ),
            spacing="2",
            align="center",
        ),
        width="100%",
        justify="between",
        align="center",
        padding_y="3",
        border_bottom="1px solid rgba(255,255,255,0.05)",
    )

def po_details_modal() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            rx.dialog.title(f"Purchase Order: {State.po_order_id}"),
            rx.dialog.description(
                "Created At: ",
                rx.cond(
                    State.po_created_at != "",
                    rx.moment(State.po_created_at, format="YYYY-MM-DD HH:mm:ss"),
                    "N/A"
                )
            ),
            rx.box(
                rx.markdown(State.po_text),
                padding="4",
                bg="rgba(0, 0, 0, 0.3)",
                border_radius="md",
                max_height="500px",
                overflow_y="auto",
                margin_top="4",
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button("Close", on_click=State.close_po_details, variant="soft")
                ),
                justify="end",
                margin_top="4",
            ),
        ),
        open=State.po_details_open,
    )

def audit_report_modal() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            rx.dialog.title("Inventory Audit Report"),
            rx.box(
                rx.markdown(State.audit_report),
                padding="4",
                bg="rgba(0, 0, 0, 0.3)",
                border_radius="md",
                max_height="500px",
                overflow_y="auto",
                margin_top="4",
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button("Close", on_click=State.close_audit_report, variant="soft")
                ),
                justify="end",
                margin_top="4",
            ),
        ),
        open=State.audit_report_open,
    )

def index() -> rx.Component:
    header = rx.flex(
        rx.heading("Agentic Inventory Replenishment", size="8", weight="bold", color="violet"),
        rx.text("Multi-agent autonomous stock monitoring and procurement constraints planner.", color="slate", size="3"),
        direction="column",
        spacing="1",
        margin_bottom="8",
    )
    
    left_panel = rx.flex(
        # Inventory Card
        rx.card(
            rx.heading("Current Warehouse Stock", size="4", margin_bottom="4"),
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        rx.table.column_header_cell("SKU"),
                        rx.table.column_header_cell("Product Name"),
                        rx.table.column_header_cell("Stock"),
                        rx.table.column_header_cell("Threshold"),
                        rx.table.column_header_cell("Unit Cost ($)"),
                        rx.table.column_header_cell("Model Year"),
                        rx.table.column_header_cell("Deficit"),
                        rx.table.column_header_cell("Supplier"),
                        rx.table.column_header_cell("Status"),
                        rx.table.column_header_cell("Actions"),
                    )
                ),
                rx.table.body(
                    rx.foreach(State.inventory_items, inventory_table_row)
                ),
                variant="ghost",
            ),
            width="100%",
            padding="4",
        ),
        # Purchase Orders history card
        rx.card(
            rx.heading("Purchase Order Logs (DB)", size="4", margin_bottom="2"),
            rx.box(
                rx.foreach(State.purchase_orders, purchase_order_item),
                max_height="250px",
                overflow_y="auto",
            ),
            width="100%",
            padding="4",
        ),
        direction="column",
        spacing="5",
        flex="2",
    )
    
    right_panel = rx.flex(
        # Replenishment Controller Card
        rx.card(
            rx.flex(
                rx.icon("bot", size=18, color="violet"),
                rx.heading("Replenishment Controller", size="4"),
                spacing="2",
                align="center",
                margin_bottom="2",
            ),
            rx.text("Trigger the multi-agent pipeline to audit inventory and replenishment needs.", size="1", color="slate", margin_bottom="4"),
            rx.button(
                "Run Replenishment Analysis",
                size="4",
                variant="solid",
                color_scheme="violet",
                width="100%",
                on_click=State.run_analysis,
                disabled=(State.auditing_status == "Analyzing") | (State.procurement_status == "Busy"),
            ),
            width="100%",
            padding="4",
        ),
        # Flow arrow: Controller → Inventory Auditor
        rx.flex(
            rx.flex(
                rx.box(width="1px", height="12px", bg="rgba(139,92,246,0.4)"),
                rx.icon("chevron-down", size=16, color="rgba(139,92,246,0.8)"),
                rx.box(width="1px", height="12px", bg="rgba(139,92,246,0.4)"),
                direction="column",
                align="center",
            ),
            justify="center",
            width="100%",
        ),
        # ─── Inventory Auditor Agent Card (glows when active) ───
        rx.card(
            # --- Agent header ---
            rx.flex(
                rx.avatar(fallback="IA", variant="soft", color_scheme="violet", size="3"),
                rx.flex(
                    rx.heading("Inventory Auditor Agent", size="4"),
                    rx.text(f"Model: {State.inventory_agent_model}", size="1", color="slate"),
                    rx.flex(
                        rx.cond(
                            State.auditing_status == "Analyzing",
                            rx.flex(rx.spinner(size="1"), rx.text("Analyzing...", size="1", color="violet"), spacing="1", align="center"),
                            rx.cond(
                                State.auditing_status == "Complete",
                                rx.flex(rx.icon("check", size=14, color="green"), rx.text("Completed", size="1", color="green"), spacing="1", align="center"),
                                rx.cond(
                                    State.auditing_status == "Error",
                                    rx.flex(rx.icon("x", size=14, color="red"), rx.text("Error", size="1", color="red"), spacing="1", align="center"),
                                    rx.text("Idle", size="1", color="slate")
                                )
                            )
                        ),
                    ),
                    direction="column",
                    spacing="1",
                ),
                spacing="3",
                align="center",
                margin_bottom="4",
            ),
            # --- Constraints: read-only view or edit mode ---
            rx.flex(
                rx.icon("sliders-horizontal", size=14, color="violet"),
                rx.text("Active Constraints", font_weight="semibold", size="2", color="violet"),
                rx.spacer(),
                # Pencil icon only shown in read-only mode
                rx.cond(
                    ~State.inventory_editing,
                    rx.icon_button(
                        rx.icon("pencil", size=14),
                        size="1",
                        variant="ghost",
                        color_scheme="violet",
                        on_click=State.toggle_inventory_edit,
                        cursor="pointer",
                    ),
                ),
                spacing="2",
                align="center",
                width="100%",
                margin_bottom="2",
            ),
            # Read-only view
            rx.cond(
                ~State.inventory_editing,
                rx.box(
                    rx.text(
                        State.inventory_prompt,
                        size="1",
                        white_space="pre-wrap",
                        font_family="monospace",
                        color="slate",
                    ),
                    padding="3",
                    bg="rgba(0,0,0,0.2)",
                    border="1px solid rgba(255,255,255,0.06)",
                    border_radius="md",
                    width="100%",
                    min_height="60px",
                ),
                # Edit mode
                rx.flex(
                    rx.text_area(
                        value=State.inventory_prompt,
                        on_change=State.set_inventory_prompt,
                        placeholder="Enter constraint rules...",
                        height="120px",
                        variant="surface",
                        width="100%",
                    ),
                    rx.flex(
                        rx.flex(
                            rx.icon("lock", size=12, color="slate"),
                            rx.text("Guardrails grounding: active & locked", size="1", color="slate"),
                            spacing="1",
                            align="center",
                        ),
                        rx.flex(
                            rx.button(
                                "Reset to Default",
                                variant="soft",
                                color_scheme="gray",
                                size="1",
                                on_click=State.reset_inventory_prompt,
                            ),
                            rx.button(
                                "Cancel",
                                variant="outline",
                                color_scheme="gray",
                                size="1",
                                on_click=State.cancel_inventory_edit,
                            ),
                            rx.button(
                                "Save",
                                variant="solid",
                                color_scheme="violet",
                                size="1",
                                on_click=State.save_inventory_prompt,
                            ),
                            spacing="2",
                        ),
                        justify="between",
                        align="center",
                        width="100%",
                        margin_top="2",
                    ),
                    direction="column",
                    spacing="1",
                    width="100%",
                ),
            ),
            # --- Output link ---
            rx.cond(
                State.audit_report != "",
                rx.flex(
                    rx.button(
                        rx.icon("file-text", size=14),
                        "View Audit Report",
                        size="1",
                        variant="soft",
                        color_scheme="violet",
                        on_click=State.open_audit_report,
                        margin_top="3",
                    ),
                    justify="end",
                    width="100%",
                )
            ),
            width="100%",
            padding="4",
            # Glow when actively analyzing
            border=rx.cond(
                State.auditing_status == "Analyzing",
                "1px solid rgba(139,92,246,0.9)",
                "1px solid rgba(255,255,255,0.06)",
            ),
            box_shadow=rx.cond(
                State.auditing_status == "Analyzing",
                "0 0 18px rgba(139,92,246,0.45)",
                "none",
            ),
        ),
        # Flow arrow: Inventory Auditor → Procurement Planner
        rx.flex(
            rx.flex(
                rx.box(width="1px", height="12px", bg="rgba(139,92,246,0.4)"),
                rx.icon("chevron-down", size=16, color="rgba(139,92,246,0.8)"),
                rx.box(width="1px", height="12px", bg="rgba(139,92,246,0.4)"),
                direction="column",
                align="center",
            ),
            justify="center",
            width="100%",
        ),
        # ─── Procurement Planner Agent Card (glows when active) ───
        rx.card(
            # --- Agent header ---
            rx.flex(
                rx.avatar(fallback="PP", variant="soft", color_scheme="violet", size="3"),
                rx.flex(
                    rx.heading("Procurement Planner Agent", size="4"),
                    rx.text(f"Model: {State.procurement_agent_model}", size="1", color="slate"),
                    rx.flex(
                        rx.cond(
                            State.procurement_status == "Busy",
                            rx.flex(rx.spinner(size="1"), rx.text("Planning...", size="1", color="violet"), spacing="1", align="center"),
                            rx.cond(
                                State.procurement_status == "Complete",
                                rx.flex(rx.icon("check", size=14, color="green"), rx.text("Completed", size="1", color="green"), spacing="1", align="center"),
                                rx.cond(
                                    State.procurement_status == "Error",
                                    rx.flex(rx.icon("x", size=14, color="red"), rx.text("Error", size="1", color="red"), spacing="1", align="center"),
                                    rx.text("Idle", size="1", color="slate")
                                )
                            )
                        ),
                    ),
                    direction="column",
                    spacing="1",
                ),
                spacing="3",
                align="center",
                margin_bottom="4",
            ),
            # --- Constraints: read-only view or edit mode ---
            rx.flex(
                rx.icon("sliders-horizontal", size=14, color="violet"),
                rx.text("Active Constraints", font_weight="semibold", size="2", color="violet"),
                rx.spacer(),
                # Pencil icon only shown in read-only mode
                rx.cond(
                    ~State.procurement_editing,
                    rx.icon_button(
                        rx.icon("pencil", size=14),
                        size="1",
                        variant="ghost",
                        color_scheme="violet",
                        on_click=State.toggle_procurement_edit,
                        cursor="pointer",
                    ),
                ),
                spacing="2",
                align="center",
                width="100%",
                margin_bottom="2",
            ),
            # Read-only view
            rx.cond(
                ~State.procurement_editing,
                rx.box(
                    rx.text(
                        State.procurement_prompt,
                        size="1",
                        white_space="pre-wrap",
                        font_family="monospace",
                        color="slate",
                    ),
                    padding="3",
                    bg="rgba(0,0,0,0.2)",
                    border="1px solid rgba(255,255,255,0.06)",
                    border_radius="md",
                    width="100%",
                    min_height="60px",
                ),
                # Edit mode
                rx.flex(
                    rx.text_area(
                        value=State.procurement_prompt,
                        on_change=State.set_procurement_prompt,
                        placeholder="Enter constraint rules...",
                        height="120px",
                        variant="surface",
                        width="100%",
                    ),
                    rx.flex(
                        rx.flex(
                            rx.icon("lock", size=12, color="slate"),
                            rx.text("Guardrails grounding: active & locked", size="1", color="slate"),
                            spacing="1",
                            align="center",
                        ),
                        rx.flex(
                            rx.button(
                                "Reset to Default",
                                variant="soft",
                                color_scheme="gray",
                                size="1",
                                on_click=State.reset_procurement_prompt,
                            ),
                            rx.button(
                                "Cancel",
                                variant="outline",
                                color_scheme="gray",
                                size="1",
                                on_click=State.cancel_procurement_edit,
                            ),
                            rx.button(
                                "Save",
                                variant="solid",
                                color_scheme="violet",
                                size="1",
                                on_click=State.save_procurement_prompt,
                            ),
                            spacing="2",
                        ),
                        justify="between",
                        align="center",
                        width="100%",
                        margin_top="2",
                    ),
                    direction="column",
                    spacing="1",
                    width="100%",
                ),
            ),
            # --- Output link ---
            rx.cond(
                State.order_id != "",
                rx.flex(
                    rx.button(
                        rx.icon("file-check", size=14),
                        f"View PO ({State.order_id})",
                        size="1",
                        variant="soft",
                        color_scheme="green",
                        on_click=lambda: State.view_order_details(State.order_id),
                        margin_top="3",
                    ),
                    justify="end",
                    width="100%",
                )
            ),
            width="100%",
            padding="4",
            # Glow when actively planning
            border=rx.cond(
                State.procurement_status == "Busy",
                "1px solid rgba(139,92,246,0.9)",
                "1px solid rgba(255,255,255,0.06)",
            ),
            box_shadow=rx.cond(
                State.procurement_status == "Busy",
                "0 0 18px rgba(139,92,246,0.45)",
                "none",
            ),
        ),
        direction="column",
        spacing="5",
        flex="1.2",
    )
    
    return rx.box(
        rx.flex(
            header,
            rx.flex(
                left_panel,
                right_panel,
                spacing="6",
                direction=rx.breakpoints(
                    {"initial": "column", "md": "row"}
                ),
                width="100%",
                margin_top="6",
            ),
            direction="column",
            width="100%",
        ),
        po_details_modal(),
        audit_report_modal(),
        padding="6",
        background="radial-gradient(circle at 10% 20%, rgba(18, 10, 43, 1) 0%, rgba(5, 5, 10, 1) 90%)",
        min_height="100vh",
        color="white",
        font_family="Outfit, Inter, sans-serif",
    )

api_app = FastAPI()

# Custom FastAPI endpoints for SSE and Agent Notifications
@api_app.post("/notify")
async def notify(payload: dict):
    await pubsub.publish(payload)
    return {"status": "success"}

@api_app.get("/sse")
async def sse(request: Request):
    q = pubsub.subscribe()
    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=1.0)
                    event_type = payload.get("event", "message")
                    event_data = json.dumps(payload.get("data", {}))
                    yield f"event: {event_type}\ndata: {event_data}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            pubsub.unsubscribe(q)
    return StreamingResponse(event_generator(), media_type="text/event-stream")

app = rx.App(
    theme=rx.theme(
        appearance="dark",
        accent_color="violet",
    ),
    api_transformer=api_app
)
app.add_page(index, on_load=State.on_load)
