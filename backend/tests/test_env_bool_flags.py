"""Tests for boolean environment parsing and production detection (SEC-004 & BE-005)."""

from fastapi.responses import JSONResponse
from core import config, env_validator, security


def test_parse_bool_env_strictness(monkeypatch):
    """'false', '0', 'no', '' must all parse as False; 'true', '1', 'yes' parse as True."""
    for falsy in ("false", "FALSE", "0", "no", "", "   "):
        monkeypatch.setenv("TEST_BOOL_VAR", falsy)
        assert config.parse_bool_env("TEST_BOOL_VAR") is False

    for truthy in ("true", "TRUE", "True", "1", "yes"):
        monkeypatch.setenv("TEST_BOOL_VAR", truthy)
        assert config.parse_bool_env("TEST_BOOL_VAR") is True

    monkeypatch.delenv("TEST_BOOL_VAR", raising=False)
    assert config.parse_bool_env("TEST_BOOL_VAR", default=False) is False
    assert config.parse_bool_env("TEST_BOOL_VAR", default=True) is True


def test_is_production_false_string_does_not_enable_hsts_or_prod_webhook(monkeypatch):
    """SEC-004 & POST-IMPL-005: IS_PRODUCTION='false' and RENDER='false'/'0' must not enable production."""
    monkeypatch.setenv("IS_PRODUCTION", "false")
    for falsy_render in ("", "false", "0", "no", "off"):
        monkeypatch.setenv("RENDER", falsy_render)
        assert config.is_production_env() is False
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("REQUIRE_2FA", "false")

    assert config.is_production_env() is False

    status = env_validator.get_validation_status()
    assert status["production_mode"] is False
    assert status["2fa_enabled"] is False

    resp = security.add_security_headers(JSONResponse({"ok": True}))
    assert "Strict-Transport-Security" not in resp.headers

    # Mock socket resolution to public IP so http:// is allowed in dev mode
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 80))],
    )
    assert security.validate_webhook_url("http://example.com/hook") is True


def test_is_production_true_or_render_enables_prod_controls(monkeypatch):
    """SEC-004 & BE-005: IS_PRODUCTION='true' or RENDER='true' enables prod CORS/HSTS/HTTPS."""
    monkeypatch.setenv("IS_PRODUCTION", "false")
    monkeypatch.setenv("RENDER", "true")

    assert config.is_production_env() is True

    # allowed_origins must choose allowed_origins_production (excluding localhost:3000) when RENDER is set even if IS_PRODUCTION=false
    monkeypatch.setattr(config.settings, "is_production", False)
    monkeypatch.setattr(config.settings, "frontend_url", "https://prod.example.com")
    origins = config.settings.allowed_origins
    assert "http://localhost:5173" not in origins
    assert "http://localhost:3000" not in origins
    assert "https://prod.example.com" in origins

    resp = security.add_security_headers(JSONResponse({"ok": True}))
    assert "Strict-Transport-Security" in resp.headers

    # Plain HTTP webhook must be rejected in production mode
    assert security.validate_webhook_url("http://example.com/hook") is False


def test_parse_max_concurrent_decrypts(monkeypatch):
    """PERF-005: parse_max_concurrent_decrypts safely handles valid, empty, invalid, and <=0 values."""
    from core.concurrency import parse_max_concurrent_decrypts

    assert parse_max_concurrent_decrypts("3") == 3
    assert parse_max_concurrent_decrypts("") == 10
    assert parse_max_concurrent_decrypts("abc") == 10
    assert parse_max_concurrent_decrypts("0") == 10
    assert parse_max_concurrent_decrypts("-5") == 10

    monkeypatch.setenv("MAX_CONCURRENT_DECRYPTS", "4")
    assert parse_max_concurrent_decrypts() == 4

