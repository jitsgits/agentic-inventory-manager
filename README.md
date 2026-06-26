# 🤖 Agentic Inventory Replenishment System

An **autonomous, multi-agent supply chain automation system** that continuously monitors warehouse stock levels, applies configurable business constraints, and automatically generates purchase orders — all without human intervention.

## 📺 Demo

> Click the screenshot below to watch the full demo on YouTube.

[![Demo Screenshot](images/demo-screenshot.png)](https://youtu.be/7GU8KkKIYH4)

---

## 🌟 Overview

This system answers a common real-world problem: *How do you keep warehouse shelves stocked without a team of purchasing staff manually tracking inventory and chasing suppliers every day?*

The application deploys two specialised AI agents that work together in a pipeline:

1. **Inventory Auditor Agent** — Scans the warehouse database for low-stock items, applies configurable constraint rules (e.g. skip items older than 2 model years), and compiles a structured audit report.
2. **Procurement Manager Agent** — Receives the audit results, looks up per-supplier bulk order rules, optimises order quantities to minimise cost, and writes a fully-formed purchase order in Markdown to the database.

A **Reflex-powered dashboard** ties everything together, letting operations staff:
- View real-time inventory levels with inline editing
- Trigger the full replenishment workflow with one click
- Read generated audit reports and purchase orders in modals — no page navigation needed
- Tune agent behaviour through plain-English constraints in the UI — no code changes required

---

## ✨ Key Features

| Feature | Detail |
|---|---|
| **Fully autonomous agents** | No human-in-the-loop; agents plan, reason, and act end-to-end |
| **Natural language constraints** | Business rules edited as plain English in the dashboard, injected at runtime |
| **Multi-agent coordination** | Inventory auditor hands off to procurement manager via HTTP |
| **Pluggable LLM provider** | Switch between Cerebras, GitHub Models (GPT-4o-mini), or Ollama with one env var |
| **OpenTelemetry observability** | Every tool call, agent loop, and inter-service HTTP request is traced and logged |
| **Reactive dashboard** | Live status updates pushed to the UI via Reflex state events |
| **Docker Compose deployment** | Three isolated containers from a single `docker compose up` |

---

## 🚀 Quick Start

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) with Compose v2
- An LLM API key (Cerebras, GitHub Models PAT, or a local [Ollama](https://ollama.ai) installation)

### 1. Clone the repo

```bash
git clone https://github.com/jitsgits/agentic-inventory-manager.git
cd agentic-inventory-manager
```

### 2. Provide your API credentials

Create credential files in the project root (they are git-ignored):

```bash
# For Cerebras (default)
echo "your-cerebras-api-key" > .cerebras_key

# For GitHub Models
echo "your-github-pat" > .github_models_pat
```

### 3. Choose your LLM provider

Set the `LLM_PROVIDER` environment variable before running Compose:

```bash
# Cerebras (default — fast cloud inference)
export LLM_PROVIDER=cerebras

# GitHub Models (gpt-4o-mini via Azure Inference)
export LLM_PROVIDER=github

# Ollama (fully local — requires Ollama Desktop running on the host)
export LLM_PROVIDER=ollama
export OLLAMA_MODEL=llama3.2:3b
```

### 4. Start the application

```bash
docker compose up --build
```

| Service | URL |
|---|---|
| Dashboard (Reflex frontend) | http://localhost:3000 |
| Inventory Auditor API | http://localhost:8000/docs |
| Procurement Manager API | http://localhost:8001/docs |

### 5. Trigger a replenishment run

Open the dashboard and click **"Run Replenishment"**, or call the API directly:

```bash
curl -X POST http://localhost:8000/audit
```

---

## 🏗️ Architecture

### Container Composition

![Container Composition](images/container-composition.png)

```
┌─────────────────────────────────────────────────────────────────────┐
│  Docker Compose Network                                             │
│                                                                     │
│  ┌──────────────────┐   HTTP POST              ┌────────────────┐   │
│  │  inventory-agent │  /process_replenishment  │ procurement-   │   │
│  │  :8000           │ ───────────────────────► │ agent  :8001   │   │
│  │  LangGraph FSM   │                          │ LangGraph FSM  │   │
│  │  Auditor Tools   │                          │ Procurement    │   │
│  └──────────────────┘                          │ Tools          │   │
│          │                                     └────────────────┘   │
│          │ /notify (status events)                                  │
│          ▼                                                          │
│  ┌──────────────────┐                                               │
│  │  reflex-app      │                                               │
│  │  :3000 / :8002   │                                               │
│  │  Reflex UI       │                                               │
│  │  Dashboard       │                                               │
│  └──────────────────┘                                               │
│                                                                     │
│  Shared Volume: ./data  (inventory.db + prompt files)               │
└─────────────────────────────────────────────────────────────────────┘
```

All three containers are built from the same `Dockerfile` (Python 3.11-slim). The `command:` override in `docker-compose.yaml` determines which service each container runs.

### Shared SQLite Volume

All containers mount `./data` to `/data`, giving them access to:
- `inventory.db` — the shared SQLite database
- `/data/prompts/` — system prompts and editable constraint default files

This single volume is the only inter-container state mechanism — no message broker or additional databases are needed.

---

## 🔧 Technical Details

### Agentic Coordination with LangGraph

Each AI agent is implemented as a **compiled LangGraph state machine** — a directed graph where nodes are async Python functions and edges are routing conditions. This replaces ad-hoc prompt chaining with explicit, inspectable, loop-capable control flow.

#### Inventory Auditor Graph (`AuditorState`)

```
State: { messages, low_stock_items, selected_skus, final_report }

  Entry
    │
    ▼
┌───────────────────────────────┐
│  auditor_agent_node           │   Binds tools to LLM, invokes model
│  get_chat_model()             │   with full message history
│  model.bind_tools([...])      │
│  model.ainvoke(messages)      │
└───────────────────────────────┘
    │
    ├── tool_calls present? ──YES──► ┌────────────────────────────────┐
    │                                │  auditor_tools_node            │
    │                                │  Dispatches each tool_call to  │
    │                                │  the matching async @tool fn   │
    │                                │  Appends ToolMessage results   │
    │                                └────────────────────────────────┘
    │                                          │
    │◄─────────────────────────────────────────┘
    │
    └── tool_calls absent ──► END
```

#### Procurement Manager Graph (`ProcurementState`)

```
State: { messages, low_items, po_written, order_id }

  Entry
    │
    ▼
┌───────────────────────────────┐
│  procurement_agent_node       │   Receives low_items in initial
│  get_chat_model()             │   HumanMessage, loops with tools
│  model.bind_tools([...])      │
└───────────────────────────────┘
    │
    ├── tool_calls ──► ┌────────────────────────────────────────────┐
    │                  │  procurement_tools_node                    │
    │                  │  Handles: get_procurement_constraints,     │
    │                  │  write_purchase_order                      │
    │                  │  Captures po_written + order_id on success │
    │                  └────────────────────────────────────────────┘
    │◄───────────────────────────┘
    │
    └── done ──► END
```

### Tool Catalogue

#### Inventory Auditor Tools

| Tool | Signature | Description |
|---|---|---|
| `check_warehouse_stock` | `() → str (JSON)` | SQL query for all SKUs where `current_stock <= reorder_point`. Returns array of items with `sku`, `product_name`, `current_stock`, `reorder_point`, `supplier_id`, `unit_cost`, `model_year`. DB I/O runs on a thread pool via `asyncio.to_thread`. |
| `get_audit_constraints` | `() → str` | Reads the `inventory_constraints` row from `agent_prompts` table. Returns the user-editable constraint text as a plain string. |
| `submit_audit_report` | `(replenish_skus, report_summary_markdown) → str` | The agent's commit action. Captures the filtered SKU list and Markdown audit report into `AuditorState` for the orchestrator to read after the graph completes. |

#### Procurement Manager Tools

| Tool | Signature | Description |
|---|---|---|
| `get_procurement_constraints` | `() → str` | Reads the `procurement_constraints` row from `agent_prompts` table. Returns user-editable bulk order and supplier rules (e.g. SUPP-A minimum 10 unit bulk). |
| `write_purchase_order` | `(markdown_text: str) → str` | Generates a unique timestamped `order_id` (`po_<unix>_<hex>`), persists the agent-authored Markdown PO to the `purchase_orders` table. Returns `"SUCCESS: <order_id>"`. |

### LLM Provider Strategy Pattern

```
LLMProvider (ABC)
│
├── GitHubModelsProvider
│   └── ChatOpenAI(model="gpt-4o-mini",
│                  base_url="https://models.inference.ai.azure.com")
│
├── CerebrasProvider
│   └── ChatOpenAI(model="zai-glm-4.7",
│                  base_url="https://api.cerebras.ai/v1",
│                  reasoning_effort="low")
│
└── OllamaProvider
    └── ChatOllama(base_url=OLLAMA_BASE_URL,
                   model=OLLAMA_MODEL)
```

All providers implement `BaseChatModel`, so they are fully interchangeable by both agents — `model.bind_tools()`, `model.ainvoke()`, streaming, and structured output all work identically regardless of which provider is active.

#### Switching Providers

Switching requires **no code changes** — only environment variables:

```bash
LLM_PROVIDER=cerebras  docker compose up
LLM_PROVIDER=github    docker compose up
LLM_PROVIDER=ollama    OLLAMA_MODEL=llama3.2:3b docker compose up
```

#### Credential Resolution

Both cloud providers use a **two-path lookup**:
1. `/run/secrets/<name>` — Docker secrets mount (production-safe)
2. `.<name>` — Local dot-file fallback (development only, git-ignored)

### OpenTelemetry Observability

Both agent services share a common `init_telemetry(service_name)` call in `src/telemetry.py`:

```
Python logging.Logger
        │ LoggingHandler
        ▼
OTel LoggerProvider → SimpleLogRecordProcessor → ConsoleLogExporter (stdout)

OTel TracerProvider → SimpleSpanProcessor     → ConsoleSpanExporter (stdout)
```

Named spans are created for every significant operation:

| Span | Service | Key OTel Attributes |
|---|---|---|
| `audit_inventory_request` | inventory-agent | Root span for full audit cycle |
| `agent_node_run` | both | `agent.name` |
| `tool_run` | both | `tool.name`, `inventory.skus`, `supplier.id`, `procurement.constraints` |
| `inter_container_http_request` | inventory-agent | `http.url`, `http.method`, `http.status_code`, `inventory.skus` |
| `process_replenishment_workflow` | procurement-agent | `inventory.items_count`, `inventory.skus` |

FastAPI HTTP endpoint spans are auto-generated via `FastAPIInstrumentor.instrument_app(app)`.

---

## 🔄 Replenishment Workflow (End-to-End)

```
User → Dashboard "Run Replenishment" button
    │
    │  POST /audit
    ▼
[inventory-agent]
    ├─ NOTIFY reflex-app → "inventory_analyzing"
    │
    ├─ LangGraph auditor_graph.ainvoke()
    │       ├─ Turn 1: check_warehouse_stock → SQL query → low-stock JSON
    │       ├─ Turn 2: get_audit_constraints → DB read → constraint rules
    │       └─ Turn 3: submit_audit_report   → captures (SKUs + Markdown)
    │
    ├─ NOTIFY reflex-app → "inventory_complete" {report, items}
    ├─ NOTIFY reflex-app → "procurement_busy"
    │
    ├─ HTTP POST → procurement-agent /process_replenishment {items}
    │       │
    │       └─ LangGraph procurement_graph.ainvoke()
    │               ├─ Turn 1: get_procurement_constraints → constraint rules
    │               └─ Turn 2: write_purchase_order(markdown) → INSERT to DB
    │
    └─ NOTIFY reflex-app → "procurement_complete" {order_id, summary}

Dashboard
    ├─ Audit Report modal link appears in Inventory Agent card
    └─ PO modal link appears in Procurement Agent card
```

### Artifacts Created Per Run

| Artifact | Where Stored | Accessible Via |
|---|---|---|
| **Audit Report** (Markdown) | Reflex state (in-memory) | "View Report" modal in Inventory Agent card |
| **Purchase Order** (Markdown) | `purchase_orders` table, `inventory.db` | "View PO" modal in Procurement Agent card, persisted across restarts |

---

## 💬 Natural Language Constraints — No Code Required

A key design principle is that **operations staff can change business logic without touching code or redeploying containers**. This works through a two-layer prompt system:

### Layer 1: Editable Constraints (Database-backed)

Stored in the `agent_prompts` table. Each agent has its own row:

| `agent_id` | Editable via Dashboard | Used by Tool |
|---|---|---|
| `inventory_constraints` | ✅ Yes | `get_audit_constraints` |
| `procurement_constraints` | ✅ Yes | `get_procurement_constraints` |

**How to change at runtime:**
1. Click the pencil icon on an agent card in the Dashboard
2. Type or modify the constraint text (plain English)
3. Click **Save** — the new text is written immediately to the database
4. The next replenishment run picks up the new rules with no restart

**Example: Add a constraint on-the-fly**

```
Default:
  - Skip items with model year older than 2 years from current year.

After user edits:
  - Skip items with model year older than 2 years from current year.
  - Also skip any items from SUPP-C — we are in a supplier dispute.
  - Flag Smart Watch and Wireless Earbuds as URGENT if below threshold.
```

**Procurement example:**

```
Default:
  - For SUPP-A: Minimum bulk order of 10 items total is required.
  - Top up cheapest items first to satisfy minimum order cost.

After user edits:
  - For SUPP-A: Minimum bulk order of 10 items total is required.
  - Maximum total PO value must not exceed $2,000.
  - Do not order Smart Watch (APP-05) pending quality review.
```

### Layer 2: Hardcoded Guardrails (File-backed, Read-only)

`data/prompts/guardrails.txt` is loaded from disk and **appended after** the user-editable prompt at agent startup. It contains:

- **Domain boundary enforcement** — agents may only perform inventory/procurement actions
- **Prompt injection protection** — malicious instructions in user-editable fields are rejected
- **Math sanity checks** — negative quantities and orders > 500 units are flagged as errors

This two-layer design allows operational flexibility (user constraints) while preserving system integrity (guardrails cannot be overridden via the dashboard).

---

## 📁 Project Structure

```
agentic-inventory-manager/
├── src/
│   ├── config.py                       # LLM factory entry point
│   ├── database.py                     # SQLite schema, seeding, and migration
│   ├── inventory_agent.py              # Auditor: FastAPI + LangGraph + tools
│   ├── llm_provider.py                 # Strategy pattern: 3 provider implementations
│   ├── procurement_agent.py            # Procurement: FastAPI + LangGraph + tools
│   └── telemetry.py                    # OTel tracer + logger initialisation
│
├── reflex_app/
│   └── reflex_app.py                   # Dashboard: Reflex State + UI components
│
├── data/
│   ├── inventory.db                    # SQLite database (Docker volume)
│   └── prompts/
│       ├── guardrails.txt              # Hardcoded safety guardrails (not editable)
│       ├── inventory_system_prompt.txt # Fixed auditor instructions
│       ├── inventory_constraints_default.txt  # Default constraints (seeded to DB)
│       ├── procurement_system_prompt.txt      # Fixed procurement instructions
│       └── procurement_constraints_default.txt
│
├── tests/
│   ├── conftest.py                     # Shared fixtures (DB path patching)
│   ├── test_agents.py                  # FastAPI integration tests
│   ├── test_database.py                # DB schema, seeding, timestamp format tests
│   ├── test_llm_provider.py            # Provider factory + credential resolution
│   └── test_state.py                   # Reflex State unit tests
│
├── images/
│   └── demo-screenshot.png             # Dashboard screenshot
│
├── Dockerfile                          # Shared image for all three containers
├── docker-compose.yaml                 # Three-service composition
├── requirements.txt                    # Python dependencies
└── rxconfig.py                         # Reflex configuration
```

---

## ⚙️ Configuration Reference

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | Active LLM strategy: `cerebras`, `github`, or `ollama` |
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Ollama API base URL (host Ollama reachable from containers) |
| `OLLAMA_MODEL` | `gemma4:e2b` | Ollama model name to use |

### Docker Secrets

| Secret | File | Purpose |
|---|---|---|
| `cerebras_key` | `.cerebras_key` | Cerebras inference API key |
| `github_pat` | `.github_models_pat` | GitHub Models Personal Access Token |

---

## 🧪 Tests

```bash
# Activate virtual environment
.venv\Scripts\activate     # Windows PowerShell
source .venv/bin/activate  # macOS / Linux

# Run all tests with coverage
pytest tests/ --cov=src --cov=reflex_app --cov-report=term-missing -v
```

Current coverage: **69%** across **35 tests**.

| Module | Coverage |
|---|---|
| `src/database.py` | 88% |
| `src/llm_provider.py` | 87% |
| `src/inventory_agent.py` | 74% |
| `src/telemetry.py` | 71% |
| `reflex_app/reflex_app.py` | 65% |
| `src/procurement_agent.py` | 61% |

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| **Agent Orchestration** | [LangGraph](https://github.com/langchain-ai/langgraph) (StateGraph, conditional edges, tool-calling loop) |
| **LLM Abstraction** | [LangChain](https://github.com/langchain-ai/langchain) (BaseChatModel, bind_tools, ainvoke) |
| **Cloud LLM: Cerebras** | `zai-glm-4.7` via OpenAI-compatible endpoint |
| **Cloud LLM: GitHub** | `gpt-4o-mini` via Azure Inference endpoint |
| **Local LLM** | [Ollama](https://ollama.ai) via `langchain-ollama` |
| **Agent HTTP APIs** | [FastAPI](https://fastapi.tiangolo.com) + [Uvicorn](https://www.uvicorn.org) |
| **Dashboard** | [Reflex](https://reflex.dev) (Python-native reactive UI) |
| **Database** | SQLite (shared Docker volume mount) |
| **Observability** | [OpenTelemetry](https://opentelemetry.io) SDK (traces + logs → console) |
| **Containerisation** | Docker + Docker Compose v2 |
| **Testing** | pytest + pytest-cov + pytest-anyio |

---

## 📄 License

MIT
