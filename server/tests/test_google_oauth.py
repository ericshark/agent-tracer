import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from app.config import get_settings
from app.core.google_oauth import (
    GOOGLE_JWKS_URL,
    GOOGLE_TOKEN_URL,
    OAUTH_STATE_COOKIE,
    reset_jwks_cache,
    sanitize_next_path,
)
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx import AsyncClient

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _int_to_b64url(value: int) -> str:
    byte_len = max(1, (value.bit_length() + 7) // 8)
    return _b64url(value.to_bytes(byte_len, "big"))


@pytest.fixture(scope="module")
def rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "kid": "test-google-kid-1",
        "n": _int_to_b64url(pub_numbers.n),
        "e": _int_to_b64url(pub_numbers.e),
    }
    return private_key, jwk


def _sign_id_token(private_key, claims: dict, *, kid: str = "test-google-kid-1") -> str:
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode())
    payload_b64 = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header_b64}.{payload_b64}.{_b64url(sig)}"


def _patch_google_http(monkeypatch, *, jwk: dict, token_handler):
    """Route Google token and JWKS HTTP calls through an in-memory httpx mock transport."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == GOOGLE_JWKS_URL:
            return httpx.Response(
                200,
                json={"keys": [jwk]},
                headers={"Cache-Control": "public, max-age=3600"},
            )
        if url == GOOGLE_TOKEN_URL:
            return token_handler(request)
        raise AssertionError(f"Unexpected outbound URL: {url}")

    transport = httpx.MockTransport(handler)

    def mocked_async_client(*args, **kwargs):
        kwargs["transport"] = transport
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr("app.core.google_oauth.httpx.AsyncClient", mocked_async_client)


@pytest.fixture
def enable_google_oauth(monkeypatch):
    reset_jwks_cache()
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "google_oauth_client_id",
        "test-google-client-id.apps.googleusercontent.com",
    )
    monkeypatch.setattr(settings, "google_oauth_client_secret", "test-google-client-secret")
    monkeypatch.setattr(
        settings, "google_oauth_redirect_uri", "http://test/api/auth/google/callback"
    )
    yield settings
    reset_jwks_cache()


async def test_providers_disabled_by_default(client: AsyncClient, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "google_oauth_client_id", None)
    monkeypatch.setattr(settings, "google_oauth_client_secret", None)

    providers = await client.get("/api/auth/providers")
    assert providers.status_code == 200
    assert providers.json() == {"google": False}

    start = await client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    assert start.headers["location"] == "/login?error=google_unavailable"


async def test_google_oauth_new_user_flow_and_passwordless_delete(
    client: AsyncClient, enable_google_oauth, rsa_keypair, monkeypatch
):
    private_key, jwk = rsa_keypair

    providers = await client.get("/api/auth/providers")
    assert providers.status_code == 200
    assert providers.json() == {"google": True}

    start = await client.get(
        "/api/auth/google/start",
        params={"next": "/team?accept=invite-token-42"},
        follow_redirects=False,
    )
    assert start.status_code == 302
    location = start.headers["location"]
    parsed = urlsplit(location)
    assert parsed.scheme == "https"
    assert parsed.netloc == "accounts.google.com"
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["test-google-client-id.apps.googleusercontent.com"]
    assert params["redirect_uri"] == ["http://test/api/auth/google/callback"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["scope"] == ["openid email profile"]

    state = params["state"][0]
    nonce = params["nonce"][0]
    code_challenge = params["code_challenge"][0]
    oauth_cookie = start.cookies.get(OAUTH_STATE_COOKIE)
    assert oauth_cookie

    def token_handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        assert form["code"] == ["good-code"]
        assert form["client_id"] == ["test-google-client-id.apps.googleusercontent.com"]
        assert form["client_secret"] == ["test-google-client-secret"]
        assert form["redirect_uri"] == ["http://test/api/auth/google/callback"]
        verifier = form["code_verifier"][0]
        expected_challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        assert expected_challenge == code_challenge

        now = int(time.time())
        id_token = _sign_id_token(
            private_key,
            {
                "iss": "https://accounts.google.com",
                "aud": "test-google-client-id.apps.googleusercontent.com",
                "sub": "google-sub-1001",
                "email": "Grace.Hopper@Example.com",
                "email_verified": True,
                "name": "Grace Hopper",
                "nonce": nonce,
                "iat": now,
                "exp": now + 300,
            },
        )
        return httpx.Response(200, json={"id_token": id_token, "token_type": "Bearer"})

    _patch_google_http(monkeypatch, jwk=jwk, token_handler=token_handler)

    client.cookies.clear()
    callback = await client.get(
        "/api/auth/google/callback",
        params={"code": "good-code", "state": state},
        headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/team?accept=invite-token-42"
    session_token = callback.cookies.get("at_session")
    assert session_token

    session_headers = {"Cookie": f"at_session={session_token}"}
    me = await client.get("/api/auth/me", headers=session_headers)
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == "grace.hopper@example.com"
    assert body["name"] == "Grace Hopper"
    assert body["has_password"] is False
    assert body["google_connected"] is True

    orgs = await client.get("/api/orgs", headers=session_headers)
    assert orgs.status_code == 200
    assert len(orgs.json()) == 1

    # Password login fails cleanly for passwordless Google-only users.
    pw_login = await client.post(
        "/api/auth/login",
        json={"email": "grace.hopper@example.com", "password": "any-password"},
    )
    assert pw_login.status_code == 401

    # Passwordless account deletion requires matching confirm_email.
    bad_delete = await client.request(
        "DELETE",
        "/api/auth/me",
        headers=session_headers,
        json={"confirm_email": "wrong@example.com"},
    )
    assert bad_delete.status_code == 403

    good_delete = await client.request(
        "DELETE",
        "/api/auth/me",
        headers=session_headers,
        json={"confirm_email": "Grace.Hopper@Example.com"},
    )
    assert good_delete.status_code == 204
    assert (await client.get("/api/auth/me", headers=session_headers)).status_code == 401


async def test_google_oauth_links_existing_user_and_rejects_sub_conflict(
    client: AsyncClient, enable_google_oauth, rsa_keypair, monkeypatch
):
    private_key, jwk = rsa_keypair

    reg = await client.post(
        "/api/auth/register",
        json={"email": "ada@example.com", "name": "Ada", "password": "password123"},
    )
    assert reg.status_code == 201
    original_id = reg.json()["id"]
    client.cookies.clear()

    async def complete_google(sub: str):
        start = await client.get("/api/auth/google/start", follow_redirects=False)
        params = parse_qs(urlsplit(start.headers["location"]).query)
        state = params["state"][0]
        nonce = params["nonce"][0]
        oauth_cookie = start.cookies[OAUTH_STATE_COOKIE]

        def token_handler(_request: httpx.Request) -> httpx.Response:
            now = int(time.time())
            id_token = _sign_id_token(
                private_key,
                {
                    "iss": "https://accounts.google.com",
                    "aud": "test-google-client-id.apps.googleusercontent.com",
                    "sub": sub,
                    "email": "ada@example.com",
                    "email_verified": True,
                    "name": "Ada Lovelace",
                    "nonce": nonce,
                    "iat": now,
                    "exp": now + 300,
                },
            )
            return httpx.Response(200, json={"id_token": id_token})

        _patch_google_http(monkeypatch, jwk=jwk, token_handler=token_handler)
        client.cookies.clear()
        return await client.get(
            "/api/auth/google/callback",
            params={"code": "ok-code", "state": state},
            headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
            follow_redirects=False,
        )

    linked = await complete_google("google-sub-ada")
    assert linked.status_code == 302
    assert linked.headers["location"] == "/projects"
    me = await client.get(
        "/api/auth/me", headers={"Cookie": f"at_session={linked.cookies['at_session']}"}
    )
    assert me.status_code == 200
    assert me.json()["id"] == original_id
    assert me.json()["has_password"] is True
    assert me.json()["google_connected"] is True

    # Different Google subject claiming the same email is rejected.
    conflict = await complete_google("google-sub-different")
    assert conflict.status_code == 302
    assert conflict.headers["location"] == "/login?error=google_account_conflict"
    assert "at_session" not in conflict.cookies


async def test_google_oauth_security_rejections(
    client: AsyncClient, enable_google_oauth, rsa_keypair, monkeypatch
):
    private_key, jwk = rsa_keypair

    # Access denied / user cancel
    cancelled = await client.get(
        "/api/auth/google/callback",
        params={"error": "access_denied"},
        follow_redirects=False,
    )
    assert cancelled.status_code == 302
    assert cancelled.headers["location"] == "/login?error=google_cancelled"

    # Missing state cookie
    missing_cookie = await client.get(
        "/api/auth/google/callback",
        params={"code": "abc", "state": "xyz"},
        follow_redirects=False,
    )
    assert missing_cookie.status_code == 302
    assert missing_cookie.headers["location"] == "/login?error=google_state_invalid"

    # Mismatched state parameter
    start = await client.get("/api/auth/google/start", follow_redirects=False)
    oauth_cookie = start.cookies[OAUTH_STATE_COOKIE]
    params = parse_qs(urlsplit(start.headers["location"]).query)
    state = params["state"][0]
    nonce = params["nonce"][0]

    client.cookies.clear()
    bad_state = await client.get(
        "/api/auth/google/callback",
        params={"code": "abc", "state": "wrong-state"},
        headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
        follow_redirects=False,
    )
    assert bad_state.status_code == 302
    assert bad_state.headers["location"] == "/login?error=google_state_invalid"

    # Unverified email rejected
    def unverified_handler(_request: httpx.Request) -> httpx.Response:
        now = int(time.time())
        id_token = _sign_id_token(
            private_key,
            {
                "iss": "https://accounts.google.com",
                "aud": "test-google-client-id.apps.googleusercontent.com",
                "sub": "google-sub-unverified",
                "email": "unverified@example.com",
                "email_verified": False,
                "nonce": nonce,
                "iat": now,
                "exp": now + 300,
            },
        )
        return httpx.Response(200, json={"id_token": id_token})

    _patch_google_http(monkeypatch, jwk=jwk, token_handler=unverified_handler)
    client.cookies.clear()
    unverified = await client.get(
        "/api/auth/google/callback",
        params={"code": "abc", "state": state},
        headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
        follow_redirects=False,
    )
    assert unverified.status_code == 302
    assert unverified.headers["location"] == "/login?error=google_email_unverified"

    # Wrong signature rejected
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def bad_sig_handler(_request: httpx.Request) -> httpx.Response:
        now = int(time.time())
        id_token = _sign_id_token(
            other_key,
            {
                "iss": "https://accounts.google.com",
                "aud": "test-google-client-id.apps.googleusercontent.com",
                "sub": "google-sub-forged",
                "email": "forged@example.com",
                "email_verified": True,
                "nonce": nonce,
                "iat": now,
                "exp": now + 300,
            },
        )
        return httpx.Response(200, json={"id_token": id_token})

    _patch_google_http(monkeypatch, jwk=jwk, token_handler=bad_sig_handler)
    client.cookies.clear()
    bad_sig = await client.get(
        "/api/auth/google/callback",
        params={"code": "abc", "state": state},
        headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
        follow_redirects=False,
    )
    assert bad_sig.status_code == 302
    assert bad_sig.headers["location"] == "/login?error=google_failed"

    # Expired token rejected
    def expired_handler(_request: httpx.Request) -> httpx.Response:
        now = int(time.time())
        id_token = _sign_id_token(
            private_key,
            {
                "iss": "https://accounts.google.com",
                "aud": "test-google-client-id.apps.googleusercontent.com",
                "sub": "google-sub-expired",
                "email": "expired@example.com",
                "email_verified": True,
                "nonce": nonce,
                "iat": now - 1000,
                "exp": now - 500,
            },
        )
        return httpx.Response(200, json={"id_token": id_token})

    _patch_google_http(monkeypatch, jwk=jwk, token_handler=expired_handler)
    client.cookies.clear()
    expired = await client.get(
        "/api/auth/google/callback",
        params={"code": "abc", "state": state},
        headers={"Cookie": f"{OAUTH_STATE_COOKIE}={oauth_cookie}"},
        follow_redirects=False,
    )
    assert expired.status_code == 302
    assert expired.headers["location"] == "/login?error=google_failed"


async def test_redirect_uri_ignores_untrusted_forwarded_host(
    client: AsyncClient, enable_google_oauth, monkeypatch
):
    monkeypatch.setattr(enable_google_oauth, "google_oauth_redirect_uri", None)
    monkeypatch.setattr(
        enable_google_oauth,
        "cors_origins",
        "https://agent-tracer.ericzwierzynski.dev,http://localhost:5173",
    )

    # Spoofed host must NOT be reflected in redirect_uri
    spoofed = await client.get(
        "/api/auth/google/start",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"},
        follow_redirects=False,
    )
    params = parse_qs(urlsplit(spoofed.headers["location"]).query)
    assert params["redirect_uri"] == [
        "https://agent-tracer.ericzwierzynski.dev/api/auth/google/callback"
    ]

    # Trusted origin in CORS_ORIGINS is selected
    trusted = await client.get(
        "/api/auth/google/start",
        headers={"X-Forwarded-Proto": "http", "X-Forwarded-Host": "localhost:5173"},
        follow_redirects=False,
    )
    trusted_params = parse_qs(urlsplit(trusted.headers["location"]).query)
    assert trusted_params["redirect_uri"] == ["http://localhost:5173/api/auth/google/callback"]


def test_sanitize_next_path():
    assert sanitize_next_path(None) == "/projects"
    assert sanitize_next_path("/projects/123") == "/projects/123"
    assert sanitize_next_path("/team?accept=abc") == "/team?accept=abc"
    assert sanitize_next_path("https://evil.example/steal") == "/projects"
    assert sanitize_next_path("//evil.example/steal") == "/projects"
    assert sanitize_next_path("/\\evil.example") == "/projects"
    assert sanitize_next_path("/login") == "/projects"
    assert sanitize_next_path("/api/auth/logout") == "/projects"
