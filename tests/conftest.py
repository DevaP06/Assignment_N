import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

ROOT = Path(__file__).parents[1]
ORIGIN = "http://127.0.0.1:8000"


def example(name):
    return json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))


def no_network(request):
    raise AssertionError(f"unexpected provider call: {request.url}")


def make_client(db, handler=no_network, **kwargs):
    app = create_app(db, transport=httpx.MockTransport(handler), **kwargs)
    return TestClient(app, base_url=ORIGIN)


def launch(client, blueprint):
    draft = client.post("/api/drafts/validate", json={"blueprint": blueprint})
    assert draft.status_code == 200, draft.text
    res = client.post("/api/mocks", json={"draft_id": draft.json()["draft_id"]})
    assert res.status_code == 201, res.text
    return res.json()["base_url"].removeprefix(ORIGIN)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path / "test.db")


@pytest.fixture
def rail(client):
    return launch(client, example("rail"))
