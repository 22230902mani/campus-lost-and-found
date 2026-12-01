"""Symmetric encryption utilities for PrivateDetail fields."""
import base64
import hashlib
import json
from cryptography.fernet import Fernet
from django.conf import settings


def _get_fernet() -> Fernet:
    raw_key = getattr(settings, 'PRIVATE_DETAIL_KEY', '') or ''
    if raw_key:
        key_bytes = raw_key.encode('utf-8') if isinstance(raw_key, str) else raw_key
        return Fernet(key_bytes)
    digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_json(data: dict) -> bytes:
    """Encrypt a dictionary as a Fernet token."""
    payload = json.dumps(data, sort_keys=True).encode('utf-8')
    return _get_fernet().encrypt(payload)


def decrypt_json(token: bytes | memoryview | str) -> dict:
    """Decrypt a Fernet token back into a dictionary."""
    if not token:
        return {}
    if isinstance(token, memoryview):
        token = bytes(token)
    elif isinstance(token, str):
        token = token.encode('utf-8')
    raw = _get_fernet().decrypt(token)
    return json.loads(raw.decode('utf-8'))
