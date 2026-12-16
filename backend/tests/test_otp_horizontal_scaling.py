"""
Unit and integration tests for Redis-backed OTP horizontal scaling across worker processes.
"""
import time
from unittest.mock import MagicMock
from services.otp_service import OTPService


class FakeRedisForOTP:
    """In-memory mock for Redis key-value and TTL operations used by OTPService."""

    def __init__(self):
        self.store = {}
        self.ttls = {}

    def set(self, key: str, value: str, ex: int = None):
        self.store[key] = value
        if ex:
            self.ttls[key] = time.time() + ex
        return True

    def get(self, key: str):
        if key not in self.store:
            return None
        if key in self.ttls and time.time() > self.ttls[key]:
            del self.store[key]
            del self.ttls[key]
            return None
        return self.store[key]

    def delete(self, *keys: str):
        for k in keys:
            self.store.pop(k, None)
            self.ttls.pop(k, None)
        return len(keys)

    def ttl(self, key: str):
        if key not in self.store:
            return -2
        if key in self.ttls:
            remaining = int(self.ttls[key] - time.time())
            return max(0, remaining)
        return -1

    def incr(self, key: str):
        val = int(self.store.get(key, 0)) + 1
        self.store[key] = str(val)
        return val

    def expire(self, key: str, seconds: int):
        self.ttls[key] = time.time() + seconds
        return True


def test_otp_created_on_worker_1_verified_on_worker_2():
    """Verify that an OTP created on Worker 1 can be verified on Worker 2 via shared Redis."""
    shared_redis = FakeRedisForOTP()

    worker_1_otp_svc = OTPService()
    worker_1_otp_svc.set_redis_client(shared_redis)

    worker_2_otp_svc = OTPService()
    worker_2_otp_svc.set_redis_client(shared_redis)

    token = "test-token-12345"
    email = "user@example.com"

    # Worker 1 generates OTP
    otp_code = worker_1_otp_svc.create_otp_session(token, email)
    assert f"otp:session:{token}" in shared_redis.store
    assert shared_redis.ttl(f"otp:session:{token}") > 0

    # Worker 2 does NOT have the token in its local memory
    assert token not in worker_2_otp_svc.otp_storage

    # Worker 2 verifies the OTP using Redis state
    valid, session_token, err = worker_2_otp_svc.verify_otp_and_issue_token(
        token, otp_code, client_ip="192.168.1.50"
    )
    assert valid is True
    assert session_token is not None
    assert err == ""

    # Single-use: OTP must now be burned from Redis
    assert shared_redis.get(f"otp:session:{token}") is None

    # Replay on Worker 1 or Worker 2 must fail
    replay_valid, _, replay_err = worker_1_otp_svc.verify_otp_and_issue_token(
        token, otp_code, client_ip="192.168.1.50"
    )
    assert replay_valid is False
    assert "not found" in replay_err.lower()


def test_otp_attempt_limits_shared_across_workers():
    """Verify that failed OTP attempts on Worker 1 count towards lockout on Worker 2."""
    shared_redis = FakeRedisForOTP()

    worker_1_otp_svc = OTPService()
    worker_1_otp_svc.set_redis_client(shared_redis)

    worker_2_otp_svc = OTPService()
    worker_2_otp_svc.set_redis_client(shared_redis)

    token = "test-token-limits"
    email = "user@example.com"

    # Worker 1 generates OTP
    worker_1_otp_svc.create_otp_session(token, email)

    # Worker 1 receives 2 invalid attempts
    for _ in range(2):
        valid, _, err = worker_1_otp_svc.verify_otp_and_issue_token(
            token, "000000", client_ip="192.168.1.50"
        )
        assert valid is False
        assert "Invalid OTP code" in err

    # Worker 2 receives the 3rd (final) invalid attempt
    valid, _, err = worker_2_otp_svc.verify_otp_and_issue_token(
        token, "000000", client_ip="192.168.1.50"
    )
    assert valid is False
    assert "Maximum OTP attempts" in err

    # Session must be burned
    assert shared_redis.get(f"otp:session:{token}") is None


