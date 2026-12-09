"""Google OAuth 2.0 (Authorization Code + PKCE) and OIDC ID token verification."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Request

from app.config import get_settings
from app.core.security import decrypt_oauth_state, encrypt_oauth_state

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})

OAUTH_STATE_COOKIE = "at_oauth_state"
OAUTH_STATE_COOKIE_PATH = "/api/auth/google"
OAUTH_STATE_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 60
OAUTH_HTTP_TIMEOUT = 10.0

_JWKS_DEFAULT_TTL = 3600
_JWKS_MIN_TTL = 60
_JWKS_MAX_TTL = 86400
_JWKS_REFRESH_COOLDOWN = 30
_MAX_AGE_RE = re.compile(r"max-age=(\d+)", re.IGNORECASE)


class GoogleOAuthError(Exception):
    """Expected Google OAuth failure carrying a safe UI error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str


@dataclass(frozen=True)
class OAuthStatePayload:
    state: str
    nonce: str
    code_verifier: str
    next_path: str
    redirect_uri: str


_jwks_lock = asyncio.Lock()
_jwks_keys: dict[str, dict] = {}
_jwks_expires_at: float = 0.0
_jwks_fetched_at: float = 0.0


def reset_jwks_cache() -> None:
    """Clear the cached Google JWKS keys (used by tests)."""
    global _jwks_keys, _jwks_expires_at, _jwks_fetched_at
    _jwks_keys = {}
    _jwks_expires_at = 0.0
    _jwks_fetched_at = 0.0


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sanitize_next_path(raw: str | None) -> str:
    """Allow only safe same-origin relative paths for post-login redirects."""
    if not raw:
        return "/projects"
    candidate = raw.strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        return "/projects"
    if "\\" in candidate or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        return "/projects"
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return "/projects"
    if parts.path == "/login" or parts.path.startswith("/login/") or parts.path.startswith("/api/"):
        return "/projects"
    return candidate


def _origin_from_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    parts = urlsplit(raw_url)
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return None


def resolve_redirect_uri(request: Request) -> str:
    """Return the Google OAuth callback URI, bounded to configured origins."""
    settings = get_settings()
    explicit = (settings.google_oauth_redirect_uri or "").strip()
    if explicit:
        return explicit

    allowed = [origin.rstrip("/") for origin in settings.cors_origin_list if origin.strip()]
    allowed_set = set(allowed)

    candidates: list[str] = []
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if fwd_host:
        scheme = fwd_proto if fwd_proto in ("http", "https") else request.url.scheme
        candidates.append(f"{scheme}://{fwd_host}")

    referer_origin = _origin_from_url(request.headers.get("referer"))
    if referer_origin:
        candidates.append(referer_origin)

    request_origin = _origin_from_url(str(request.url))
    if request_origin:
        candidates.append(request_origin)

    for candidate in candidates:
        normalized = candidate.rstrip("/")
        if normalized in allowed_set:
            return f"{normalized}/api/auth/google/callback"

    if allowed:
        return f"{allowed[0]}/api/auth/google/callback"

    raise GoogleOAuthError("google_unavailable", "Google OAuth redirect origin is not configured")


def _generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def create_oauth_flow(request: Request, next_raw: str | None) -> tuple[str, str]:
    """Create a Google authorize URL and an encrypted state cookie payload."""
    settings = get_settings()
    client_id = (settings.google_oauth_client_id or "").strip()
    if not client_id or not settings.google_oauth_enabled:
        raise GoogleOAuthError("google_unavailable", "Google sign-in is not configured")

    redirect_uri = resolve_redirect_uri(request)
    next_path = sanitize_next_path(next_raw)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier, code_challenge = _generate_pkce_pair()

    sealed_cookie = encrypt_oauth_state(
        json.dumps(
            {
                "state": state,
                "nonce": nonce,
                "code_verifier": code_verifier,
                "next_path": next_path,
                "redirect_uri": redirect_uri,
            },
            separators=(",", ":"),
        )
    )
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    return f"{GOOGLE_AUTH_URL}?{query}", sealed_cookie


