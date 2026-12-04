"""Symmetric encryption for third-party tokens at rest (Fernet).

Key: ``INTEGRATIONS_TOKEN_KEY`` (a Fernet key) when set, else derived from SECRET_KEY.
Rotating SECRET_KEY without setting the key therefore disconnects integrations.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet():
    key = getattr(settings, 'INTEGRATIONS_TOKEN_KEY', '') or ''
    if not key:
        digest = hashlib.sha256(('myr-integrations:' + (settings.SECRET_KEY or '')).encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt(value):
    return _fernet().encrypt((value or '').encode()).decode() if value else ''


def decrypt(value):
    if not value:
        return ''
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        return ''
