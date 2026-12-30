import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.app import engine

from .conftest import example, launch, make_client


def code(res):
    return res.status_code, res.json()["error"]["code"]


def book(client, base, train, who="Asha"):
    return client.post(f"{base}/bookings", json={"train_id": train, "passenger": who})


def add_train(client, base, seats=1):
    res = client.post(f"{base}/trains", json={"name": "Deccan Express", "seats": seats})
    assert res.status_code == 201
    return res.json()["id"]


def seats(client, base, train):
    return client.get(f"{base}/trains/{train}").json()["seats"]


@pytest.mark.parametrize("body,field", [
    ({"name": "X", "seats": -1}, "seats"),
    ({"name": "X", "seats": True}, "seats"),
    ({"name": "X", "seats": 1.0}, "seats"),
    ({"name": "X", "seats": "1"}, "seats"),
    ({"name": "X", "seats": 2**31}, "seats"),
    ({"name": "X"}, "seats"),
    ({"name": "  ", "seats": 1}, "name"),
    ({"name": "x" * 257, "seats": 1}, "name"),
    ({"name": "\ud800", "seats": 1}, "name"),
    ({"name": "X", "seats": 1, "color": "red"}, "color"),
])
def test_invalid_fields_mutate_nothing(client, rail, body, field):
    res = client.post(f"{rail}/trains", content=json.dumps(body))
    assert res.status_code == 422 and res.json()["error"]["field"] == field
    assert client.get(f"{rail}/trains").json() == {"items": [], "total": 0}


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", '{"name":"a","name":"b","seats":1}',
                                 '{"name":"a","seats":NaN}', pytest.param("[" * 100_000, id="deep")])
def test_malformed_bodies(client, rail, raw):
    assert client.post(f"{rail}/trains", content=raw).status_code == 422


def test_status_and_reference_rules(client, rail):
    train = add_train(client, rail)
    res = client.post(f"{rail}/bookings", json={"train_id": train, "passenger": "A", "status": "CONFIRMED"})
    assert res.status_code == 422 and res.json()["error"]["field"] == "status"
    assert code(book(client, rail, "missing")) == (404, "REFERENCE_NOT_FOUND")
    assert book(client, rail, 7).status_code == 422
    assert seats(client, rail, train) == 1

    b = book(client, rail, train).json()["id"]
    assert code(book(client, rail, b)) == (404, "REFERENCE_NOT_FOUND")  # ID from the wrong collection
    assert client.post(f"{rail}/bookings/{b}/cancel").status_code == 200  # empty body
    assert code(client.post(f"{rail}/bookings/{b}/confirm", json={})) == (409, "INVALID_TRANSITION")
    assert client.post(f"{rail}/bookings/{b}/cancel", json={"x": 1}).status_code == 422
    assert seats(client, rail, train) == 1


def test_not_found_and_method_errors(client, rail):
    train = add_train(client, rail)
    assert code(client.get("/m/nope/trains")) == (404, "MOCK_NOT_FOUND")
    assert code(client.get(f"{rail}/planes")) == (404, "RESOURCE_NOT_FOUND")
    assert code(client.get(f"{rail}/trains/nope")) == (404, "RECORD_NOT_FOUND")
    assert code(client.post(f"{rail}/bookings/nope/cancel")) == (404, "RECORD_NOT_FOUND")
    assert code(client.post(f"{rail}/bookings/nope/explode")) == (404, "ACTION_NOT_FOUND")
    assert code(client.post(f"{rail}/trains/{train}/cancel")) == (404, "ACTION_NOT_FOUND")
    for method, path in (("DELETE", f"/trains/{train}"), ("PATCH", f"/trains/{train}"),
                         ("PUT", "/trains"), ("GET", "/bookings/x/cancel")):
        assert code(client.request(method, rail + path)) == (405, "METHOD_NOT_ALLOWED")


def race(count, call):
    barrier = Barrier(count)

    def go(i):
        barrier.wait()
        return call(i).status_code

    with ThreadPoolExecutor(count) as pool:
        return sorted(pool.map(go, range(count)))


def test_last_unit_race(client, rail):
    """Every request opens its own SQLite connection."""
    for _ in range(10):
        before = client.get(f"{rail}/bookings").json()["total"]
        train = add_train(client, rail)
        assert race(2, lambda i: book(client, rail, train, f"P{i}")) == [201, 409]
        assert seats(client, rail, train) == 0
        assert client.get(f"{rail}/bookings").json()["total"] == before + 1


