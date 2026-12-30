"""Generic interpreter: a validated blueprint plus SQLite. Knows no domain names, calls no model."""
import json
import sqlite3
from uuid import uuid4

from .blueprint import INT_MAX, Blueprint, Resource
from .errors import ApiError
from .storage import Store, now


def load_mock(store: Store, mock_id: str) -> tuple[sqlite3.Row, Blueprint]:
    row = store.one("SELECT * FROM mocks WHERE id=?", (mock_id,))
    if not row:
        raise ApiError(404, "MOCK_NOT_FOUND", "No such mock")
    return row, Blueprint.model_validate_json(row["blueprint_json"])


def _load(store: Store, mock_id: str, resource: str) -> tuple[Blueprint, Resource]:
    _, bp = load_mock(store, mock_id)
    r = bp.resource(resource)
    if not r:
        raise ApiError(404, "RESOURCE_NOT_FOUND", f"This mock has no resource '{resource}'")
    return bp, r


def _flat(row: sqlite3.Row) -> dict:
    return {"id": row["id"], **json.loads(row["data_json"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _fetch(db, mock_id, resource, record_id) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM records WHERE mock_id=? AND resource=? AND id=?",
                      (mock_id, resource, record_id)).fetchone()


def _save(db, mock_id, resource, record_id, data) -> None:
    db.execute("UPDATE records SET data_json=?, updated_at=? WHERE mock_id=? AND resource=? AND id=?",
               (json.dumps(data), now(), mock_id, resource, record_id))


def _insert(db, mock_id, resource, data) -> str:
    record_id, ts = str(uuid4()), now()
    db.execute("INSERT INTO records VALUES (?,?,?,?,?,?)",
               (mock_id, resource, record_id, json.dumps(data), ts, ts))
    return record_id


def _check_body(bp: Blueprint, r: Resource, body) -> dict:
    def bad(field, message):
        raise ApiError(422, "INVALID_FIELD", message, field)

    if not isinstance(body, dict):
        raise ApiError(422, "INVALID_BODY", "Send a JSON object")
    for key in body:
        if key == "status":
            bad("status", "status is managed by the workflow; call an action instead")
        if key not in r.fields:
            raise ApiError(422, "UNKNOWN_FIELD", f"{r.name} has no writable field '{key[:64]}'", key[:64])
    for field, kind in r.fields.items():
        if field not in body:
            bad(field, f"{field} is required")
        value = body[field]
        if kind == "integer":
            if type(value) is not int or not -INT_MAX - 1 <= value <= INT_MAX:
                bad(field, f"{field} must be a whole number in the 32-bit range")
            if value < 0 and field in bp.counters(r.name):
                bad(field, f"{field} is a capacity counter and cannot be negative")
        elif kind == "boolean":
            if type(value) is not bool:
                bad(field, f"{field} must be true or false")
        else:  # string or ref
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                bad(field, f"{field} must be a nonblank string of at most 256 characters")
            if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
                bad(field, f"{field} contains invalid Unicode")
    return {f: body[f] for f in r.fields}


def _adjust_counter(db, mock_id, bp: Blueprint, r: Resource, data: dict, delta: int) -> None:
    """Move exactly one unit on the referenced parent. The caller holds the write lock."""
    cap = r.capacity
    parent, parent_id = r.refs[cap.ref], data[cap.ref]
    parent_data = json.loads(_fetch(db, mock_id, parent, parent_id)["data_json"])
    value = parent_data[cap.counter] + delta
    if value < 0:
        raise ApiError(409, "CAPACITY_EXHAUSTED", f"No {cap.counter} left on this {parent} record", cap.ref)
    if value > INT_MAX:
        raise ApiError(409, "COUNTER_OVERFLOW", f"{cap.counter} cannot grow any further", cap.ref)
    _save(db, mock_id, parent, parent_id, parent_data | {cap.counter: value})


def create(store: Store, mock_id: str, resource: str, body) -> dict:
    bp, r = _load(store, mock_id, resource)
    data = _check_body(bp, r, body)
    if r.workflow:
        data["status"] = r.workflow.initial
    with store.write() as db:
        for field, target in r.refs.items():
            if not _fetch(db, mock_id, target, data[field]):
                raise ApiError(404, "REFERENCE_NOT_FOUND", f"No {target} record has this ID", field)
        if r.capacity:
            _adjust_counter(db, mock_id, bp, r, data, -1)
        record_id = _insert(db, mock_id, resource, data)
        return _flat(_fetch(db, mock_id, resource, record_id))


def act(store: Store, mock_id: str, resource: str, record_id: str, action: str) -> dict:
    bp, r = _load(store, mock_id, resource)
    if not r.workflow or action not in r.workflow.actions:
        raise ApiError(404, "ACTION_NOT_FOUND", f"{resource} has no action '{action}'")
    with store.write() as db:
        row = _fetch(db, mock_id, resource, record_id)
        if not row:
            raise ApiError(404, "RECORD_NOT_FOUND", f"No {resource} record has this ID")
        data = json.loads(row["data_json"])
        edge = r.workflow.edge(data["status"], action)
        if not edge:
            raise ApiError(409, "INVALID_TRANSITION",
                           f"Cannot {action} a {resource} record that is {data['status']}", "status")
        if r.capacity and r.capacity.release_on == action:
            _adjust_counter(db, mock_id, bp, r, data, +1)
        _save(db, mock_id, resource, record_id, data | {"status": edge.to})
        return _flat(_fetch(db, mock_id, resource, record_id))


def read(store: Store, mock_id: str, resource: str, record_id: str) -> dict:
    _load(store, mock_id, resource)
    with store.read() as db:
        row = _fetch(db, mock_id, resource, record_id)
    if not row:
        raise ApiError(404, "RECORD_NOT_FOUND", f"No {resource} record has this ID")
    return _flat(row)


def list_records(store: Store, mock_id: str, resource: str) -> dict:
    # ponytail: returns the whole collection; add limit/offset if a mock ever holds thousands
    _load(store, mock_id, resource)
    rows = store.all("SELECT * FROM records WHERE mock_id=? AND resource=? ORDER BY rowid", (mock_id, resource))
    return {"items": [_flat(row) for row in rows], "total": len(rows)}


def snapshot(store: Store, mock_id: str) -> dict:
    """All records from one consistent read, for the inspector. Does not touch the request log."""
    _, bp = load_mock(store, mock_id)
    out = {r.name: [] for r in bp.resources}
    for row in store.all("SELECT * FROM records WHERE mock_id=? ORDER BY rowid", (mock_id,)):
        out[row["resource"]].append(_flat(row))
    return out
