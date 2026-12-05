import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from claudio_maestro.app import create_app
from claudio_maestro.security import DESKTOP_WS_AUTH_PREFIX

TOKEN = "a" * 64
ORIGIN = "tauri://localhost"
BASE = "http://127.0.0.1:6660"
AUTH = DESKTOP_WS_AUTH_PREFIX + TOKEN


def desktop_client():
    return TestClient(
        create_app(desktop_token=TOKEN, desktop_origin=ORIGIN),
        base_url=BASE,
        headers={"origin": ORIGIN, "x-maestro": "1", "authorization": f"Bearer {TOKEN}"},
    )


def test_desktop_http_requires_the_launch_token():
    with desktop_client() as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"authorization": ""}).status_code == 403
        assert client.get("/api/health", headers={"authorization": "Bearer wrong"}).status_code == 403
        assert client.get("/api/health", headers={"x-maestro": ""}).status_code == 403


def test_desktop_http_only_allows_the_webview_origin():
    with desktop_client() as client:
        response = client.get("/api/health", headers={"origin": "https://evil.example"})
        assert response.status_code == 403


def test_desktop_cors_is_restricted_to_the_webview():
    with desktop_client() as client:
        response = client.options(
            "/api/health",
            headers={
                "authorization": "",
                "x-maestro": "",
                "access-control-request-method": "GET",
                "access-control-request-headers": "authorization,content-type,x-maestro",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert response.headers["access-control-allow-origin"] != "*"
        response = client.get("/api/health")
        assert response.headers["access-control-allow-origin"] == ORIGIN


def test_web_mode_does_not_accept_the_desktop_origin_or_cors():
    with TestClient(create_app(), base_url=BASE, headers={"origin": ORIGIN, "x-maestro": "1"}) as client:
        assert client.get("/api/health").status_code == 403
        assert "access-control-allow-origin" not in client.get("/api/health").headers


@pytest.mark.parametrize("path", ["/ws", "/ws/terminal/session"])
def test_desktop_websockets_require_origin_and_token(path):
    with desktop_client() as client:
        with pytest.raises(WebSocketDisconnect) as missing:
            with client.websocket_connect(
                f"ws://127.0.0.1:6660{path}",
                headers={"origin": ORIGIN, "x-maestro": "1", "authorization": ""},
                subprotocols=["maestro.v1"],
            ):
                pass
        assert missing.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as wrong:
            with client.websocket_connect(
                f"ws://127.0.0.1:6660{path}",
                headers={"origin": "https://evil.example"},
                subprotocols=["maestro.v1", AUTH],
            ):
                pass
        assert wrong.value.code == 1008
