import json

import httpx
import pytest

from backend.app.blueprint import Blueprint
from backend.app.nugen import SYSTEM_PROMPT, parse_output

from .conftest import ROOT, example, make_client

KEY = "nk-super-secret"
DESCRIPTION = "Trains with seats, bookings reserve one."


class Provider:
    """Simulated Nugen. `reply` is a Response, an exception, or the message content."""

    def __init__(self, reply=None, finish="stop"):
        self.reply, self.finish, self.calls = reply, finish, []

    def __call__(self, request):
        self.calls.append(request)
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert str(request.url).startswith("https://api.nugen.in/api/v3/")
        q = request.url.params
        if request.url.path.endswith("/models/base"):
            assert (q["type"], q["inference_ready"]) == ("text-generation", "true")
            catalog = [{"model_id": f"base-{i}", "model_name": f"Base {i}", "inference_ready": i != 3}
                       for i in range(130)]
            off = int(q["offset"])
            return httpx.Response(200, json={"models": catalog[off:off + int(q["limit"])]})
        if request.url.path.endswith("/models/aligned"):
            assert q["deployment_status"] == "DEPLOYED"
            return httpx.Response(200, json={"domain_aligned_models": [
                {"model_id": "model_a", "model_name": "Mine", "deployment_status": "DEPLOYED"}]})
        if isinstance(self.reply, Exception):
            raise self.reply
        if isinstance(self.reply, httpx.Response):
            return self.reply
        return httpx.Response(200, json={"choices": [
            {"index": 0, "message": {"role": "assistant", "content": self.reply}, "finish_reason": self.finish}]})

    @property
    def generations(self):
        return [c for c in self.calls if c.url.path.endswith("/chat/completions")]


def setup(tmp_path, provider, **kwargs):
    client = make_client(tmp_path / "n.db", provider, api_key=KEY, **kwargs)
    assert client.get("/api/models").json()["models"] == [] and not provider.calls  # nothing until asked
    assert client.get("/api/models?refresh=true").status_code == 200
    return client


def draft(client, model="base-0"):
    return client.post("/api/drafts", json={"description": DESCRIPTION, "model_id": model})


def test_catalog_pages_and_verifies(tmp_path):
    client = setup(tmp_path, Provider(), base_model_id="base-120", aligned_model_id="model_gone")
    data = client.get("/api/models").json()
    ids = [m["model_id"] for m in data["models"]]
    assert len(ids) == 130 and "base-3" not in ids and ids[-1] == "model_a"
    assert [m["model_id"] for m in data["models"] if m["preferred"]] == ["base-120"]
    assert any("model_gone" in w for w in data["warnings"])


def test_empty_catalog_404(tmp_path):
    client = make_client(tmp_path / "e.db", lambda r: httpx.Response(404, json={"detail": "none"}), api_key=KEY)
    assert client.get("/api/models?refresh=true").json()["models"] == []


def test_generate_launch_and_run_uses_one_call(tmp_path):
    provider = Provider(json.dumps(example("rail")))
    client = setup(tmp_path, provider)
    d = draft(client).json()
    assert (d["source"], d["model_id"], len(d["preview"]["routes"])) == ("base", "base-0", 8)
    assert d["latency_ms"] >= 0 and d["prompt_version"].startswith("v1-")
    sent = json.loads(provider.generations[0].content)
    assert sent["stream"] is False and sent["temperature"] == 0 and sent["max_tokens"] == 1500
    assert set(sent) == {"model", "messages", "stream", "temperature", "max_tokens"}  # exactly the PRD body
    assert sent["messages"] == [{"role": "system", "content": SYSTEM_PROMPT},
                                {"role": "user", "content": DESCRIPTION}]
    before = len(provider.calls)
    mock = client.post("/api/mocks", json={"draft_id": d["draft_id"]}).json()
    assert mock["source"] == "base"
    t = client.post(f"/m/{mock['mock_id']}/trains", json={"name": "A", "seats": 1}).json()["id"]
    assert client.post(f"/m/{mock['mock_id']}/bookings", json={"train_id": t, "passenger": "B"}).status_code == 201
    assert len(provider.calls) == before and len(provider.generations) == 1


def test_aligned_source_and_unverified_model(tmp_path):
    provider = Provider(json.dumps(example("library")))
    client = setup(tmp_path, provider)
    assert draft(client, "model_a").json()["source"] == "aligned"
    assert draft(client, "made-up").json()["error"]["code"] == "MODEL_NOT_VERIFIED"
    assert len(provider.generations) == 1


def test_fence_is_tolerated_and_clarification_is_not_launchable(tmp_path):
    client = setup(tmp_path, Provider("```json\n" + json.dumps(example("rail")) + "\n```"))
    assert draft(client).status_code == 200
    provider = Provider('{"clarification":"When is a seat taken?"}')
    client = setup(tmp_path, provider)
    res = draft(client).json()
    assert res["clarification"] == "When is a seat taken?" and "draft_id" not in res