def test_otp_redis_fallback_on_error():
    """Verify that when Redis fails, OTP operations fall back to local in-memory store."""
    failing_redis = MagicMock()
    failing_redis.set.side_effect = Exception("Redis connection lost")
    failing_redis.get.side_effect = Exception("Redis connection lost")

    otp_svc = OTPService()
    otp_svc.set_redis_client(failing_redis)

    token = "test-fallback-token"
    otp_code = otp_svc.create_otp_session(token, "test@example.com")
    assert token in otp_svc.otp_storage

    valid, session_token, err = otp_svc.verify_otp_and_issue_token(
        token, otp_code, client_ip="127.0.0.1"
    )
    assert valid is True
    assert session_token is not None


def test_otp_resend_resets_redis_attempts_and_concurrent_recipients_isolated():
    """BUG-005: Resending clears stale :attempts in Redis and concurrent recipients don't clobber each other."""
    shared_redis = FakeRedisForOTP()
    svc = OTPService()
    svc.set_redis_client(shared_redis)

    token = "multi-recipient-token"
    svc.create_otp_session(token, "alice@example.com")

    # Alice makes 2 failed attempts (out of 3)
    for _ in range(2):
        ok, _, _ = svc.verify_otp_and_issue_token(
            token, "000000", client_ip="10.0.0.1", email="alice@example.com"
        )
        assert ok is False

    # Alice requests a resend — must reset stale :attempts so she gets full retries
    code_alice_2 = svc.create_otp_session(token, "alice@example.com")
    ok, _, _ = svc.verify_otp_and_issue_token(
        token, "000000", client_ip="10.0.0.1", email="alice@example.com"
    )
    assert ok is False  # 1st fail on new OTP, NOT locked out!

    # Bob concurrently requests an OTP for the same file token
    code_bob = svc.create_otp_session(token, "bob@example.com")

    # Alice's OTP must still work even after Bob requested his!
    ok_alice, tok_alice, err_alice = svc.verify_otp_and_issue_token(
        token, code_alice_2, client_ip="10.0.0.1", email="alice@example.com"
    )
    assert ok_alice is True, f"Alice failed after Bob requested OTP: {err_alice}"
    assert tok_alice is not None

    # Bob's OTP also works independently
    ok_bob, tok_bob, err_bob = svc.verify_otp_and_issue_token(
        token, code_bob, client_ip="10.0.0.2", email="bob@example.com"
    )
    assert ok_bob is True, f"Bob failed: {err_bob}"
    assert tok_bob is not None


def test_second_recipient_otp_does_not_overwrite_unscoped_fallback_or_reset_attempts():
    """POST-IMPL-003: Second recipient requesting OTP must not reset first recipient's unscoped :attempts or code."""
    shared_redis = FakeRedisForOTP()
    svc = OTPService()
    svc.set_redis_client(shared_redis)

    token = "unscoped-isolation-token"
    code_alice = svc.create_otp_session(token, "alice@example.com")

    # Two wrong unscoped attempts against Alice's session
    for _ in range(2):
        ok, _, _ = svc.verify_otp_and_issue_token(token, "000000", client_ip="10.0.0.1")
        assert ok is False

    # Bob concurrently requests an OTP for the same file token
    code_bob = svc.create_otp_session(token, "bob@example.com")

    # Bob's code must NOT work unscoped, and the preserved 2 prior failed attempts mean
    # this 3rd attempt immediately hits MAX_OTP_ATTEMPTS (instead of being reset to 0 by Bob).
    ok_wrong, _, err_wrong = svc.verify_otp_and_issue_token(token, code_bob, client_ip="10.0.0.1")
    assert ok_wrong is False
    assert "maximum" in err_wrong.lower()

    # Alice's unscoped fallback was burned on lockout (cannot be replayed with code_alice)
    ok_after, _, err_after = svc.verify_otp_and_issue_token(token, code_alice, client_ip="10.0.0.1")
    assert ok_after is False
    assert "not found" in err_after.lower()

    # Meanwhile Bob can still verify with his own scoped email
    ok_bob, tok_bob, err_bob = svc.verify_otp_and_issue_token(
        token, code_bob, client_ip="10.0.0.2", email="bob@example.com"
    )
    assert ok_bob is True, f"Bob failed: {err_bob}"
    assert tok_bob is not None
