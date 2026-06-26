import asyncio
import json
import os
import sqlite3
from contextlib import asynccontextmanager
from typing import List, Dict, Any, TypedDict

import httpx
from fastapi import FastAPI, HTTPException
from langgraph.graph import StateGraph, END
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage, AIMessage
from langchain_core.tools import tool
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from src.telemetry import init_telemetry
from src.config import get_chat_model
from src.database import init_db

# Initialize Telemetry (Tracer & Logger)
tracer, logger = init_telemetry("inventory_agent")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure database is set up and seeded on startup
    logger.info("Starting Inventory Agent: setting up sqlite inventory database...")
    try:
        init_db()
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
    yield

app = FastAPI(title="Inventory Auditor Service", lifespan=lifespan)

# Helper to fetch prompts from database
def get_prompt_from_db(agent_id: str) -> str:
    try:
        conn = sqlite3.connect("/data/inventory.db")
        cursor = conn.cursor()
        cursor.execute("SELECT prompt_text FROM agent_prompts WHERE agent_id = ?", (agent_id,))
        row = cursor.fetchone()
        conn.close()
        return row[0] if row else ""
    except Exception as e:
        logger.warning(f"Failed to fetch prompt '{agent_id}' from DB: {e}")
        return ""

def load_guardrails() -> str:
    """Load read-only guardrails.txt from disk (Docker volume: /data/prompts/)."""
    return _load_prompt_file("guardrails.txt")

def _load_prompt_file(file_name: str) -> str:
    """Load a prompt file. Checks /data/prompts/ (Docker volume) first."""
    paths_to_try = [
        os.path.join("/data/prompts", file_name),
        os.path.join("data/prompts", file_name),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data/prompts", file_name),
    ]
    for path in paths_to_try:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception as e:
                logger.warning(f"Error reading prompt file {file_name}: {e}")
    return ""

def load_system_prompt(file_name: str) -> str:
    return _load_prompt_file(file_name)

@tool
async def get_audit_constraints() -> str:
    """
    Query the database for the active inventory auditing constraint rules.
    """
    with tracer.start_as_current_span("tool_run") as span:
        span.set_attribute("tool.name", "get_audit_constraints")
        constraints = get_prompt_from_db("inventory_constraints")
        span.set_attribute("inventory.constraints", constraints)
        logger.info("Retrieved active inventory constraints from DB via tool.")
        return constraints

@tool
async def check_warehouse_stock() -> str:
    """
    Query the warehouse database for items that are low in stock (current_stock <= reorder_point).
    Returns a JSON string listing all low-stock items including unit cost and model year.
    """
    with tracer.start_as_current_span("tool_run") as span:
        span.set_attribute("tool.name", "check_warehouse_stock")
        
        def _query_db():
            conn = sqlite3.connect("/data/inventory.db")
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            # Retrieve all low-stock items (fuzziness check will be performed by LLM)
            cursor.execute(
                "SELECT sku, product_name, current_stock, reorder_point, supplier_id, unit_cost, model_year "
                "FROM inventory WHERE current_stock <= reorder_point"
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(r) for r in rows]

        try:
            items = await asyncio.to_thread(_query_db)
            
            # Tag OTel spans with inventory metadata
            skus = [x["sku"] for x in items]
            span.set_attribute("inventory.skus", skus)
            if skus:
                span.set_attribute("inventory.sku", skus[0])
                
            res_str = json.dumps(items)
            logger.info(f"check_warehouse_stock tool run complete. Found {len(items)} items below threshold.")
            return res_str
        except Exception as e:
            logger.error(f"Database query error in check_warehouse_stock: {e}")
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            raise e

@tool
async def submit_audit_report(replenish_skus: List[str], report_summary_markdown: str) -> str:
    """
    Call this tool to submit the final inventory audit report and the list of SKUs selected for replenishment.
    Only submit SKUs that satisfy the active constraints (e.g. model year not older than 2 years from 2026).
    """
    return f"Successfully submitted report for SKUs: {replenish_skus}"

# LangGraph Graph State Definition
class AuditorState(TypedDict):
    messages: List[BaseMessage]
    low_stock_items: List[Dict[str, Any]]
    selected_skus: List[str]
    final_report: str

# LangGraph Node Definition
async def auditor_agent_node(state: AuditorState) -> Dict[str, Any]:
    with tracer.start_as_current_span("agent_node_run") as span:
        span.set_attribute("agent.name", "inventory_auditor")
        logger.info("Auditor node executing: scanning inventory...")
        
        system_prompt = load_system_prompt("inventory_system_prompt.txt")
        guardrails = load_guardrails()
        full_prompt = f"{system_prompt}\n\n{guardrails}"
        
        messages = state["messages"]
        if not messages:
            messages = [
                SystemMessage(content=full_prompt),
                HumanMessage(content="Please audit the warehouse stock. Scan the stock first, filter SKUs based on constraints, and then submit the final report.")
            ]
            
        try:
            model = get_chat_model()
            tools = [check_warehouse_stock, get_audit_constraints, submit_audit_report]
            model_with_tools = model.bind_tools(tools)
            response = await model_with_tools.ainvoke(messages)
            msg = response
        except Exception as e:
            logger.error(f"Failed to invoke model in inventory auditor node: {e}")
            msg = AIMessage(content=f"Error running model: {e}")
            
        return {
            "messages": messages + [msg]
        }