@pytest.mark.parametrize("reply,finish,status,code", [
    ("Sure! Here is your API", "stop", 502, "MALFORMED_OUTPUT"),
    (json.dumps(example("rail")) + " {}", "stop", 502, "MALFORMED_OUTPUT"),
    ('{"clarification":""}', "stop", 502, "MALFORMED_OUTPUT"),
    ('{"clarification":"x","version":1}', "stop", 502, "MALFORMED_OUTPUT"),
    ('{"version":1,"name":"x","resources":[]}', "stop", 422, "INVALID_BLUEPRINT"),
    ('{"version":1,', "length", 502, "TRUNCATED_OUTPUT"),
    (None, "stop", 502, "PROVIDER_BAD_RESPONSE"),
    (httpx.Response(200, json={"id": "x"}), "", 502, "PROVIDER_BAD_RESPONSE"),
    (httpx.Response(200, json={"choices": []}), "", 502, "PROVIDER_BAD_RESPONSE"),
    (httpx.Response(200, text="<html>"), "", 502, "PROVIDER_BAD_RESPONSE"),
    (httpx.Response(401, json={"detail": f"bad key {KEY}"}), "", 502, "INVALID_CREDENTIALS"),
    (httpx.Response(403), "", 502, "PROVIDER_FORBIDDEN"),
    (httpx.Response(429, headers={"Retry-After": "12"}), "", 429, "RATE_LIMITED"),
    (httpx.Response(504), "", 504, "PROVIDER_TIMEOUT"),
    (httpx.Response(500), "", 502, "PROVIDER_ERROR"),
    (httpx.ReadTimeout("slow"), "", 504, "PROVIDER_TIMEOUT"),
    (httpx.ConnectError("down"), "", 502, "PROVIDER_UNREACHABLE"),
])
def test_failures_are_normalized_without_retry_or_leak(tmp_path, reply, finish, status, code):
    provider = Provider(reply, finish)
    client = setup(tmp_path, provider)
    res = draft(client)
    assert (res.status_code, res.json()["error"]["code"]) == (status, code)
    assert KEY not in res.text
    assert len(provider.generations) == 1
    assert client.get("/api/mocks").json()["total"] == 0


def test_missing_key_and_bad_input_never_reach_provider(client):
    assert client.get("/api/models?refresh=true").json()["error"]["code"] == "MISSING_CREDENTIALS"
    assert draft(client).json()["error"]["code"] == "MISSING_CREDENTIALS"
    for text in ("", "   ", "x" * 2001):
        assert client.post("/api/drafts", json={"description": text, "model_id": "m"}).status_code == 422


def known_resources():
    names = {r["name"] for s in ("rail", "library") for r in example(s)["resources"]}
    for path in (ROOT / "evaluation").glob("cases*.json"):
        for case in json.loads(path.read_text(encoding="utf-8")):
            names |= case["expected"].get("fields", {}).keys()
    return names


def test_prompt_examples_obey_the_contract_and_leak_no_known_answer():
    examples = [part.split("Example description:")[0] for part in SYSTEM_PROMPT.split("Example output:")[1:]]
    parsed = [parse_output(e) for e in examples]
    assert [type(p) for p in parsed] == [Blueprint]
    assert not {r.name for p in parsed for r in p.resources} & known_resources()
    assert len(SYSTEM_PROMPT) + 2000 < 1500 * 4  # Nugen truncates prompts at 1500 tokens, about 4 characters each


def test_training_pairs_leak_no_known_answer():
    lines = (ROOT / "nugen" / "training.jsonl").read_text(encoding="utf-8").splitlines()
    parsed = [parse_output(json.loads(line)["answer"]) for line in lines]
    assert len(parsed) >= 50 and not {r.name for p in parsed if isinstance(p, Blueprint) for r in p.resources} & known_resources()


def test_repair_sends_the_problems_once_and_is_labeled(tmp_path):
    provider = Provider(json.dumps(example("rail")))
    client = setup(tmp_path, provider)
    bad = example("rail")
    bad["resources"][1]["workflow"]["capacity"] = bad["resources"][1].pop("capacity")
    body = {"description": DESCRIPTION, "model_id": "base-0", "raw": json.dumps(bad)}
    d = client.post("/api/drafts/repair", json=body).json()
    assert d["source"] == "base" and d["prompt_version"].endswith("+repair1")
    sent = json.loads(provider.generations[0].content)["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert "'capacity' is in the wrong place" in sent[3]["content"]
    mock = client.post("/api/mocks", json={"draft_id": d["draft_id"]}).json()
    assert mock["prompt_version"].endswith("+repair1")
    fine = client.post("/api/drafts/repair", json=body | {"raw": json.dumps(example("rail"))})
    assert fine.json()["error"]["code"] == "NOTHING_TO_REPAIR" and len(provider.generations) == 1
