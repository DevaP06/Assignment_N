"""Blueprint contract v1: strict shape, semantic checks, and everything derived from a plan."""
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .errors import ApiError

INT_MAX = 2**31 - 1
RESERVED = {"id", "status", "created_at", "updated_at"}
Ident = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
State = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")]
FieldType = Annotated[
    str, StringConstraints(pattern=r"^(string|integer|boolean|ref:[a-z][a-z0-9_]{0,31})$")
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Transition(Strict):
    action: Ident
    source: State = Field(alias="from")
    to: State


class Workflow(Strict):
    initial: State
    states: list[State] = Field(min_length=2, max_length=8)
    transitions: list[Transition] = Field(min_length=1, max_length=16)

    @property
    def actions(self) -> list[str]:
        return list(dict.fromkeys(t.action for t in self.transitions))

    def edge(self, state: str, action: str) -> Transition | None:
        return next((t for t in self.transitions if (t.source, t.action) == (state, action)), None)


class Capacity(Strict):
    ref: Ident
    counter: Ident
    release_on: Ident


class Resource(Strict):
    name: Ident
    fields: dict[Ident, FieldType] = Field(min_length=1, max_length=8)
    workflow: Workflow | None = None
    capacity: Capacity | None = None

    @property
    def refs(self) -> dict[str, str]:
        """reference field -> target collection"""
        return {f: t[4:] for f, t in self.fields.items() if t.startswith("ref:")}


class Blueprint(Strict):
    version: int = Field(ge=1, le=1)
    name: Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"\S")]
    resources: list[Resource] = Field(min_length=1, max_length=4)

    def resource(self, name: str) -> Resource | None:
        return next((r for r in self.resources if r.name == name), None)

    def counters(self, name: str) -> set[str]:
        """Fields of collection `name` that some child uses as a capacity counter."""
        return {
            r.capacity.counter
            for r in self.resources
            if r.capacity and r.refs.get(r.capacity.ref) == name
        }

    def to_dict(self) -> dict:
        return self.model_dump(by_alias=True, exclude_none=True)


def _path(loc) -> str:
    out = ""
    for part in loc:
        if part == "[key]":
            continue
        out += f"[{part}]" if isinstance(part, int) else f".{part}" if out else str(part)
    return out or "blueprint"


def _explain(error) -> str:
    if error["type"] != "extra_forbidden":
        return error["msg"]
    key = error["loc"][-1]
    if key in ("workflow", "capacity"):
        return f"'{key}' is in the wrong place. It belongs directly on a resource, next to 'fields'"
    return f"Unknown key '{key}'. Remove it"


def _semantic_issues(bp: Blueprint) -> list[dict]:
    issues: list[dict] = []

    def bad(path, message):
        issues.append({"path": path, "message": message})

    names = [r.name for r in bp.resources]
    by_name = {r.name: r for r in bp.resources}
    for i, r in enumerate(bp.resources):
        at = f"resources[{i}]"
        if names.index(r.name) != i:
            bad(f"{at}.name", f"Duplicate resource '{r.name}'")
        for f in r.fields:
            if f in RESERVED:
                bad(f"{at}.fields.{f}", f"'{f}' is assigned by the server and cannot be declared")
        for f, target in r.refs.items():
            if target == r.name:
                bad(f"{at}.fields.{f}", "A resource cannot reference itself")
            elif target not in by_name:
                bad(f"{at}.fields.{f}", f"Unknown resource '{target}'")

        if wf := r.workflow:
            wat = f"{at}.workflow"
            states = set(wf.states)
            if len(states) != len(wf.states):
                bad(f"{wat}.states", "State names must be distinct")
            if wf.initial not in states:
                bad(f"{wat}.initial", f"Initial state '{wf.initial}' is not in states")
            seen = set()
            for j, t in enumerate(wf.transitions):
                tat = f"{wat}.transitions[{j}]"
                for key, value in (("from", t.source), ("to", t.to)):
                    if value not in states:
                        bad(f"{tat}.{key}", f"Unknown state '{value}'")
                if t.source == t.to:
                    bad(tat, "A transition must change the state")
                if (t.source, t.action) in seen:
                    bad(tat, f"Ambiguous: '{t.action}' from {t.source} is declared more than once")
                seen.add((t.source, t.action))
            reached, frontier = {wf.initial}, [wf.initial]
            while frontier:
                here = frontier.pop()
                for t in wf.transitions:
                    if t.source == here and t.to not in reached:
                        reached.add(t.to)
                        frontier.append(t.to)
            for s in wf.states:
                if s not in reached and wf.initial in states:
                    bad(f"{wat}.states", f"State '{s}' cannot be reached from {wf.initial}")

        if cap := r.capacity:
            cat = f"{at}.capacity"
            parent = by_name.get(r.refs.get(cap.ref, ""))
            if cap.ref not in r.refs:
                bad(f"{cat}.ref", f"'{cap.ref}' is not a reference field of {r.name}. "
                    + (f"Its reference fields: {', '.join(r.refs)}" if r.refs else "It has none"))
            elif parent and parent.fields.get(cap.counter) != "integer":
                bad(f"{cat}.counter", f"'{cap.counter}' is not an integer field of {parent.name}")
            if not r.workflow:
                bad(cat, "Capacity requires a workflow")
            else:
                edges = [t for t in r.workflow.transitions if t.action == cap.release_on]
                if not edges:
                    bad(f"{cat}.release_on", f"'{cap.release_on}' is not an action of {r.name}")
                exits = {t.source for t in r.workflow.transitions}
                for dest in sorted({t.to for t in edges} & exits):
                    bad(f"{cat}.release_on", f"Release must end in a terminal state, but {dest} has outgoing transitions")

    # Peel off resources whose targets are all resolved; whatever is left sits on or behind a cycle.
    left = {n: {t for t in r.refs.values() if t in by_name and t != n} for n, r in by_name.items()}
    while ready := [n for n, targets in left.items() if not targets & left.keys()]:
        for n in ready:
            del left[n]
    if left:
        bad("resources", "Cyclic references between " + ", ".join(sorted(left)))
    return issues


