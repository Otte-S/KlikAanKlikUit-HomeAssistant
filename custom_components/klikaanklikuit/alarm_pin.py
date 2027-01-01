"""Create and verify salted alarm PIN verifiers off the event loop.

A short numeric PIN remains vulnerable to offline guessing if storage is stolen.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import TypeGuard

from .const import valid_alarm_pin

_ITERATIONS = 600_000
_PREFIX = f"pbkdf2_sha256${_ITERATIONS}$"
_FORMAT = re.compile(r"pbkdf2_sha256\$600000\$[0-9a-f]{32}\$[0-9a-f]{64}\Z")


def valid_pin_verifier(value: object) -> TypeGuard[str]:
    """Reject malformed or unsupported verifiers rather than accepting a PIN."""
    return isinstance(value, str) and _FORMAT.fullmatch(value) is not None


def hash_alarm_pin(pin: str) -> str:
    """Create an independently salted PBKDF2 verifier; run in an executor."""
    if not valid_alarm_pin(pin):
        raise ValueError("Invalid alarm PIN")
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), salt, _ITERATIONS)
    return f"{_PREFIX}{salt.hex()}${derived.hex()}"


def verify_alarm_pin(pin: object, verifier: object) -> bool:
    """Verify a PIN against a supported verifier; run in an executor."""
    if not valid_alarm_pin(pin) or not valid_pin_verifier(verifier):
        return False
    _, _, salt_hex, digest_hex = verifier.split("$")
    derived = hashlib.pbkdf2_hmac(
        "sha256", pin.encode("ascii"), bytes.fromhex(salt_hex), _ITERATIONS
    )
    return hmac.compare_digest(derived, bytes.fromhex(digest_hex))
