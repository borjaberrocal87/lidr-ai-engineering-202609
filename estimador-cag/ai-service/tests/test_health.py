from starlette.testclient import TestClient


def test_health_returns_liveness_only(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"]
    assert body["env"]
    # Liveness puro: no debe filtrar la configuración del despliegue.
    assert set(body.keys()) == {"status", "service", "env"}
