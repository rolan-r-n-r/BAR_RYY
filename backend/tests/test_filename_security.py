"""Regression tests for SEC-007, SEC-009, and BE-004 (filename sanitization & CLI path safety)."""

from core import security
from utils import crypto_utils, decrypt_bar


def test_sanitize_filename_blocks_cross_platform_traversal_and_leading_dots():
    """SEC-009: Backslash traversal sequences and multiple leading dots must be stripped on all OSes."""
    assert security.sanitize_filename(r"..\..\secret.txt") == "secret.txt"
    assert security.sanitize_filename("../../.ssh/authorized_keys") == "authorized_keys"
    assert security.sanitize_filename("....htaccess") == "htaccess"
    assert security.sanitize_filename("...") == "unnamed_file"
    assert security.sanitize_filename(r"C:\Windows\System32\drivers\etc\hosts") == "hosts"


def test_validate_filename_allows_common_punctuation_and_blocks_controls():
    """BE-004: Valid common punctuation passes while traversal and control chars fail."""
    assert security.validate_filename("John's Report.pdf") is True
    assert security.validate_filename("Q1, Q2 (Final).xlsx") is True
    assert security.validate_filename("C++_notes+v1@home#2=ok&good.txt") is True

    assert security.validate_filename("../evil.txt") is False
    assert security.validate_filename("bad\r\nname.txt") is False
    assert security.validate_filename("bad;rm.txt") is False


def test_decrypt_bar_cli_prevents_path_traversal_write(tmp_path):
    """SEC-007: decrypt_bar CLI must sanitize malicious embedded filenames and stay within output_dir."""
    out_dir = tmp_path / "extracted"
    outside_target = tmp_path / "pwned.txt"
    payload = b"decrypted cli content"
    metadata = {
        "filename": "../pwned.txt",
        "created_at": "2026-12-16T00:00:00Z",
        "max_views": 0,
        "current_views": 0,
        "expires_at": None,
        "password_protected": False,
        "storage_mode": "client",
        "file_hash": crypto_utils.calculate_file_hash(payload),
    }
    key = crypto_utils.generate_key()
    bar_bytes = crypto_utils.pack_bar_file(crypto_utils.encrypt_file(payload, key), metadata, key)
    bar_file = tmp_path / "malicious.bar"
    bar_file.write_bytes(bar_bytes)

    ok = decrypt_bar.decrypt_bar_file(str(bar_file), output_dir=str(out_dir))
    assert ok is True
    assert not outside_target.exists()
    extracted = out_dir / "pwned.txt"
    assert extracted.exists()
    assert extracted.read_bytes() == payload
