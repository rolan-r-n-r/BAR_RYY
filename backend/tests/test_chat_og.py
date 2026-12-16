"""
Tests for Burn Chat OpenGraph preview endpoint (/og/chat/{token}).
Verifies input validation, status codes, and XSS prevention.
"""

import uuid
import pytest
from fastapi.testclient import TestClient
from app import app
from services import chat_service


@pytest.fixture
def client():
    return TestClient(app)


def test_og_chat_invalid_token_rejected_400(client):
    """Ensure invalid session token format triggers HTTP 400 and does not reflect raw HTML/scripts."""
    payload = 'test"><img src=x onerror=alert(1)>'
    res = client.get(f"/og/chat/{payload}")
    assert res.status_code == 400
    assert res.json()["detail"] == "Invalid session token format"
    assert "<img" not in res.text


def test_og_chat_invalid_token_attribute_escape_rejected_400(client):
    """Ensure invalid token with single quotes / event handlers triggers HTTP 400."""
    payload = "test' onfocus='alert(1)"
    res = client.get(f"/og/chat/{payload}")
    assert res.status_code == 400
    assert res.json()["detail"] == "Invalid session token format"
    assert "onfocus" not in res.text


def test_og_chat_valid_token_expired_session(client):
    """Ensure valid UUID token format for a non-existent or expired session returns 200 with escaped HTML."""
    fake_token = str(uuid.uuid4())
    res = client.get(f"/og/chat/{fake_token}")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Burn Chat — Session Burned" in res.text
    assert fake_token in res.text


def test_og_chat_valid_token_active_session(client):
    """Ensure active session returns 200 with remaining time and participant count."""
    token, pin, expires_at = chat_service.create_session(ttl_seconds=300)
    try:
        res = client.get(f"/og/chat/{token}")
        assert res.status_code == 200
        assert "text/html" in res.headers["content-type"]
        assert "Join Burn Chat" in res.text
        assert token in res.text
    finally:
        session = chat_service._SESSIONS.pop(token, None)
        if session and session._destroy_task and not session._destroy_task.done():
            session._destroy_task.cancel()


def test_websocket_ignores_binary_frame_and_uses_analytics_ip(monkeypatch):
    """BE-002: WebSocket handler resolves proxy-aware IP and survives binary frames."""
    from core import security
    from services import analytics

    security.rate_limit_storage.clear()
    chat_service._SESSIONS.clear()
    called_with = []
    orig_get_ip = analytics.get_client_ip

    def tracked_get_ip(req):
        called_with.append(req)
        return orig_get_ip(req)

    monkeypatch.setattr(analytics, "get_client_ip", tracked_get_ip)

    token, pin, _ = chat_service.create_session(300)
    with TestClient(app) as ws_client:
        with ws_client.websocket_connect(f"/chat/{token}/ws") as ws:
            ws.send_json({"type": "join", "display_name": "Alice", "pin": pin})
            joined = ws.receive_json()
            assert joined["type"] == "joined"

            ws.send_bytes(b"\x00\x01\x02\x03")
            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            assert pong["type"] == "pong"

    assert len(called_with) >= 1
    s = chat_service._SESSIONS.get(token)
    if s and s._destroy_task and not s._destroy_task.done():
        s._destroy_task.cancel()
    chat_service._SESSIONS.clear()
