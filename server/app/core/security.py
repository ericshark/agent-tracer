import base64
import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings

_hasher = PasswordHasher()

API_KEY_PREFIX = "at_"
_HKDF_SALT = b"agent-tracer-fernet-v1"
_HKDF_INFO = b"provider-credentials"
_OAUTH_STATE_HKDF_INFO = b"google-oauth-state"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext_key, sha256_hash, display_prefix)."""
    key = API_KEY_PREFIX + secrets.token_hex(24)
    return key, hash_api_key(key), key[:10]


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate_share_token() -> str:
    return secrets.token_urlsafe(32)


def _hkdf_fernet(secret: str, info: bytes = _HKDF_INFO) -> Fernet:
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=info,
    ).derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _oauth_state_fernet() -> MultiFernet:
    settings = get_settings()
    keys = [_hkdf_fernet(settings.secret_key, info=_OAUTH_STATE_HKDF_INFO)]
    if settings.secret_key_previous:
        keys.append(_hkdf_fernet(settings.secret_key_previous, info=_OAUTH_STATE_HKDF_INFO))
    return MultiFernet(keys)


def encrypt_oauth_state(value: str) -> str:
    return _oauth_state_fernet().encrypt(value.encode()).decode()


def decrypt_oauth_state(value: str, ttl: int) -> str | None:
    try:
        return _oauth_state_fernet().decrypt(value.encode(), ttl=ttl).decode()
    except (InvalidToken, Exception):
        return None


def _legacy_sha256_fernet(secret: str) -> Fernet:
    digest = hashlib.sha256(secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _fernet() -> MultiFernet:
    """Derive a MultiFernet supporting HKDF primary, legacy SHA-256 fallback,
    and optional `SECRET_KEY_PREVIOUS` rotation."""
    settings = get_settings()
    keys = [
        _hkdf_fernet(settings.secret_key),
        _legacy_sha256_fernet(settings.secret_key),
    ]
    if settings.secret_key_previous:
        keys.append(_hkdf_fernet(settings.secret_key_previous))
        keys.append(_legacy_sha256_fernet(settings.secret_key_previous))
    return MultiFernet(keys)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str | None:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, Exception):
        return None


def rotate_secret(value: str) -> str | None:
    try:
        return _fernet().rotate(value.encode()).decode()
    except (InvalidToken, Exception):
        return None


def mask_secret(value: str) -> str:
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "…" + value[-4:]
