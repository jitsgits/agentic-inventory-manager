from fastapi.testclient import TestClient
import pytest
from unittest.mock import patch, AsyncMock
from src.inventory_agent import app as inventory_app
from src.procurement_agent import app as procurement_app

# Mock response class for httpx calls
class MockResponse:
    def __init__(self, json_data, status_code=200):
        self.json_data = json_data
        self.status_code = status_code

    def json(self):
        return self.json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception("HTTP Error")

async def mock_async_post(url, *args, **kwargs):
    # Route responses based on target URL
    if "process_replenishment" in url:
        return MockResponse({
            "status": "success",
            "order_id": "po_mock_123",
            "summary": "Mock replenishment complete"
        })
    # Fallback/notify endpoint responses
    return MockResponse({"status": "success"})

def test_procurement_replenishment_endpoint():
    client = TestClient(procurement_app)
    # APP-01 and APP-03 are low stock items
    payload = {
        "items": [
            {"sku": "APP-01", "product_name": "Wireless Earbuds", "current_stock": 4, "reorder_point": 10, "supplier_id": "SUPP-A"},
            {"sku": "APP-03", "product_name": "MagSafe Charger", "current_stock": 2, "reorder_point": 8, "supplier_id": "SUPP-A"}
        ]
    }
    response = client.post("/process_replenishment", json=payload)
    assert response.status_code == 200
    res_json = response.json()
    assert "order_id" in res_json
    assert "summary" in res_json

@patch("httpx.AsyncClient.post", side_effect=mock_async_post)
def test_inventory_audit_endpoint(mock_post):
    # Use TestClient with a context manager for lifespan handlers
    with TestClient(inventory_app) as client:
        response = client.post("/audit")
        assert response.status_code == 200
        res_json = response.json()
        assert res_json["status"] == "success"
        assert "audit_report" in res_json
        assert res_json["procurement_response"]["order_id"] == "po_mock_123"

@pytest.mark.anyio
async def test_get_audit_constraints_tool():
    from src.inventory_agent import get_audit_constraints
    res = await get_audit_constraints.ainvoke({})
    assert "model" in res.lower()

@pytest.mark.anyio
async def test_get_procurement_constraints_tool():
    from src.procurement_agent import get_procurement_constraints
    res = await get_procurement_constraints.ainvoke({})
    assert "supp-a" in res.lower()
