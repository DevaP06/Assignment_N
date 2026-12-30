from .conftest import example, launch


def test_health_without_key(client):
    assert client.get("/api/health").json() == {"status": "ok", "key_configured": False}
    assert "MockFlow" in client.get("/").text


def test_rail_golden_trace(client, rail):
    def seats():
        return client.get(f"{rail}/trains/{t}").json()["seats"]

    r = client.post(f"{rail}/trains", json={"name": "Deccan Express", "seats": 1})
    t = r.json()["id"]
    assert (r.status_code, seats()) == (201, 1)

    r = client.post(f"{rail}/bookings", json={"train_id": t, "passenger": "Asha"})
    b = r.json()["id"]
    assert (r.status_code, r.json()["status"], seats()) == (201, "PENDING", 0)

    r = client.post(f"{rail}/bookings/{b}/confirm", json={})
    assert (r.status_code, r.json()["status"], seats()) == (200, "CONFIRMED", 0)

    r = client.post(f"{rail}/bookings", json={"train_id": t, "passenger": "Mira"})
    assert (r.status_code, r.json()["error"]["code"], seats()) == (409, "CAPACITY_EXHAUSTED", 0)
    assert client.get(f"{rail}/bookings").json()["total"] == 1

    r = client.post(f"{rail}/bookings/{b}/cancel", json={})
    assert (r.status_code, r.json()["status"], seats()) == (200, "CANCELLED", 1)

    r = client.post(f"{rail}/bookings/{b}/cancel", json={})
    assert (r.status_code, r.json()["error"]["code"], seats()) == (409, "INVALID_TRANSITION", 1)

    listing = client.get(f"{rail}/bookings").json()
    assert listing["total"] == 1 and listing["items"][0]["status"] == "CANCELLED"

    r = client.post(f"{rail}/bookings", json={"train_id": t, "passenger": "Mira"})
    assert (r.status_code, r.json()["status"], seats()) == (201, "PENDING", 0)
    assert r.json()["id"] != b


def test_library_return_restores_once(client):
    base = launch(client, example("library"))
    book = client.post(f"{base}/books", json={"title": "Dune", "copies": 1}).json()["id"]
    loan = client.post(f"{base}/loans", json={"book_id": book, "reader": "Asha"}).json()
    assert loan["status"] == "BORROWED"
    assert client.post(f"{base}/loans/{loan['id']}/return").json()["status"] == "RETURNED"
    assert client.post(f"{base}/loans/{loan['id']}/return").status_code == 409
    assert client.get(f"{base}/books/{book}").json()["copies"] == 1


def test_source_labels_are_decided_by_the_server(client):
    bp = example("rail")
    assert client.post("/api/drafts/validate", json={"blueprint": bp}).json()["source"] == "sample"
    bp["name"] = "Edited"
    assert client.post("/api/drafts/validate", json={"blueprint": bp}).json()["source"] == "manual"


def test_control_errors_and_metadata(client, rail):
    assert client.post("/api/mocks", json={"draft_id": "x"}).json()["error"]["code"] == "DRAFT_NOT_FOUND"
    bad = client.post("/api/drafts/validate", json={"blueprint": {"version": 1}})
    assert bad.status_code == 422 and bad.json()["error"]["issues"]
    mock_id = rail.split("/")[-1]
    meta = client.get(f"/api/mocks/{mock_id}").json()
    assert meta["blueprint"] == example("rail") and len(meta["routes"]) == 8
    assert client.get(f"/api/mocks/{mock_id}/openapi.json").json()["servers"][0]["url"] == meta["base_url"]
    assert client.get(f"/api/mocks/{mock_id}/records").json() == {"trains": [], "bookings": []}


def test_browser_boundaries(client, rail):
    cors = {"Origin": "http://localhost:5173"}
    assert client.get(f"{rail}/trains", headers=cors).headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-origin" not in client.get("/api/health", headers=cors).headers
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
