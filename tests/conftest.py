import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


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
