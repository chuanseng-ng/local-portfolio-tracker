from flask.testing import FlaskClient


def test_healthz_is_public(client: FlaskClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json == {"status": "ok"}
