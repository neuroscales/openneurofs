"""Lazy token resolution: argument, then env var, then keyring."""
from __future__ import annotations

import os

ENV_VAR = "OPENNEURO_API_KEY"
KEYRING_SERVICE = "openneuro"


def resolve_token(token: str | None = None) -> str | None:
    if token:
        return token
    if os.environ.get(ENV_VAR):
        return os.environ[ENV_VAR]
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, "key")
    except Exception:  # keyring missing or broken: anonymous access
        return None
