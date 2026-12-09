from fastapi.testclient import TestClient


def test_health_is_public(client: TestClient):
    r = client.get("/health", headers={"X-Auth-Token": ""})
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_unknown_route_requires_token(client: TestClient):
    r = client.get("/recordings", headers={"X-Auth-Token": "wrong"})
    assert r.status_code == 401


def test_cors_preflight_from_renderer(client: TestClient):
    r = client.options(
        "/recordings",
        headers={
            "Origin": "null",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-auth-token",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "null"