async def auditor_tools_node(state: AuditorState) -> Dict[str, Any]:
    last_message = state["messages"][-1]
    new_messages = []
    final_report = state.get("final_report", "")
    selected_skus = state.get("selected_skus", [])
    
    if isinstance(last_message, AIMessage):
        for tool_call in last_message.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call["args"]
            tool_id = tool_call["id"]
            
            if tool_name == "check_warehouse_stock":
                res = await check_warehouse_stock.ainvoke(tool_args)
                new_messages.append(ToolMessage(content=res, tool_call_id=tool_id))
            elif tool_name == "get_audit_constraints":
                res = await get_audit_constraints.ainvoke(tool_args)
                new_messages.append(ToolMessage(content=res, tool_call_id=tool_id))
            elif tool_name == "submit_audit_report":
                res = await submit_audit_report.ainvoke(tool_args)
                new_messages.append(ToolMessage(content=res, tool_call_id=tool_id))
                selected_skus = tool_args.get("replenish_skus", [])
                final_report = tool_args.get("report_summary_markdown", "")
                
    return {
        "messages": state["messages"] + new_messages,
        "selected_skus": selected_skus,
        "final_report": final_report
    }

def should_continue(state: AuditorState) -> str:
    last_message = state["messages"][-1]
    if isinstance(last_message, AIMessage) and last_message.tool_calls:
        return "tools"
    return END

# Construct the Inventory Auditor workflow
workflow = StateGraph(AuditorState)  # type: ignore[arg-type]
workflow.add_node("auditor", auditor_agent_node)
workflow.add_node("tools", auditor_tools_node)
workflow.set_entry_point("auditor")
workflow.add_conditional_edges("auditor", should_continue, {"tools": "tools", END: END})
workflow.add_edge("tools", "auditor")
auditor_graph = workflow.compile()

async def send_status_notification(event: str, data: dict = None):
    url = "http://reflex-app:8002/notify"
    try:
        async with httpx.AsyncClient() as client:
            await client.post(url, json={"event": event, "data": data or {}}, timeout=5.0)
    except Exception as e:
        logger.warning(f"Failed to send status notification to Reflex: {e}")

@app.post("/audit")
async def audit_warehouse():
    """
    Runs the Inventory Auditor LangGraph, compiles the audit report,
    and posts low-stock item details to the Procurement Manager.
    """
    with tracer.start_as_current_span("audit_inventory_request") as root_span:
        logger.info("Executing POST /audit...")
        
        await send_status_notification("inventory_analyzing")
        
        initial_state = {
            "messages": [],
            "low_stock_items": [],
            "selected_skus": [],
            "final_report": ""
        }
        
        # Execute the Auditor LangGraph Workflow
        result = await auditor_graph.ainvoke(initial_state)
        
        # Load all low-stock items from db to obtain full metadata dictionary
        all_low_items_json = await check_warehouse_stock.ainvoke({})
        try:
            all_low_items = json.loads(all_low_items_json)
        except Exception:
            all_low_items = []
            
        # Filter items based on the SKUs selected by the AI agent
        selected_skus = result.get("selected_skus", [])
        low_items = [item for item in all_low_items if item["sku"] in selected_skus]
            
        report_content = result.get("final_report", "")
        if not report_content and result["messages"]:
            report_content = result["messages"][-1].content
            
        await send_status_notification("inventory_complete", {"report": report_content, "items": low_items})
        
        procurement_url = "http://procurement-agent:8001/process_replenishment"
        procurement_result = {}
        
        await send_status_notification("procurement_busy")
        
        # Post request to the Procurement Manager service
        with tracer.start_as_current_span("inter_container_http_request") as http_span:
            http_span.set_attribute("http.url", procurement_url)
            http_span.set_attribute("http.method", "POST")
            
            if low_items:
                skus = [x["sku"] for x in low_items if "sku" in x]
                http_span.set_attribute("inventory.skus", skus)
                if skus:
                    http_span.set_attribute("inventory.sku", skus[0])
                    
            try:
                logger.info(f"Forwarding {len(low_items)} low items to Procurement Manager: {procurement_url}")
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        procurement_url,
                        json={"items": low_items},
                        timeout=600.0
                    )
                    response.raise_for_status()
                    procurement_result = response.json()
                    http_span.set_attribute("http.status_code", response.status_code)
                    logger.info("Procurement Manager responded successfully.")
            except Exception as e:
                logger.error(f"Failed to post to Procurement service: {e}")
                http_span.record_exception(e)
                http_span.set_status(trace.StatusCode.ERROR, str(e))
                await send_status_notification("procurement_failed", {"error": str(e)})
                raise HTTPException(
                    status_code=500,
                    detail=f"Error sending request to Procurement Manager at {procurement_url}: {e}"
                )
                
        await send_status_notification("procurement_complete", {
            "order_id": procurement_result.get("order_id", ""),
            "summary": procurement_result.get("summary", "")
        })
        
        return {
            "status": "success",
            "audit_report": report_content,
            "procurement_response": procurement_result
        }

# Instrument the FastAPI app for trace collection
FastAPIInstrumentor.instrument_app(app)
