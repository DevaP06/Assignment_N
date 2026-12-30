"""App factory, error mapping and the mock request surface."""
import logging
import os
import sqlite3
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import control, engine
from .errors import ApiError, strict_json
from .nugen import NugenClient
from .storage import Store, now

ROOT = Path(__file__).parents[2]
log = logging.getLogger("mockflow")


def _respond(request: Request, e: ApiError) -> JSONResponse:
    request.state.error_code = e.code
    return JSONResponse({"error": e.body}, e.status)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request, e):
        return _respond(request, e)

    @app.exception_handler(HTTPException)
    async def http_error(request, e):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(e.status_code, "HTTP_ERROR")
        response = _respond(request, ApiError(e.status_code, code, str(e.detail)))
        response.headers.update(e.headers or {})
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, e):
        first = e.errors()[0]
        field = ".".join(str(p) for p in first["loc"] if p != "body")
        return _respond(request, ApiError(422, "INVALID_REQUEST", first["msg"], field or None))

    @app.exception_handler(sqlite3.OperationalError)
    async def database(request, e):
        log.error("database error: %s", e)
        return _respond(request, ApiError(503, "DATABASE_UNAVAILABLE", "The local database is busy. Try again."))


async def _json_body(request: Request, *, empty_ok=False):
    raw = await request.body()
    if empty_ok and not raw.strip():
        return {}
    try:
        return strict_json(raw)
    except ValueError as e:
        raise ApiError(422, "INVALID_JSON", f"Request body is not valid JSON ({e})") from None


def _mock_app(store: Store) -> FastAPI:
    """Static handlers for every mock. Launching one adds a row, never a route."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    _install_error_handlers(app)

    @app.middleware("http")
    async def record(request: Request, call_next):
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("mock request failed")
            response = _respond(request, ApiError(500, "INTERNAL_ERROR", "Unexpected error; nothing was saved"))
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        path = request.url.path  # metadata only: no query string, headers or body
        entry = (request.method, path[:300], response.status_code, elapsed,
                 getattr(request.state, "error_code", None), now(), path.split("/")[2])

        def write():
            with store.write() as db:
                db.execute("INSERT INTO logs(mock_id, method, path, status_code, elapsed_ms, error_code, created_at) "
                           "SELECT id,?,?,?,?,?,? FROM mocks WHERE id=?", entry)
        try:
            await run_in_threadpool(write)
        except sqlite3.Error:  # the operation already committed; losing a log line must not change its outcome
            log.exception("could not write request log")
        return response

    # A frontend on another localhost port calls the mock from the browser. /api stays same-origin.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.post("/{mock_id}/{resource}", status_code=201)
    async def create(mock_id: str, resource: str, request: Request):
        return await run_in_threadpool(engine.create, store, mock_id, resource, await _json_body(request))

    @app.get("/{mock_id}/{resource}")
    def list_records(mock_id: str, resource: str):
        return engine.list_records(store, mock_id, resource)

    @app.get("/{mock_id}/{resource}/{record_id}")
    def read(mock_id: str, resource: str, record_id: str):
        return engine.read(store, mock_id, resource, record_id)

    @app.post("/{mock_id}/{resource}/{record_id}/{action}")
    async def act(mock_id: str, resource: str, record_id: str, action: str, request: Request):
        if await _json_body(request, empty_ok=True) != {}:
            raise ApiError(422, "INVALID_BODY", "Actions take an empty body or {}")
        return await run_in_threadpool(engine.act, store, mock_id, resource, record_id, action)

    return app


def create_app(db_path: str | Path, api_key: str = "", base_model_id: str = "", aligned_model_id: str = "",
               transport: httpx.BaseTransport | None = None) -> FastAPI:
    app = FastAPI(title="MockFlow control API")
    # Loopback only, and only under loopback names: blocks DNS-rebinding pages from spending credits.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.state.store = Store(db_path)
    app.state.nugen = NugenClient(api_key, transport)
    app.state.base_model_id, app.state.aligned_model_id = base_model_id, aligned_model_id
    app.state.catalog = {"models": [], "warnings": [], "refreshed_at": None}
    _install_error_handlers(app)
    app.include_router(control.router)
    app.mount("/m", _mock_app(app.state.store))
    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True))
    return app


def from_env() -> FastAPI:
    load_dotenv(ROOT / ".env")

    def env(name):
        return os.environ.get(name, "").strip()

    return create_app(env("MOCKFLOW_DB") or ROOT / "data" / "mockflow.db",
                      env("NUGEN_API_KEY"), env("NUGEN_BASE_MODEL_ID"), env("NUGEN_ALIGNED_MODEL_ID"))