def test_concurrent_release_restores_once(client, rail):
    train = add_train(client, rail)
    b = book(client, rail, train).json()["id"]
    assert race(5, lambda i: client.post(f"{rail}/bookings/{b}/cancel")) == [200, 409, 409, 409, 409]
    assert seats(client, rail, train) == 1


def test_failure_between_decrement_and_insert_rolls_back(client, rail, monkeypatch):
    train = add_train(client, rail)

    def boom(db, *args):
        left = db.execute("SELECT data_json FROM records WHERE id=?", (train,)).fetchone()[0]
        assert json.loads(left)["seats"] == 0  # the decrement really happened inside the transaction
        raise RuntimeError("disk on fire")

    with monkeypatch.context() as m:
        m.setattr(engine, "_insert", boom)
        assert code(book(client, rail, train)) == (500, "INTERNAL_ERROR")
    assert seats(client, rail, train) == 1
    assert client.get(f"{rail}/bookings").json()["total"] == 0
    assert book(client, rail, train).status_code == 201


def test_isolation_and_restart(tmp_path):
    db = tmp_path / "a.db"
    first = make_client(db)
    one, two = launch(first, example("rail")), launch(first, example("rail"))
    train = add_train(first, one)
    assert first.get(f"{two}/trains").json()["total"] == 0
    assert code(book(first, two, train)) == (404, "REFERENCE_NOT_FOUND")
    b = book(first, one, train).json()

    again = make_client(db)
    assert again.get("/api/mocks").json()["total"] == 2
    assert again.get(f"{one}/bookings/{b['id']}").json() == b
    assert code(book(again, one, train)) == (409, "CAPACITY_EXHAUSTED")


def test_logs_are_metadata_only_and_bounded(client, rail):
    mock_id = rail.split("/")[-1]
    train = add_train(client, rail)
    book(client, rail, train, "Secret Name")
    book(client, rail, train, "Secret Name")
    client.get(f"{rail}/trains?token=hunter2")
    res = client.get(f"/api/mocks/{mock_id}/logs")
    items = res.json()["items"]
    assert [(i["method"], i["status_code"], i["error_code"]) for i in items] == [
        ("GET", 200, None), ("POST", 409, "CAPACITY_EXHAUSTED"), ("POST", 201, None), ("POST", 201, None)]
    assert "Secret" not in res.text and "hunter2" not in res.text
    for _ in range(55):
        client.get(f"{rail}/trains")
    assert len(client.get(f"/api/mocks/{mock_id}/logs").json()["items"]) == 50


def test_log_failure_does_not_change_outcome(client, rail):
    with client.app.state.store.write() as db:
        db.execute("DROP TABLE logs")
    add_train(client, rail)
    assert client.get(f"{rail}/trains").json()["total"] == 1


def test_engine_has_no_domain_names(client):
    """A renamed domain with new actions, two refs and one reopenable flow, no code changes."""
    clinic = {"version": 1, "name": "Clinic", "resources": [
        {"name": "wards", "fields": {"free_beds": "integer", "open": "boolean"}},
        {"name": "patients", "fields": {"nick": "string"}},
        {"name": "stays", "fields": {"ward": "ref:wards", "patient": "ref:patients"},
         "workflow": {"initial": "ADMITTED", "states": ["ADMITTED", "OBSERVED", "LEFT"], "transitions": [
             {"action": "observe", "from": "ADMITTED", "to": "OBSERVED"},
             {"action": "readmit", "from": "OBSERVED", "to": "ADMITTED"},
             {"action": "discharge", "from": "OBSERVED", "to": "LEFT"}]},
         "capacity": {"ref": "ward", "counter": "free_beds", "release_on": "discharge"}}]}
    c, base = client, launch(client, clinic)
    w = c.post(f"{base}/wards", json={"free_beds": 1, "open": False}).json()["id"]
    p = c.post(f"{base}/patients", json={"nick": "J"}).json()["id"]
    s = c.post(f"{base}/stays", json={"ward": w, "patient": p}).json()
    assert s["status"] == "ADMITTED"
    beds = []
    for action in ("observe", "readmit", "observe", "discharge"):
        assert c.post(f"{base}/stays/{s['id']}/{action}").status_code == 200
        beds.append(c.get(f"{base}/wards/{w}").json()["free_beds"])
    assert beds == [0, 0, 0, 1]
