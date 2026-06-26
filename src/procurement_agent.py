import asyncio
import json
import logging
import os
import sqlite3
import time
import uuid
from typing import List, Dict, Any, TypedDict

from fastapi import FastAPI, HTTPException
from langgraph.graph import StateGraph, END
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from src.telemetry import init_telemetry
from src.config import get_chat_model

# Initialize Telemetry (Tracer & Logger)
tracer, logger = init_telemetry("procurement_agent")

app = FastAPI(title="Procurement Manager Service")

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

def load_guardrails() -> str:
    """Load read-only guardrails grounding file."""
    return _load_prompt_file("guardrails.txt")

def load_system_prompt(file_name: str) -> str:
    return _load_prompt_file(file_name)

@tool
async def get_procurement_constraints() -> str:
    """
    Query the database for active procurement constraint rules.
    """
    with tracer.start_as_current_span("tool_run") as span:
        span.set_attribute("tool.name", "get_procurement_constraints")
        constraints = get_prompt_from_db("procurement_constraints")
        span.set_attribute("procurement.constraints", constraints)
        logger.info("Retrieved active procurement constraints from DB via tool.")
        return constraints



@tool
async def write_purchase_order(markdown_text: str) -> str:
    """
    Write the purchase order in Markdown format to the database.
    Generates a unique purchase order ID and saves the PO text.
    """
    with tracer.start_as_current_span("tool_run") as span:
        span.set_attribute("tool.name", "write_purchase_order")
        
        db_path = "/data/inventory.db"
        order_id = f"po_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        
        try:
            def _write_db():
                conn = sqlite3.connect(db_path)
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO purchase_orders (order_id, po_text) VALUES (?, ?);",
                    (order_id, markdown_text)
                )
                conn.commit()
                conn.close()
                
            await asyncio.to_thread(_write_db)
            
            span.set_attribute("po.order_id", order_id)
            msg = f"SUCCESS: {order_id}"
            logger.info(f"Purchase order successfully saved to database with ID: {order_id}")
            return msg
        except Exception as e:
            logger.error(f"Failed to save purchase order to database: {e}")
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            raise e


# LangGraph State Definition
class ProcurementState(TypedDict):
    messages: List[BaseMessage]
    low_items: List[Dict[str, Any]]
    po_written: bool
    order_id: str

# Agent Node
async def procurement_agent_node(state: ProcurementState) -> Dict[str, Any]:
    with tracer.start_as_current_span("agent_node_run") as span:
        span.set_attribute("agent.name", "procurement_manager")
        
        low_items = state["low_items"]
        if low_items:
            skus = [x["sku"] for x in low_items if "sku" in x]
            span.set_attribute("inventory.skus", skus)
            if skus:
                span.set_attribute("inventory.sku", skus[0])
                
        logger.info("Procurement Agent running...")
        
        try:
            # Load ChatOpenAI model and bind the tools
            model = get_chat_model()
            tools = [get_procurement_constraints, write_purchase_order]
            model_with_tools = model.bind_tools(tools)
        except Exception as e:
            logger.error(f"Procurement LLM configuration failure: {e}")
            raise e
            
        system_prompt_disk = load_system_prompt("procurement_system_prompt.txt")
        guardrails = load_guardrails()
        system_prompt = f"{system_prompt_disk}\n\n{guardrails}"
        
        if not state["messages"]:
            items_json = json.dumps(low_items, indent=2)
            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=f"Here is the list of low stock items to process:\n{items_json}")
            ]
        else:
            messages = state["messages"]
            
        response = await model_with_tools.ainvoke(messages)
        return {"messages": messages + [response]}

# Tools Node
async def procurement_tools_node(state: ProcurementState) -> Dict[str, Any]:
    last_message = state["messages"][-1]
    new_messages = []
    po_written = state.get("po_written", False)
    order_id = state.get("order_id", "")
    
    if isinstance(last_message, AIMessage):
        for tool_call in last_message.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call["args"]
            tool_id = tool_call["id"]
            
            if tool_name == "get_procurement_constraints":
                res = await get_procurement_constraints.ainvoke(tool_args)
                new_messages.append(ToolMessage(content=res, tool_call_id=tool_id))
            elif tool_name == "write_purchase_order":
                res = await write_purchase_order.ainvoke(tool_args)
                new_messages.append(ToolMessage(content=res, tool_call_id=tool_id))
                po_written = True
                if res.startswith("SUCCESS: "):
                    order_id = res.split("SUCCESS: ")[1]
            
    return {"messages": state["messages"] + new_messages, "po_written": po_written, "order_id": order_id}

def should_continue(state: ProcurementState) -> str:
    last_message = state["messages"][-1]
    if isinstance(last_message, AIMessage) and last_message.tool_calls:
        return "tools"
    return END

# Build the LangGraph
workflow = StateGraph(ProcurementState)  # type: ignore[arg-type]
workflow.add_node("agent", procurement_agent_node)
workflow.add_node("tools", procurement_tools_node)
workflow.set_entry_point("agent")
workflow.add_conditional_edges("agent", should_continue, {"tools": "tools", END: END})
workflow.add_edge("tools", "agent")
procurement_graph = workflow.compile()

@app.post("/process_replenishment")
async def process_replenishment(payload: Dict[str, Any]):
    """
    Accepts low stock item details, runs the Procurement Manager LangGraph to check
    constraints, determine order quantities, and write the purchase order markdown.
    """
    with tracer.start_as_current_span("process_replenishment_workflow") as span:
        low_items = payload.get("items", [])
        span.set_attribute("inventory.items_count", len(low_items))
        if low_items:
            skus = [x["sku"] for x in low_items if "sku" in x]
            span.set_attribute("inventory.skus", skus)
            if skus:
                span.set_attribute("inventory.sku", skus[0])
                
        logger.info(f"Procurement service processing replenishment for {len(low_items)} items...")
        
        initial_state = {
            "messages": [],
            "low_items": low_items,
            "po_written": False,
            "order_id": ""
        }
        
        try:
            result = await procurement_graph.ainvoke(initial_state)
            summary = result["messages"][-1].content if result["messages"] else "No response generated."
            po_written = result.get("po_written", False)
            order_id = result.get("order_id", "")
            
            logger.info("Procurement replenishment run completed.")
            return {
                "status": "success",
                "po_written": po_written,
                "order_id": order_id,
                "summary": summary
            }
        except Exception as e:
            logger.error(f"Error in replenishment run: {e}")
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            raise HTTPException(status_code=500, detail=f"Failed to process replenishment: {e}")

# Instrument the FastAPI app for trace collection
FastAPIInstrumentor.instrument_app(app)
