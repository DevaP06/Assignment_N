import copy

import pytest

from backend.app.blueprint import derive_routes, openapi, validate
from backend.app.errors import ApiError

from .conftest import example


def paths(bp):
    return {(r["method"], r["path"]) for r in derive_routes(validate(bp))}


def test_rail_derives_eight_routes():
    assert paths(example("rail")) == {
        ("POST", "/trains"), ("GET", "/trains"), ("GET", "/trains/{id}"),
        ("POST", "/bookings"), ("GET", "/bookings"), ("GET", "/bookings/{id}"),
        ("POST", "/bookings/{id}/confirm"), ("POST", "/bookings/{id}/cancel")}
    assert len(derive_routes(validate(example("rail")))) == 8


def test_library_routes_and_roundtrip():
    assert ("POST", "/loans/{id}/return") in paths(example("library"))
    assert validate(example("library")).to_dict() == example("library")


def test_openapi_matches_routes():
    bp = validate(example("rail"))
    doc = openapi(bp, "http://x")
    assert {(m.upper(), p) for p, ops in doc["paths"].items() for m in ops} == paths(example("rail"))
    assert doc["components"]["schemas"]["trains_input"]["properties"]["seats"]["minimum"] == 0


R, B = 0, 1  # trains, bookings


def _set(bp, keys, value):
    for k in keys[:-1]:
        bp = bp[k]
    bp[keys[-1]] = value


WF = ("resources", B, "workflow")
CAP = ("resources", B, "capacity")


@pytest.mark.parametrize("keys,value,path", [
    (("extra",), 1, "extra"),
    (("version",), 2, "version"),
    (("version",), True, "version"),
    (("version",), "1", "version"),
    (("name",), "   ", "name"),
    (("name",), "x" * 81, "name"),
    (("resources",), [], "resources"),
    (("resources", R, "name"), "Trains", "resources[0].name"),
    (("resources", R, "name"), "trains\n", "resources[0].name"),
    (("resources", R, "fields"), {}, "resources[0].fields"),
    (("resources", R, "fields", "price"), "float", "resources[0].fields.price"),
    (("resources", R, "fields", "status"), "string", "resources[0].fields.status"),
    (("resources", R, "fields", "id"), "string", "resources[0].fields.id"),
    (("resources", R, "fields", "me"), "ref:trains", "resources[0].fields.me"),
    (("resources", R, "fields", "b"), "ref:bookings", "resources"),
    (("resources", B, "fields", "train_id"), "ref:planes", "resources[1].fields.train_id"),
    ((*WF, "initial"), "NOPE", "resources[1].workflow.initial"),
    ((*WF, "states"), ["PENDING", "CONFIRMED", "CANCELLED", "LOST"], "resources[1].workflow.states"),
    ((*WF, "states"), ["PENDING", "CONFIRMED", "CANCELLED", "PENDING"], "resources[1].workflow.states"),
    ((*WF, "transitions", 0, "to"), "GONE", "resources[1].workflow.transitions[0].to"),
    ((*WF, "transitions", 0, "to"), "PENDING", "resources[1].workflow.transitions[0]"),
    ((*WF, "transitions", 0, "action"), "cancel", "resources[1].workflow.transitions[1]"),
    ((*WF, "transitions", 0, "guard"), "x > 1", "resources[1].workflow.transitions[0].guard"),
    ((*CAP, "ref"), "passenger", "resources[1].capacity.ref"),
    ((*CAP, "counter"), "name", "resources[1].capacity.counter"),
    ((*CAP, "release_on"), "refund", "resources[1].capacity.release_on"),
    ((*CAP, "release_on"), "confirm", "resources[1].capacity.release_on"),  # CONFIRMED is not terminal
    ((*CAP, "amount"), 2, "resources[1].capacity.amount"),
    (WF, None, "resources[1].capacity"),
])
def test_rejects(keys, value, path):
    bp = copy.deepcopy(example("rail"))
    _set(bp, keys, value)
    with pytest.raises(ApiError) as e:
        validate(bp)
    assert path in [i["path"] for i in e.value.body["issues"]], e.value.body


def test_duplicate_resource_and_limits():
    bp = example("rail")
    bp["resources"].append(copy.deepcopy(bp["resources"][0]))
    with pytest.raises(ApiError):
        validate(bp)
    for junk in (None, [], "x", {}):
        with pytest.raises(ApiError):
            validate(junk)


def test_reopenable_cycle_is_allowed():
    assert validate({"version": 1, "name": "Issues", "resources": [{
        "name": "issues", "fields": {"title": "string"},
        "workflow": {"initial": "OPEN", "states": ["OPEN", "DONE"], "transitions": [
            {"action": "close", "from": "OPEN", "to": "DONE"},
            {"action": "reopen", "from": "DONE", "to": "OPEN"}]}}]})
