from fastapi.testclient import TestClient

from moneyfollow.app import create_app
from moneyfollow.service import Watcher
from tests.conftest import FakeNotifier


def test_account_lifecycle(watcher: Watcher) -> None:
    with TestClient(create_app(watcher)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/accounts").json() == []

        created = client.post("/api/accounts", json={"handle": "@cloudflare"})
        assert created.status_code == 201
        assert created.json()["username"] == "cloudflare"
        listed = client.get("/api/accounts").json()
        assert [a["handle"] for a in listed] == ["cloudflare"]

        def add(handle: str) -> int:
            response = client.post("/api/accounts", json={"handle": handle})
            return int(response.status_code)

        assert add("cloudflare") == 409
        assert add("nobody") == 404
        assert add("bad handle!") == 422

        assert client.delete("/api/accounts/cloudflare").status_code == 204
        assert client.delete("/api/accounts/cloudflare").status_code == 404
        assert client.get("/api/accounts").json() == []


def test_status_alerts_and_test_alert(
    watcher: Watcher, notifier: FakeNotifier
) -> None:
    with TestClient(create_app(watcher)) as client:
        assert client.get("/api/status").json()["state"] == "stopped"
        assert client.get("/api/alerts").json() == []

        assert client.post("/api/test-alert").status_code == 204
        assert notifier.sent == ["moneyfollow test: following no accounts yet"]

        notifier.fail = True
        assert client.post("/api/test-alert").status_code == 502
