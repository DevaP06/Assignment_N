"""Resumable Nugen alignment. Uploads and jobs may be billable, so nothing runs by default.

  python scripts/align.py                                   show the plan and saved progress, no network
  python scripts/align.py --list-models                     read-only: models ready for alignment and inference
  python scripts/align.py --base-model ID --execute         upload knowledge, wait, align, wait
  python scripts/align.py --execute --deploy                also deploy the aligned model
  python scripts/align.py --undeploy --execute              undeploy, only if this script deployed it

Rerun the same command to resume. IDs are kept in .nugen_state.json; the key never is.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from backend.app.errors import ApiError  # noqa: E402
from backend.app.nugen import NugenClient  # noqa: E402

KNOWLEDGE = ROOT / "nugen" / "training.jsonl"
STATE = ROOT / ".nugen_state.json"


class Stop(Exception):
    """A clean, resumable stop with a message for the user."""


class Aligner:
    def __init__(self, client: NugenClient, state_path: Path = STATE, deadline: float = 3600, sleep=time.sleep,
                 knowledge: Path = KNOWLEDGE):
        self.client, self.path, self.deadline, self.sleep = client, state_path, deadline, sleep
        self.knowledge = knowledge
        self.state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}

    def save(self, **values):
        self.state.update(values)
        self.path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def create(self, step: str, flag: str, method: str, path: str, **kwargs) -> dict:
        """A non-idempotent call. If its outcome is ever unknown, refuse to repeat it blindly."""
        if self.state.get(f"{step}_pending"):
            raise Stop(f"An earlier {step} request has an unknown outcome. Check the Nugen dashboard. If it exists, "
                       f"pass {flag}. If it does not, remove \"{step}_pending\" from {self.path.name} and rerun.")
        self.save(**{f"{step}_pending": True})
        try:
            data = self.client.request(method, path, **kwargs)
        except ApiError as e:
            status = e.body.get("provider_status")
            if e.code == "MISSING_CREDENTIALS" or (status and status < 500):  # definitely not created
                self.save(**{f"{step}_pending": False})
            raise
        return data

    def poll(self, what: str, path: str, done: str, failed: set[str]) -> dict:
        end, delay = time.monotonic() + self.deadline, 5.0
        while True:
            try:
                data = self.client.request("GET", path)
                status = data.get("status")
            except ApiError as e:  # a status check is safe to repeat; a bad key or a missing job is not temporary
                code = e.body.get("provider_status")
                if e.code == "MISSING_CREDENTIALS" or (code and code < 500 and code != 429):
                    raise
                data, status = {}, f"check failed, {e.code}"
            print(f"  {what}: {status}", flush=True)
            if status == done:
                return data
            if status in failed or (status == "UNDEPLOYED" and data.get("error")):
                raise Stop(f"{what} ended as {status}: {data.get('error') or 'no reason given'}")
            if time.monotonic() + delay > end:
                raise Stop(f"{what} is pending ({status}). Resume later with the same command.")
            self.sleep(delay)
            delay = min(delay * 1.5, 60)

    def run(self, base_model: str | None, deploy: bool):
        s = self.state
        base_model = base_model or s.get("base_model_id")
        if not base_model:
            raise Stop("Pass --base-model ID (see --list-models).")
        if s.get("base_model_id") not in (None, base_model):
            raise Stop(f"Saved progress is for {s['base_model_id']}. Move {self.path.name} away to start over.")
        if not s.get("alignment_id"):
            ready = {m["model_id"] for m in self.client.base_models(alignment_ready="true") if m.get("alignment_ready")}
            if base_model not in ready:
                raise Stop(f"{base_model} is not listed as alignment-ready.")
        self.save(base_model_id=base_model)

        if not s.get("document_id"):
            text = self.knowledge.read_bytes()
            if self.knowledge.suffix != ".jsonl" and len(text.split()) < 500:
                raise Stop(f"{self.knowledge.name} is under Nugen's 500-word minimum.")
            data = self.create("upload", "--document-id ID", "POST", "/knowledge/upload",
                               files=[("files", (self.knowledge.name, text, "text/plain"))])
            ids = data.get("document_ids") or [d["document_id"] for d in data.get("duplicates") or []]
            if len(ids) != 1:
                raise Stop(f"Expected one document ID, got {ids}.")
            self.save(document_id=ids[0], upload_pending=False)
        self.poll("knowledge", f"/knowledge/{s['document_id']}/status", "READY", {"FAILED", "STOPPED"})

        if not s.get("alignment_id"):
            data = self.create("align", "--alignment-id ID", "POST", "/alignment-projects/create", json={
                "alignment_name": f"mockflow-{self.knowledge.stem}", "base_model_id": base_model, "document_ids": [s["document_id"]]})
            if not data.get("alignment_id"):
                raise Stop("Nugen accepted the request but returned no alignment_id. Check the dashboard.")
            self.save(alignment_id=data["alignment_id"], align_pending=False)
        self.poll("alignment", f"/alignment-projects/{s['alignment_id']}/status", "READY", {"FAILED", "STOPPED"})

        if not s.get("model_id"):
            details = self.client.request("GET", f"/alignment-projects/{s['alignment_id']}")
            if details.get("error"):
                raise Stop(f"Alignment is READY but reports an error: {details['error']}")
            model = details.get("model_id") or next(
                (m["model_id"] for m in self.client.aligned_models(base_model_id=base_model)
                 if m.get("alignment_id") == s["alignment_id"]), None)
            if not model:
                raise Stop("Alignment is READY, but Nugen lists no model ID for it yet. Resume later.")
            self.save(model_id=model)
        print(f"Aligned model: {s['model_id']}")

        status_path = f"/models/{s['model_id']}/deployment/status"
        status = self.client.request("GET", status_path).get("status")
        if status == "UNDEPLOYED":
            if not deploy:
                raise Stop("Not deployed. Rerun with --execute --deploy to deploy it (may be billable).")
            self.create("deploy", "--deploy after checking its status", "POST", f"/models/{s['model_id']}/deployment")
            self.save(deployed_by_us=True, deploy_pending=False)
        if status != "DEPLOYED":
            self.poll("deployment", status_path, "DEPLOYED", set())
        print(f"Serving. Put NUGEN_ALIGNED_MODEL_ID={s['model_id']} in .env and refresh models in MockFlow.")

    def undeploy(self):
        if not self.state.get("deployed_by_us"):
            raise Stop("This script did not create a deployment, so it will not remove one.")
        path = f"/models/{self.state['model_id']}/deployment"
        self.client.request("DELETE", path)
        self.poll("undeploy", path + "/status", "UNDEPLOYED", set())
        self.save(deployed_by_us=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-model")
    ap.add_argument("--knowledge", type=Path, default=KNOWLEDGE, help="file to upload, default nugen/training.jsonl")
    ap.add_argument("--document-id", help="adopt an existing upload")
    ap.add_argument("--alignment-id", help="adopt an existing alignment project")
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--execute", action="store_true", help="really upload and create jobs")
    ap.add_argument("--deploy", action="store_true")
    ap.add_argument("--undeploy", action="store_true")
    ap.add_argument("--deadline", type=float, default=3600, help="seconds to wait per stage")
    args = ap.parse_args()
    load_dotenv(ROOT / ".env")
    aligner = Aligner(NugenClient(os.environ.get("NUGEN_API_KEY", "").strip()), deadline=args.deadline,
                      knowledge=args.knowledge)
    try:
        if args.list_models:
            for m in aligner.client.base_models(alignment_ready="true"):
                note = "" if m.get("inference_ready") else "   (no direct inference: base comparison impossible)"
                print(m["model_id"], "|", m.get("model_name"), note)
            return
        if not args.execute:
            print(f"Preview only. Nothing was sent.\nKnowledge file: {args.knowledge.name}, {len(args.knowledge.read_text(encoding='utf-8').split())} words")
            print("Steps: upload > wait READY > align > wait READY > resolve model ID > deploy (only with --deploy)")
            print("Saved progress:", json.dumps(aligner.state, indent=2) if aligner.state else "none")
            return
        if args.document_id:
            aligner.save(document_id=args.document_id, upload_pending=False)
        if args.alignment_id:
            aligner.save(alignment_id=args.alignment_id, align_pending=False)
        aligner.undeploy() if args.undeploy else aligner.run(args.base_model, args.deploy)
    except (Stop, ApiError) as e:
        detail = e.body.get("provider_detail", "") if isinstance(e, ApiError) else ""
        sys.exit(f"{e} {detail}".strip())


if __name__ == "__main__":
    main()
