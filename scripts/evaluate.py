"""Held-out evaluation, scored per evaluation/README.md.

  python scripts/evaluate.py                                      preview, no network
  python scripts/evaluate.py --model BASE_ID [--model ALIGNED_ID] --execute

--execute makes one real generation call per case and model (10 each). No retries.
"""
import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from backend.app.blueprint import Blueprint  # noqa: E402
from backend.app.errors import ApiError, strict_json  # noqa: E402
from backend.app.main import create_app  # noqa: E402
from backend.app.nugen import PROMPT_VERSION, NugenClient, parse_output, problems_in, strip_fence  # noqa: E402

CASES = json.loads((ROOT / "evaluation" / "cases.json").read_text(encoding="utf-8"))  # replaced by --cases
# The model answered, but unusably: a failed case. Any other provider error is an outage, not a score.
MODEL_FAULTS = {"MALFORMED_OUTPUT", "INVALID_BLUEPRINT", "TRUNCATED_OUTPUT"}


def semantics(bp: Blueprint) -> dict:
    """The parts that are scored, with order normalized. Display name is ignored."""
    return {
        "fields": {r.name: r.fields for r in bp.resources},
        "flow": sorted([r.name, r.workflow.initial, sorted(f"{t.source}:{t.action}:{t.to}" for t in r.workflow.transitions)]
                       for r in bp.resources if r.workflow),
        "capacity": sorted([r.name, r.capacity.ref, r.capacity.counter, r.capacity.release_on]
                           for r in bp.resources if r.capacity),
    }


def expected_semantics(exp: dict) -> dict:
    flow = [[exp["flow"][0], exp["flow"][1], sorted(exp["flow"][2])]] if "flow" in exp else []
    return {"fields": exp["fields"], "flow": flow, "capacity": [exp["capacity"]] if "capacity" in exp else []}


def dry_run(bp: Blueprint) -> bool:
    """One unit: one child succeeds, second fails, release works once, counter ends at one."""
    from fastapi.testclient import TestClient

    child = next((r for r in bp.resources if r.capacity), None)
    if not child:
        return False
    cap = child.capacity

    def refuse(request):
        raise AssertionError("the dry run must not reach the provider")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        client = TestClient(create_app(Path(tmp) / "eval.db", transport=httpx.MockTransport(refuse)),
                            base_url="http://127.0.0.1")
        draft = client.post("/api/drafts/validate", json={"blueprint": bp.to_dict()}).json()
        base = "/m/" + client.post("/api/mocks", json={"draft_id": draft["draft_id"]}).json()["mock_id"]
        ids: dict[str, str] = {}

        def body(r):
            sample = {"string": "x", "integer": 1, "boolean": True}
            return {f: sample[t] if t in sample else make(t[4:]) for f, t in r.fields.items()}

        def make(name):
            if name not in ids:
                ids[name] = client.post(f"{base}/{name}", json=body(bp.resource(name))).json()["id"]
            return ids[name]

        payload = body(child)
        first = client.post(f"{base}/{child.name}", json=payload)
        second = client.post(f"{base}/{child.name}", json=payload)
        if (first.status_code, second.status_code) != (201, 409):
            return False
        # Walk from the initial state to one where release is allowed.
        wf, item = child.workflow, f"{base}/{child.name}/{first.json()['id']}"
        trails = [(wf.initial, [])]
        for state, steps in trails:  # grows while iterating: breadth-first search
            if wf.edge(state, cap.release_on):
                break
            trails += [(t.to, steps + [t.action]) for t in wf.transitions if t.source == state and len(steps) < 8]
        codes = [client.post(f"{item}/{a}").status_code for a in [*steps, cap.release_on, cap.release_on]]
        left = client.get(f"{base}/{child.refs[cap.ref]}/{payload[cap.ref]}").json()[cap.counter]
        return codes == [200] * (len(codes) - 1) + [409] and left == 1


def judge(case: dict, text: str) -> dict:
    """Score one text. `text` is the raw first attempt, or the same text with its fence removed."""
    row = {"json": False, "valid": False, "exact": False, "clarified": False, "behavior": None, "error": None}
    supported = "fields" in case["expected"]
    try:
        row["json"] = isinstance(strict_json(text), dict)
    except ValueError:
        row["error"] = "MALFORMED_OUTPUT"
    result = None
    if row["json"]:
        try:
            result = parse_output(text)
        except ApiError as e:
            row["error"] = e.code
    if isinstance(result, Blueprint):
        row["valid"] = True
        row["exact"] = supported and semantics(result) == expected_semantics(case["expected"])
        if not row["exact"]:
            row["error"] = "SEMANTIC_MISMATCH" if supported else "SHOULD_CLARIFY"
    elif result:
        row["clarified"] = not supported  # wording still needs the manual check
        if supported:
            row["error"] = "REFUSED_SUPPORTED_CASE"
    if "capacity" in case["expected"]:
        row["behavior"] = isinstance(result, Blueprint) and dry_run(result)
    row["pass"] = row["exact"] or row["clarified"]
    return row


