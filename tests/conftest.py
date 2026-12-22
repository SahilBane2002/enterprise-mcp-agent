import importlib.util
import json
from pathlib import Path
import os
from dotenv import load_dotenv


import pytest

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
def orders_server():
    """Load servers/orders/server.py as a module so tests can talk to it in memory."""
    spec = importlib.util.spec_from_file_location("orders_server", ROOT / "servers" / "orders" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.mcp


@pytest.fixture(scope="session")
def ground_truth():
    return json.loads((ROOT / "data" / "ground_truth" / "anomalies.json").read_text())


@pytest.fixture(scope="session")
def database_url():
    """For tests that need to find example rows directly, instead of hard-coding IDs."""
    return os.environ.get("DATABASE_URL", "postgresql://halden:halden_dev@localhost:5432/halden")