import json

import httpx
import pytest

from backend.app.errors import ApiError
from backend.app.nugen import NugenClient
from scripts.align import Aligner, Stop
from scripts.evaluate import CASES, judge, report, run_case, summarize

from .conftest import example


def ideal(case):
    exp = case["expected"]
    if "clarification" in exp:
        return {"clarification": "Real payments are not supported."}
    resources = [{"name": n, "fields": f} for n, f in exp["fields"].items()]
    by_name = {r["name"]: r for r in resources}
    if "flow" in exp:
        name, initial, edges = exp["flow"]
        moves = [dict(zip(("from", "action", "to"), e.split(":"))) for e in edges]
        by_name[name]["workflow"] = {"initial": initial, "transitions": moves[::-1],
                                     "states": sorted({m[k] for m in moves for k in ("from", "to")})}
    if "capacity" in exp:
        name, ref, counter, release = exp["capacity"]
        by_name[name]["capacity"] = {"ref": ref, "counter": counter, "release_on": release}
    return {"version": 1, "name": "Anything", "resources": resources}


def test_scorer_accepts_ideal_and_rejects_wrong():
    for case in CASES:
        row = judge(case, json.dumps(ideal(case)))
        assert row["pass"] and row["behavior"] in (None, True), (case["id"], row)
        wrong = judge(case, json.dumps(example("library")))
        assert wrong["json"] and wrong["valid"] and not wrong["pass"]
    assert judge(CASES[0], '{"clarification":"no"}')["error"] == "REFUSED_SUPPORTED_CASE"


def replying(text):
    return NugenClient("k", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}]})))


def test_only_the_prompt_is_sent_and_fences_score_separately():
    sent = []

    def handler(request):
        sent.append(request.content.decode())
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "```json\n" + json.dumps(ideal(CASES[0])) + "\n```"}, "finish_reason": "stop"}]})

    row = run_case(NugenClient("k", httpx.MockTransport(handler)), "m", CASES[0])
    assert not row["json"] and not row["pass"] and row["repaired_pass"]
    assert len(sent) == 1 and "expected" not in sent[0]


def test_outage_withholds_totals():
    down = NugenClient("k", httpx.MockTransport(lambda r: httpx.Response(429)))
    rows = [run_case(down if c["id"] == "H04" else replying(json.dumps(ideal(c))), "m", c) for c in CASES]
    assert summarize(rows)["outages"] == 1 and not summarize(rows)["complete"]
    text = report({"m": rows})
    assert "Totals withheld" in text and "Not run" in text
    rows[3] = run_case(replying(json.dumps(ideal(CASES[3]))), "m", CASES[3])
    assert "| m | 10 | 8 | 8 | 2 | 2 | 10 | 10 |" in report({"m": rows})


class Cloud:
    def __init__(self):
        self.calls, self.fail, self.deployment = [], {}, "UNDEPLOYED"

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/v3")
        self.calls.append(f"{request.method} {path}")
        if self.calls[-1] in self.fail:
            result = self.fail.pop(self.calls[-1])
            if isinstance(result, Exception):
                raise result
            return result
        if path == "/models/base":
            return httpx.Response(200, json={"models": [{"model_id": "b", "alignment_ready": True}]})
        if path == "/models/M/deployment":
            self.deployment = "DEPLOYED" if request.method == "POST" else "UNDEPLOYED"
        return httpx.Response(200, json={
            "/knowledge/upload": {"document_ids": ["D"]},
            "/knowledge/D/status": {"status": "READY"},
            "/alignment-projects/create": {"alignment_id": "A", "status": "QUEUED"},
            "/alignment-projects/A/status": {"status": "READY"},
            "/alignment-projects/A": {"model_id": "M", "error": None},
            "/models/M/deployment": {"model_id": "M"},
            "/models/M/deployment/status": {"status": self.deployment, "error": None},
        }[path])


@pytest.fixture
def cloud(tmp_path):
    cloud = Cloud()
    cloud.aligner = lambda: Aligner(NugenClient("secret-key", httpx.MockTransport(cloud)),
                                    tmp_path / "s.json", sleep=lambda _: None)
    return cloud


def test_align_resumes_without_repeating_and_gates_deploy(cloud, tmp_path):
    with pytest.raises(Stop, match="--deploy"):
        cloud.aligner().run("b", deploy=False)
    assert "POST /models/M/deployment" not in cloud.calls
    cloud.aligner().run(None, deploy=True)
    for once in ("POST /knowledge/upload", "POST /alignment-projects/create", "POST /models/M/deployment"):
        assert cloud.calls.count(once) == 1
    assert "secret-key" not in (tmp_path / "s.json").read_text()
    cloud.aligner().undeploy()
    with pytest.raises(Stop):
        cloud.aligner().undeploy()


def test_uncertain_creation_is_never_repeated(cloud):
    create = "POST /alignment-projects/create"
    cloud.fail[create] = httpx.ReadTimeout("?")
    with pytest.raises(ApiError):
        cloud.aligner().run("b", deploy=False)
    with pytest.raises(Stop, match="unknown outcome"):
        cloud.aligner().run("b", deploy=False)
    assert cloud.calls.count(create) == 1


def test_definite_rejection_can_be_retried(cloud):
    create = "POST /alignment-projects/create"
    cloud.fail[create] = httpx.Response(409, json={"detail": "limit"})
    with pytest.raises(ApiError):
        cloud.aligner().run("b", deploy=False)
    with pytest.raises(Stop, match="--deploy"):
        cloud.aligner().run("b", deploy=False)
    assert cloud.calls.count(create) == 2


def test_polling_survives_temporary_errors_but_not_real_ones(cloud):
    status = "GET /alignment-projects/A/status"
    cloud.fail[status] = httpx.Response(500, text="Internal Server Error")
    with pytest.raises(Stop, match="--deploy"):  # reached the deploy gate despite the 500
        cloud.aligner().run("b", deploy=False)
    assert cloud.calls.count(status) == 2
    cloud.fail[status] = httpx.Response(404)
    with pytest.raises(ApiError):
        cloud.aligner().run("b", deploy=False)


def test_evaluation_run_covers_every_case_for_each_model(tmp_path, monkeypatch):
    from scripts import evaluate
    seen = []

    def fake(client, model, case, repair):
        seen.append((model, case["id"]))
        return run_case(replying(json.dumps(ideal(case))), model, case)

    (tmp_path / "evaluation").mkdir()
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate, "run_case", fake)
    monkeypatch.setenv("NUGEN_API_KEY", "k")
    monkeypatch.setattr("sys.argv", ["evaluate.py", "--model", "a", "--model", "b", "--execute", "--delay", "0"])
    evaluate.main()
    assert sorted(seen) == sorted((m, c["id"]) for m in "ab" for c in CASES)
    saved = next((tmp_path / "evaluation" / "results").glob("*.md")).read_text(encoding="utf-8")
    assert "| a | 10 | 8 | 8 |" in saved and "| b | 10 | 8 | 8 |" in saved


def test_model_repair_is_scored_separately():
    case, answers = CASES[0], ["not json", json.dumps(ideal(CASES[0]))]
    client = NugenClient("k", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"choices": [{"message": {"content": answers.pop(0)}, "finish_reason": "stop"}]})))
    row = run_case(client, "m", case, repair=True)
    assert not row["pass"] and row["repaired_pass"] and not answers