def validate(data: Any) -> Blueprint:
    """The only way into the runtime. Raises ApiError 422 with field-specific issues."""
    try:
        bp = Blueprint.model_validate(data)
        issues = _semantic_issues(bp)
    except ValidationError as e:
        issues = [{"path": _path(x["loc"]), "message": _explain(x)} for x in e.errors()]
    if issues:
        raise ApiError(422, "INVALID_BLUEPRINT", "The blueprint breaks the v1 contract", issues=issues)
    return bp


def derive_routes(bp: Blueprint) -> list[dict]:
    routes = []
    for r in bp.resources:
        base = f"/{r.name}"
        routes += [
            {"method": "POST", "path": base, "kind": "create", "resource": r.name},
            {"method": "GET", "path": base, "kind": "list", "resource": r.name},
            {"method": "GET", "path": f"{base}/{{id}}", "kind": "read", "resource": r.name},
        ]
        for action in r.workflow.actions if r.workflow else []:
            routes.append({"method": "POST", "path": f"{base}/{{id}}/{action}", "kind": "action",
                           "resource": r.name, "action": action})
    return routes


def openapi(bp: Blueprint, base_url: str) -> dict:
    """OpenAPI 3.1 for one mock, built from derive_routes so it cannot drift. Postman imports it."""

    def ref(name):
        return {"$ref": f"#/components/schemas/{name}"}

    def content(schema):
        return {"application/json": {"schema": schema}}

    schemas = {"Error": {"type": "object", "properties": {"error": {
        "type": "object", "required": ["code", "message"],
        "properties": {k: {"type": "string"} for k in ("code", "message", "field")}}}}}
    for r in bp.resources:
        props: dict[str, dict] = {}
        for f, t in r.fields.items():
            if t == "string":
                props[f] = {"type": "string", "minLength": 1, "maxLength": 256}
            elif t == "integer":
                low = 0 if f in bp.counters(r.name) else -INT_MAX - 1
                props[f] = {"type": "integer", "minimum": low, "maximum": INT_MAX}
            elif t == "boolean":
                props[f] = {"type": "boolean"}
            else:
                props[f] = {"type": "string", "description": f"ID of a record in {t[4:]}"}
        server = {"id": {"type": "string", "format": "uuid"}}
        if r.workflow:
            server["status"] = {"type": "string", "enum": r.workflow.states}
        server |= {k: {"type": "string", "format": "date-time"} for k in ("created_at", "updated_at")}
        schemas[f"{r.name}_input"] = {"type": "object", "additionalProperties": False,
                                      "required": list(props), "properties": props}
        full = props | server
        schemas[r.name] = {"type": "object", "required": list(full), "properties": full}

    paths: dict[str, dict] = {}
    for route in derive_routes(bp):
        name, kind = route["resource"], route["kind"]
        listing = {"type": "object", "properties": {
            "items": {"type": "array", "items": ref(name)}, "total": {"type": "integer"}}}
        op = {
            "operationId": "_".join(filter(None, (kind, name, route.get("action")))),
            "tags": [name],
            "responses": {
                "201" if kind == "create" else "200": {
                    "description": "OK", "content": content(listing if kind == "list" else ref(name))},
                "default": {"description": "Error", "content": content(ref("Error"))},
            },
        }
        if "{id}" in route["path"]:
            op["parameters"] = [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]
        if kind == "create":
            op["requestBody"] = {"required": True, "content": content(ref(f"{name}_input"))}
        paths.setdefault(route["path"], {})[route["method"].lower()] = op
    return {"openapi": "3.1.0", "info": {"title": bp.name, "version": "1"},
            "servers": [{"url": base_url}], "paths": paths, "components": {"schemas": schemas}}
