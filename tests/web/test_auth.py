"""Auth helper unit tests."""
from __future__ import annotations

from hubed_audio_learn.web.auth import SessionAuth, password_matches


def test_password_matches_constant_time():
    assert password_matches("s3cret", "s3cret") is True
    assert password_matches("s3cret", "wrong") is False
    assert password_matches("", "anything") is False  # empty config never matches


def test_cookie_round_trip():
    auth = SessionAuth(secret="signing-key", password="s3cret")
    token = auth.make_token()
    assert auth.verify_token(token) is True
    assert auth.verify_token("tampered") is False


def test_verify_token_rejects_other_secret():
    a = SessionAuth(secret="key-a", password="pw")
    b = SessionAuth(secret="key-b", password="pw")
    assert b.verify_token(a.make_token()) is False
