import base64
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jose import jwt

import app.core.auth as auth
from app.core.auth import _decode
from app.core.config import get_settings


def _b64url(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


def _ec_vectors():
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_numbers()
    jwks = {
        "keys": [
            {
                "kid": "kid-ec",
                "kty": "EC",
                "crv": "P-256",
                "x": _b64url(pub.x),
                "y": _b64url(pub.y),
                "alg": "ES256",
                "use": "sig",
            }
        ]
    }
    return key, jwks


def _rsa_vectors():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = key.public_key().public_numbers()
    jwks = {
        "keys": [
            {
                "kid": "kid-rsa",
                "kty": "RSA",
                "n": _b64url(pub.n),
                "e": _b64url(pub.e),
                "alg": "RS256",
                "use": "sig",
            }
        ]
    }
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return pem, jwks


def _decode_claims(token, jwks):
    settings = get_settings()
    old_url = settings.supabase_url
    settings.supabase_url = "https://acg-test.supabase.co"
    try:
        return _decode(token, jwks)
    finally:
        settings.supabase_url = old_url


def test_es256_token_is_verified():
    key, jwks = _ec_vectors()
    token = jwt.encode(
        {
            "iss": "https://acg-test.supabase.co/auth/v1",
            "sub": "user-1",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        key,
        algorithm="ES256",
        headers={"kid": "kid-ec"},
    )
    claims = _decode_claims(token, jwks)
    assert claims["sub"] == "user-1"
    assert claims["role"] == "authenticated"


@pytest.mark.asyncio
async def test_authenticated_dependency_accepts_valid_supabase_session_token(monkeypatch):
    key, jwks = _ec_vectors()
    now = int(time.time())
    token = jwt.encode(
        {
            "iss": "https://acg-test.supabase.co/auth/v1",
            "sub": "session-user",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": now,
            "exp": now + 3600,
        },
        key,
        algorithm="ES256",
        headers={"kid": "kid-ec"},
    )

    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: type("Settings", (), {"supabase_url": "https://acg-test.supabase.co"})(),
    )

    async def get_jwks(*, force=False):
        return jwks

    monkeypatch.setattr(auth, "_get_jwks", get_jwks)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    user = await auth.require_authenticated(await auth.require_user(credentials))

    assert user["sub"] == "session-user"
    assert user["role"] == "authenticated"


def test_rs256_token_is_still_verified():
    pem, jwks = _rsa_vectors()
    token = jwt.encode(
        {
            "iss": "https://acg-test.supabase.co/auth/v1",
            "sub": "user-2",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        pem,
        algorithm="RS256",
        headers={"kid": "kid-rsa"},
    )
    claims = _decode_claims(token, jwks)
    assert claims["sub"] == "user-2"


def test_wrong_issuer_is_rejected():
    key, jwks = _ec_vectors()
    token = jwt.encode(
        {
            "iss": "https://evil.example.com/auth/v1",
            "sub": "user-3",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        key,
        algorithm="ES256",
        headers={"kid": "kid-ec"},
    )
    with pytest.raises(Exception):
        _decode_claims(token, jwks)

def test_expiry_and_required_claims_are_enforced():
    key, jwks = _ec_vectors()
    claims = {
        "iss": "https://acg-test.supabase.co/auth/v1",
        "sub": "user-expired",
        "role": "authenticated",
        "aud": "authenticated",
        "iat": int(time.time()) - 3600,
        "exp": int(time.time()) - 1,
    }
    expired = jwt.encode(claims, key, algorithm="ES256", headers={"kid": "kid-ec"})
    with pytest.raises(Exception):
        _decode_claims(expired, jwks)

    missing_exp = dict(claims)
    missing_exp.pop("exp")
    missing_exp["iat"] = int(time.time())
    token_without_expiry = jwt.encode(
        missing_exp, key, algorithm="ES256", headers={"kid": "kid-ec"}
    )
    with pytest.raises(Exception):
        _decode_claims(token_without_expiry, jwks)


@pytest.mark.asyncio
async def test_jwks_outage_is_reported_as_service_unavailable(monkeypatch):
    monkeypatch.setattr(auth, "_jwks_cache", None)
    monkeypatch.setattr(auth, "_jwks_at", 0.0)
    monkeypatch.setattr(auth, "_jwks_refresh_at", 0.0)
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: type("Settings", (), {"supabase_url": "https://acg-test.supabase.co"})(),
    )

    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    monkeypatch.setattr(
        auth.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            transport=transport, timeout=kwargs.get("timeout")
        ),
    )

    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not-a-token")
    with pytest.raises(HTTPException) as error:
        await auth.require_user(credentials)

    assert error.value.status_code == 503
    assert error.value.detail == "Authentication service is temporarily unavailable"


@pytest.mark.asyncio
async def test_rotated_unknown_key_during_refresh_cooldown_is_not_a_false_401(monkeypatch):
    key, cached_jwks = _ec_vectors()
    rotated_jwks = {"keys": [{**cached_jwks["keys"][0], "kid": "kid-after-rotation"}]}
    now = time.monotonic()
    monkeypatch.setattr(auth, "_jwks_cache", cached_jwks)
    monkeypatch.setattr(auth, "_jwks_at", now)
    monkeypatch.setattr(
        auth, "_jwks_refresh_at", now + auth.JWKS_REFRESH_COOLDOWN_SECONDS
    )
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: type("Settings", (), {"supabase_url": "https://acg-test.supabase.co"})(),
    )

    requests = []
    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: requests.append(request) or httpx.Response(200, json=rotated_jwks)
    )
    monkeypatch.setattr(
        auth.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            transport=transport, timeout=kwargs.get("timeout")
        ),
    )
    token = jwt.encode(
        {
            "iss": "https://acg-test.supabase.co/auth/v1",
            "sub": "user-rotated",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        key,
        algorithm="ES256",
        headers={"kid": "kid-after-rotation"},
    )

    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as error:
        await auth.require_user(credentials)

    assert error.value.status_code == 503
    assert requests == []  # A refresh is throttled, so the key is unclassified.


@pytest.mark.asyncio
async def test_rotated_unknown_key_during_jwks_outage_is_not_a_false_401(monkeypatch):
    key, cached_jwks = _ec_vectors()
    monkeypatch.setattr(auth, "_jwks_cache", cached_jwks)
    monkeypatch.setattr(auth, "_jwks_at", time.monotonic() - auth.JWKS_TTL_SECONDS - 1)
    monkeypatch.setattr(auth, "_jwks_refresh_at", 0.0)
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: type("Settings", (), {"supabase_url": "https://acg-test.supabase.co"})(),
    )

    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    monkeypatch.setattr(
        auth.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            transport=transport, timeout=kwargs.get("timeout")
        ),
    )
    token = jwt.encode(
        {
            "iss": "https://acg-test.supabase.co/auth/v1",
            "sub": "user-rotated",
            "role": "authenticated",
            "aud": "authenticated",
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        key,
        algorithm="ES256",
        headers={"kid": "kid-after-rotation"},
    )

    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as error:
        await auth.require_user(credentials)

    assert error.value.status_code == 503
    assert error.value.detail == "Authentication service is temporarily unavailable"