def run_case(client: NugenClient, model: str, case: dict, repair: bool = False) -> dict:
    row = {"case": case["id"], "model": model, "attempt": 1, "prompt_version": PROMPT_VERSION}
    try:
        content, latency = client.complete(model, case["prompt"])
    except ApiError as e:
        if e.code not in MODEL_FAULTS:
            return row | {"status": "outage", "error": e.code}
        content, latency = e.body.get("raw", ""), e.body.get("latency_ms")
        if e.code == "TRUNCATED_OUTPUT":  # counts as failed even if the visible part happens to parse
            return row | {"status": "scored", "latency_ms": latency, "output": content, "repaired_pass": False,
                          **judge(case, ""), "error": e.code}
    raw = judge(case, content)
    fixed = raw if strip_fence(content) == content.strip() else judge(case, strip_fence(content))
    row |= {"status": "scored", "latency_ms": latency, "output": content, "repaired_pass": fixed["pass"], **raw}
    problems = problems_in(content)
    if repair and problems:  # only what the app itself would reject: it cannot see a semantic mismatch
        try:
            row["repair_output"] = client.complete(model, case["prompt"], (strip_fence(content), problems))[0]
            row["repaired_pass"] = judge(case, strip_fence(row["repair_output"]))["pass"]
        except ApiError as e:
            row["repair_error"] = e.code
    return row


def summarize(rows: list[dict]) -> dict:
    done = [r for r in rows if r["status"] == "scored"]
    timed = [r["latency_ms"] for r in done if r.get("latency_ms") is not None]
    ids = {c["id"] for c in CASES}
    return {
        "complete": {r["case"] for r in done} == ids,
        "json": sum(r["json"] for r in done), "valid": sum(r["valid"] for r in done),
        "exact": sum(r["exact"] for r in done), "clarified": sum(r["clarified"] for r in done),
        "behavior": sum(bool(r["behavior"]) for r in done), "correct": sum(r["pass"] for r in done),
        "repaired": sum(r["repaired_pass"] for r in done),
        "median_ms": statistics.median(timed) if timed else None, "n": len(timed), "outages": len(rows) - len(done),
    }


def report(results: dict[str, list[dict]]) -> str:
    sums = {m: summarize(rows) for m, rows in results.items()}
    out = ["# MockFlow evaluation", "",
           f"Prompt version {PROMPT_VERSION}. One first attempt per case, temperature 0, no retries.",
           "Ten cases give a demo, not proof of broad superiority. Check the wording of clarifications by hand.", ""]
    if all(s["complete"] for s in sums.values()):
        out += ["| Model | JSON /10 | Valid /8 | Exact /8 | Clarified /2 | Behavior /2 | Correct /10 | After repair /10 | Median latency |",
                "|---|---|---|---|---|---|---|---|---|"]
        out += [f"| {m} | {s['json']} | {s['valid']} | {s['exact']} | {s['clarified']} | {s['behavior']} | {s['correct']} "
                f"| {s['repaired']} | {s['median_ms']} ms (n={s['n']}) |" for m, s in sums.items()]
    else:
        out += ["**Totals withheld: the run is incomplete.** "
                + ", ".join(f"{m}: {s['outages']} outage(s)" for m, s in sums.items())]
    out += ["", "| Case | Model | Expected | Outcome | Error | Latency |", "|---|---|---|---|---|---|"]
    for i, case in enumerate(CASES):
        for m, rows in results.items():
            r = rows[i]
            outcome = "Not run" if r["status"] == "outage" else "pass" if r["pass"] else "FAIL"
            if r["status"] == "scored" and r["latency_ms"] is not None:
                latency = f"{r['latency_ms']} ms"
            else:
                latency = "Not run"
            out.append(f"| {case['id']} | {m} | {'blueprint' if 'fields' in case['expected'] else 'clarification'} "
                       f"| {outcome} | {r.get('error') or ''} | {latency} |")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", default=[], help="model ID; repeat to compare")
    ap.add_argument("--execute", action="store_true", help="make real, possibly billable calls")
    ap.add_argument("--delay", type=float, default=7, help="seconds between calls (documented limit is 10/min)")
    ap.add_argument("--cases", type=Path, help="another case file, default evaluation/cases.json")
    ap.add_argument("--repair", action="store_true", help="one extra call for each rejected output, scored separately")
    args = ap.parse_args()
    if args.cases:
        CASES[:] = json.loads(args.cases.read_text(encoding="utf-8"))
    models = list(dict.fromkeys(args.model))
    print(f"{len(CASES)} cases x {len(models)} model(s) = {len(CASES) * len(models)} generation calls"
          + (" plus one per rejected output" if args.repair else "") + f", prompt {PROMPT_VERSION}")
    if not args.execute or not models:
        print("Preview only. Nothing was sent. Pass --model ID and --execute to run.")
        return
    load_dotenv(ROOT / ".env")
    client = NugenClient(os.environ.get("NUGEN_API_KEY", "").strip())
    if not client.api_key:
        sys.exit("NUGEN_API_KEY is not set.")
    results: dict[str, list[dict]] = {m: [] for m in models}
    out = ROOT / "evaluation" / "results"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lock = threading.Lock()
    spacing = args.delay * len(models) * (2 if args.repair else 1)  # models run side by side, so together they average one call per delay

    def run_model(model):
        for i, case in enumerate(CASES):
            start = time.monotonic()
            row = run_case(client, model, case, args.repair)
            with lock:
                results[model].append(row)
                (out / f"{stamp}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
                outcome = "outage" if row["status"] == "outage" else "pass" if row["pass"] else "FAIL"
                print(model, case["id"], outcome, row.get("error") or "", flush=True)
            if i < len(CASES) - 1:
                time.sleep(max(0, spacing - (time.monotonic() - start)))

    with ThreadPoolExecutor(len(models)) as pool:
        list(pool.map(run_model, models))
    text = report(results)
    (out / f"{stamp}.md").write_text(text, encoding="utf-8")
    print("\n" + text + f"\nSaved to {out / stamp}.md and .json")


if __name__ == "__main__":
    main()
