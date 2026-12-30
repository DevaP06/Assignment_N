"""Control plane: models, drafts, launch and metadata."""
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, field_validator

from . import engine
from .blueprint import Blueprint, derive_routes, openapi, validate
from .errors import ApiError
from .nugen import PROMPT_VERSION, parse_output, problems_in
from .storage import now

router = APIRouter(prefix="/api")
SAMPLES = {
    p.stem: json.loads(p.read_text(encoding="utf-8"))
    for p in sorted((Path(__file__).parents[2] / "examples").glob("*.json"))
}


class DraftIn(BaseModel):
    description: str = Field(min_length=1, max_length=2000)
    model_id: str = Field(min_length=1, max_length=200)

    @field_validator("description")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Describe the API first")
        return v


class RepairIn(DraftIn):
    raw: str = Field(min_length=1, max_length=8000)


class ValidateIn(BaseModel):
    blueprint: Any


class LaunchIn(BaseModel):
    draft_id: str


def save_draft(store, bp: Blueprint, source: str, model_id=None, prompt_version=None, latency_ms=None) -> dict:
    draft_id = str(uuid4())
    with store.write() as db:
        db.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?)",
                   (draft_id, json.dumps(bp.to_dict()), source, model_id, prompt_version, latency_ms, now()))
    return {"draft_id": draft_id, "blueprint": bp.to_dict(), "preview": {"routes": derive_routes(bp)},
            "source": source, "model_id": model_id, "prompt_version": prompt_version, "latency_ms": latency_ms}


def describe_mock(request: Request, row, bp: Blueprint) -> dict:
    return {"mock_id": row["id"], "name": row["name"],
            "base_url": f"{str(request.base_url).rstrip('/')}/m/{row['id']}",
            "source": row["source"], "model_id": row["model_id"], "prompt_version": row["prompt_version"],
            "created_at": row["created_at"], "blueprint": bp.to_dict(), "routes": derive_routes(bp)}


@router.get("/health")
def health(request: Request):
    request.app.state.store.one("SELECT 1")
    return {"status": "ok", "key_configured": bool(request.app.state.nugen.api_key)}


@router.get("/samples")
def samples():
    return SAMPLES


@router.get("/models")
def models(request: Request, refresh: bool = False):
    """Calls Nugen only with refresh=true; otherwise returns the last verified catalog."""
    state = request.app.state
    if refresh:
        warnings = []
        found = [{"model_id": m["model_id"], "model_name": m.get("model_name") or m["model_id"], "source": "base",
                  "ready": True, "preferred": m["model_id"] == state.base_model_id}
                 for m in state.nugen.base_models(inference_ready="true") if m.get("inference_ready") is True]
        try:
            found += [{"model_id": m["model_id"], "model_name": m.get("model_name") or m["model_id"],
                       "source": "aligned", "ready": True, "preferred": m["model_id"] == state.aligned_model_id}
                      for m in state.nugen.aligned_models(deployment_status="DEPLOYED")
                      if m.get("deployment_status") == "DEPLOYED"]
        except ApiError as e:
            warnings.append(f"Aligned models could not be checked: {e}")
        ids = {m["model_id"] for m in found}
        for configured in (state.base_model_id, state.aligned_model_id):
            if configured and configured not in ids:
                warnings.append(f"Configured model {configured} is not ready for inference.")
        state.catalog = {"models": found, "warnings": warnings, "refreshed_at": now()}
    return {"key_configured": bool(state.nugen.api_key), **state.catalog}


@router.post("/drafts")
def generate(body: DraftIn, request: Request):
    return _generate(body, request.app.state)


@router.post("/drafts/repair")
def repair(body: RepairIn, request: Request):
    """One user-triggered attempt to fix a rejected output. The problems are recomputed here, not trusted."""
    problems = problems_in(body.raw)
    if not problems:
        raise ApiError(409, "NOTHING_TO_REPAIR", "This output already passes validation", "raw")
    return _generate(body, request.app.state, (body.raw, problems))


def _generate(body: DraftIn, state, repair: tuple[str, str] | None = None):
    if not state.nugen.api_key:
        state.nugen.request("GET", "/")  # raises MISSING_CREDENTIALS without any network access
    model = next((m for m in state.catalog["models"] if m["model_id"] == body.model_id), None)
    if not model:
        raise ApiError(409, "MODEL_NOT_VERIFIED", "Refresh the model list and choose a ready model.", "model_id")
    content, latency = state.nugen.complete(body.model_id, body.description, repair)
    origin = {"source": model["source"], "model_id": body.model_id,
              "prompt_version": PROMPT_VERSION + ("+repair1" if repair else ""), "latency_ms": latency}
    try:
        result = parse_output(content)
    except ApiError as e:
        e.body.update(origin)
        raise
    if isinstance(result, str):
        return {"clarification": result, **origin}
    return save_draft(state.store, result, **origin)


@router.post("/drafts/validate")
def validate_draft(body: ValidateIn, request: Request):
    bp = validate(body.blueprint)
    # Decided here, not by the client: a sample counts as one only while it is unmodified.
    source = "sample" if any(bp.to_dict() == s for s in SAMPLES.values()) else "manual"
    return save_draft(request.app.state.store, bp, source)


@router.post("/mocks", status_code=201)
def launch(body: LaunchIn, request: Request):
    store = request.app.state.store
    draft = store.one("SELECT * FROM drafts WHERE id=?", (body.draft_id,))
    if not draft:
        raise ApiError(404, "DRAFT_NOT_FOUND", "No such draft", "draft_id")
    bp = validate(json.loads(draft["blueprint_json"]))
    mock_id = uuid4().hex
    with store.write() as db:
        db.execute("INSERT INTO mocks VALUES (?,?,?,?,?,?,?)",
                   (mock_id, bp.name, draft["blueprint_json"], draft["source"], draft["model_id"],
                    draft["prompt_version"], now()))
    return get_mock(mock_id, request)


@router.get("/mocks")
def list_mocks(request: Request):
    rows = request.app.state.store.all(
        "SELECT id AS mock_id, name, source, model_id, created_at FROM mocks ORDER BY rowid DESC")
    return {"items": [dict(r) for r in rows], "total": len(rows)}


@router.get("/mocks/{mock_id}")
def get_mock(mock_id: str, request: Request):
    return describe_mock(request, *engine.load_mock(request.app.state.store, mock_id))


@router.get("/mocks/{mock_id}/logs")
def logs(mock_id: str, request: Request):
    store = request.app.state.store
    engine.load_mock(store, mock_id)
    rows = store.all("SELECT id, method, path, status_code, elapsed_ms, error_code, created_at "
                     "FROM logs WHERE mock_id=? ORDER BY id DESC LIMIT 50", (mock_id,))
    return {"items": [dict(r) for r in rows]}


@router.get("/mocks/{mock_id}/records")
def records(mock_id: str, request: Request):
    return engine.snapshot(request.app.state.store, mock_id)


@router.get("/mocks/{mock_id}/openapi.json")
def mock_openapi(mock_id: str, request: Request):
    mock = get_mock(mock_id, request)
    return openapi(Blueprint.model_validate(mock["blueprint"]), mock["base_url"])