def open_oauth_state(cookie_value: str | None) -> OAuthStatePayload:
    """Decrypt and validate the OAuth state cookie."""
    if not cookie_value:
        raise GoogleOAuthError("google_state_invalid", "Missing OAuth state cookie")
    raw = decrypt_oauth_state(cookie_value, ttl=OAUTH_STATE_TTL_SECONDS)
    if raw is None:
        raise GoogleOAuthError("google_state_invalid", "Expired or invalid OAuth state cookie")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise GoogleOAuthError("google_state_invalid", "Malformed OAuth state cookie") from exc
    if not isinstance(data, dict):
        raise GoogleOAuthError("google_state_invalid", "Invalid OAuth state structure")
    required = ("state", "nonce", "code_verifier", "next_path", "redirect_uri")
    if not all(isinstance(data.get(k), str) and data[k] for k in required):
        raise GoogleOAuthError("google_state_invalid", "Incomplete OAuth state payload")
    return OAuthStatePayload(
        state=data["state"],
        nonce=data["nonce"],
        code_verifier=data["code_verifier"],
        next_path=sanitize_next_path(data["next_path"]),
        redirect_uri=data["redirect_uri"],
    )


async def exchange_code_for_id_token(
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> str:
    """Exchange an authorization code at Google's token endpoint and return the ID token."""
    try:
        async with httpx.AsyncClient(
            timeout=OAUTH_HTTP_TIMEOUT, follow_redirects=False
        ) as http_client:
            response = await http_client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                },
                headers={"Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise GoogleOAuthError("google_failed", "Failed to reach Google token endpoint") from exc

    if response.status_code != 200:
        raise GoogleOAuthError(
            "google_failed", f"Google token endpoint returned {response.status_code}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise GoogleOAuthError("google_failed", "Google token response was not JSON") from exc

    id_token = payload.get("id_token") if isinstance(payload, dict) else None
    if not isinstance(id_token, str) or not id_token:
        raise GoogleOAuthError("google_failed", "Google token response omitted id_token")
    return id_token


def _parse_cache_ttl(cache_control: str | None) -> int:
    if not cache_control:
        return _JWKS_DEFAULT_TTL
    match = _MAX_AGE_RE.search(cache_control)
    if not match:
        return _JWKS_DEFAULT_TTL
    ttl = int(match.group(1))
    return max(_JWKS_MIN_TTL, min(_JWKS_MAX_TTL, ttl))


async def _get_google_jwks(*, force_refresh: bool = False) -> dict[str, dict]:
    global _jwks_keys, _jwks_expires_at, _jwks_fetched_at
    now = time.monotonic()
    if not force_refresh and _jwks_keys and now < _jwks_expires_at:
        return _jwks_keys

    async with _jwks_lock:
        now = time.monotonic()
        if not force_refresh and _jwks_keys and now < _jwks_expires_at:
            return _jwks_keys
        if force_refresh and _jwks_keys and (now - _jwks_fetched_at) < _JWKS_REFRESH_COOLDOWN:
            return _jwks_keys

        try:
            async with httpx.AsyncClient(
                timeout=OAUTH_HTTP_TIMEOUT, follow_redirects=False
            ) as http_client:
                response = await http_client.get(
                    GOOGLE_JWKS_URL, headers={"Accept": "application/json"}
                )
        except httpx.HTTPError as exc:
            if _jwks_keys:
                return _jwks_keys
            raise GoogleOAuthError("google_failed", "Failed to fetch Google signing keys") from exc

        if response.status_code != 200:
            if _jwks_keys:
                return _jwks_keys
            raise GoogleOAuthError(
                "google_failed", f"Google JWKS endpoint returned {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise GoogleOAuthError("google_failed", "Google JWKS response was not JSON") from exc

        raw_keys = body.get("keys") if isinstance(body, dict) else None
        if not isinstance(raw_keys, list):
            raise GoogleOAuthError("google_failed", "Google JWKS payload had no keys list")

        parsed: dict[str, dict] = {}
        for item in raw_keys:
            if (
                isinstance(item, dict)
                and item.get("kty") == "RSA"
                and isinstance(item.get("kid"), str)
                and isinstance(item.get("n"), str)
                and isinstance(item.get("e"), str)
            ):
                parsed[item["kid"]] = item

        if not parsed:
            raise GoogleOAuthError("google_failed", "Google JWKS payload had no usable RSA keys")

        ttl = _parse_cache_ttl(response.headers.get("cache-control"))
        _jwks_keys = parsed
        _jwks_fetched_at = now
        _jwks_expires_at = now + ttl
        return _jwks_keys


def _rsa_public_key_from_jwk(jwk: dict) -> rsa.RSAPublicKey:
    try:
        n = int.from_bytes(_b64url_decode(jwk["n"]), "big")
        e = int.from_bytes(_b64url_decode(jwk["e"]), "big")
        return rsa.RSAPublicNumbers(e, n).public_key()
    except Exception as exc:
        raise GoogleOAuthError("google_failed", "Invalid RSA key in Google JWKS") from exc


async def verify_google_id_token(
    id_token: str,
    *,
    client_id: str,
    expected_nonce: str,
    now: float | None = None,
) -> GoogleIdentity:
    """Cryptographically verify a Google OIDC ID token and return the user identity."""
    parts = id_token.split(".")
    if len(parts) != 3:
        raise GoogleOAuthError("google_failed", "Malformed Google ID token")
    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise GoogleOAuthError("google_failed", "Unable to decode Google ID token") from exc

    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise GoogleOAuthError("google_failed", "Invalid Google ID token JSON")
    if header.get("alg") != "RS256":
        raise GoogleOAuthError("google_failed", "Unexpected Google ID token algorithm")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise GoogleOAuthError("google_failed", "Google ID token missing key ID")

    jwks = await _get_google_jwks(force_refresh=False)
    jwk = jwks.get(kid)
    if jwk is None:
        jwks = await _get_google_jwks(force_refresh=True)
        jwk = jwks.get(kid)
    if jwk is None:
        raise GoogleOAuthError("google_failed", "Google ID token signing key not found")

    public_key = _rsa_public_key_from_jwk(jwk)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise GoogleOAuthError("google_failed", "Invalid Google ID token signature") from exc

    current_time = time.time() if now is None else now
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise GoogleOAuthError("google_failed", "Unexpected Google ID token issuer")

    aud = claims.get("aud")
    if isinstance(aud, str):
        aud_ok = secrets.compare_digest(aud, client_id)
    elif isinstance(aud, list):
        azp = claims.get("azp")
        aud_ok = (
            client_id in aud
            and isinstance(azp, str)
            and secrets.compare_digest(azp, client_id)
        )
    else:
        aud_ok = False
    if not aud_ok:
        raise GoogleOAuthError("google_failed", "Google ID token audience mismatch")

    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or current_time > exp + CLOCK_SKEW_SECONDS:
        raise GoogleOAuthError("google_failed", "Google ID token expired")

    iat = claims.get("iat")
    if iat is not None and (
        not isinstance(iat, (int, float)) or iat > current_time + CLOCK_SKEW_SECONDS
    ):
        raise GoogleOAuthError("google_failed", "Google ID token issued in the future")

    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not secrets.compare_digest(nonce, expected_nonce):
        raise GoogleOAuthError("google_state_invalid", "Google ID token nonce mismatch")

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip() or len(sub) > 255:
        raise GoogleOAuthError("google_failed", "Google ID token missing subject")

    email_verified = claims.get("email_verified")
    if email_verified is not True:
        raise GoogleOAuthError("google_email_unverified", "Google account email is not verified")

    raw_email = claims.get("email")
    if not isinstance(raw_email, str):
        raise GoogleOAuthError("google_failed", "Google ID token missing email")
    email = raw_email.strip().lower()
    if not email or "@" not in email or len(email) > 320:
        raise GoogleOAuthError("google_failed", "Google ID token had invalid email")

    raw_name = claims.get("name") or claims.get("given_name") or email.split("@", 1)[0]
    name = (raw_name if isinstance(raw_name, str) else "").strip()[:120] or "User"

    return GoogleIdentity(sub=sub.strip(), email=email, name=name)
