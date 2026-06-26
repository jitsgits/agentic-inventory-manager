import pytest
import sqlite3
import os
import sys
from unittest.mock import patch, MagicMock
from langchain_core.messages import AIMessage

# Ensure the root app directory is in the python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_original_connect = sqlite3.connect

# Helper to redirect database connections
def mock_connect(database, *args, **kwargs):
    # Route `/data/inventory.db` to local `test_inventory.db`
    if database == "/data/inventory.db" or database == "data/inventory.db":
        return _original_connect("test_inventory.db", *args, **kwargs)
    return _original_connect(database, *args, **kwargs)

class FakeChatModel:
    def __init__(self, response_text="Mock Auditor Report Summary"):
        self.response_text = response_text

    def bind_tools(self, tools, **kwargs):
        return self

    async def ainvoke(self, messages, *args, **kwargs):
        # We can inspect messages to decide response if needed
        return AIMessage(content=self.response_text)

    def invoke(self, messages, *args, **kwargs):
        return AIMessage(content=self.response_text)

@pytest.fixture(autouse=True, scope="session")
def setup_test_db():
    """Sets up a temporary SQLite database for all test runs."""
    test_db = "test_inventory.db"
    if os.path.exists(test_db):
        try:
            os.remove(test_db)
        except Exception:
            pass

    # Patch sqlite3.connect session-wide
    patcher = patch("sqlite3.connect", side_effect=mock_connect)
    patcher.start()

    # Create the test DB tables and seed data
    from src.database import init_db
    init_db()

    yield

    patcher.stop()

    if os.path.exists(test_db):
        try:
            os.remove(test_db)
        except Exception:
            pass

@pytest.fixture(autouse=True, scope="session")
def mock_llm():
    """Mocks the OpenAI and Cerebras chat model setups to avoid network calls."""
    fake_model = FakeChatModel()
    
    patcher1 = patch("src.inventory_agent.get_chat_model", return_value=fake_model)
    patcher2 = patch("src.procurement_agent.get_chat_model", return_value=fake_model)
    patcher3 = patch("src.config.get_chat_model", return_value=fake_model)
    
    patcher1.start()
    patcher2.start()
    patcher3.start()
    
    yield
    
    patcher1.stop()
    patcher2.stop()
    patcher3.stop()

