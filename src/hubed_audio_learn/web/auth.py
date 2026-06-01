"""Shared-password authentication: signed session cookie + route guard."""
from __future__ import annotations

import hmac

from itsdangerous import BadSignature, URLSafeTimedSerializer

COOKIE_NAME = "audio_learn_session"
MAX_AGE_SECONDS = 60 * 60 * 24 * 30  # 30 days


def password_matches(configured: str, provided: str) -> bool:
    """Constant-time compare. An empty configured password never matches."""
    if not configured:
        return False
    return hmac.compare_digest(configured, provided)


class SessionAuth:
    def __init__(self, *, secret: str, password: str):
        self._password = password
        self._serializer = URLSafeTimedSerializer(secret, salt="audio-learn-session")

    def check_password(self, provided: str) -> bool:
        return password_matches(self._password, provided)

    def make_token(self) -> str:
        return self._serializer.dumps({"ok": True})

    def verify_token(self, token: str) -> bool:
        try:
            self._serializer.loads(token, max_age=MAX_AGE_SECONDS)
            return True
        except (BadSignature, Exception):
            return False
