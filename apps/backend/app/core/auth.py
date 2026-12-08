import asyncio
import logging
import time

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwk, jwt
from jose.exceptions import JOSEError, JWTError

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)
_jwks_cache: dict | None = None
_jwks_at: float = 0.0
_jwks_refresh_at: float = 0.0
_jwks_refresh_lock = asyncio.Lock()
JWKS_TTL_SECONDS = 3600.0
# A short stale-while-revalidate window avoids rejecting otherwise valid,
# unexpired tokens during a brief Supabase outage. JWT signature, issuer,
# audience and expiry validation remain mandatory when using cached keys.
JWKS_STALE_GRACE_SECONDS = 3600.0
# Cooldown for forced refreshes triggered by an unknown `kid`. It bounds how
# often unknown keys can hit the JWKS endpoint and coalesces concurrent calls.
JWKS_REFRESH_COOLDOWN_SECONDS = 30.0
ALGORITHMS = ["ES256", "RS256"]


class JWKSUnavailable(RuntimeError):
    """The signing-key provider could not supply a usable JWKS document."""


class UnknownSigningKey(JWTError):
    """A token's key ID is not present in the current signing-key set."""


async def _get_jwks(*, force: bool = False) -> dict:
    global _jwks_cache, _jwks_at, _jwks_refresh_at
    async with _jwks_refresh_lock:
        now = time.monotonic()
        cache_age = now - _jwks_at
        if not force and _jwks_cache is not None and cache_age < JWKS_TTL_SECONDS:
            return _jwks_cache
        if now < _jwks_refresh_at:
            if force:
                # A key that is absent from cached JWKS may have been rotated
                # since the last successful fetch. Do not turn that uncertainty
                # into a false 401 while a rate-limited refresh is pending.
                raise JWKSUnavailable("Signing keys are in refresh cooldown")
            if (
                _jwks_cache is not None
                and cache_age <= JWKS_TTL_SECONDS + JWKS_STALE_GRACE_SECONDS
            ):
                # Reuse bounded stale keys during the cooldown after an outage.
                return _jwks_cache
            raise JWKSUnavailable("Signing keys are temporarily unavailable")

        settings = get_settings()
        supabase_url = settings.supabase_url.rstrip("/")
        if not supabase_url:
            raise JWKSUnavailable("Supabase URL is not configured")
        url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(url)
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
                raise ValueError("Invalid JWKS document")
            keys = payload["keys"]
            if not keys or any(
                not isinstance(item, dict) or not isinstance(item.get("kid"), str) or not item["kid"]
                for item in keys
            ):
                raise ValueError("JWKS document contains no usable signing keys")
        except Exception as exc:
            _jwks_refresh_at = time.monotonic() + JWKS_REFRESH_COOLDOWN_SECONDS
            stale_age = time.monotonic() - _jwks_at
            if (
                not force
                and _jwks_cache is not None
                and stale_age <= JWKS_TTL_SECONDS + JWKS_STALE_GRACE_SECONDS
            ):
                logger.warning("Supabase JWKS refresh failed; using bounded cached keys (%s)", type(exc).__name__)
                return _jwks_cache
            logger.warning("Supabase JWKS unavailable (%s)", type(exc).__name__)
            raise JWKSUnavailable("Supabase signing keys are temporarily unavailable") from exc

        _jwks_cache = payload
        _jwks_at = time.monotonic()
        _jwks_refresh_at = _jwks_at + JWKS_REFRESH_COOLDOWN_SECONDS
        return _jwks_cache


def _decode(token: str, jwks: dict) -> dict:
    settings = get_settings()
    unverified = jwt.get_unverified_header(token)
    kid = unverified.get("kid")
    keys = {
        item["kid"]: item
        for item in jwks.get("keys", [])
        if isinstance(item, dict) and isinstance(item.get("kid"), str)
    }
    if not isinstance(kid, str) or kid not in keys:
        raise UnknownSigningKey("Unknown signing key")
    try:
        signing_key = jwk.construct(keys[kid])
    except (JOSEError, TypeError, ValueError) as exc:
        # The token must not be rejected as an invalid credential when the
        # trusted JWKS payload itself is malformed.
        raise JWKSUnavailable("Supabase returned an invalid signing key") from exc
    return jwt.decode(
        token,
        signing_key,
        algorithms=ALGORITHMS,
        issuer=f"{settings.supabase_url.rstrip('/')}/auth/v1",
        audience="authenticated",
        options={
            "require_exp": True,
            "require_iat": True,
            "require_iss": True,
            "require_aud": True,
            "require_sub": True,
        },
    )


def _invalid_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _jwks_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication service is temporarily unavailable",
        headers={"Retry-After": "5"},
    )


async def require_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        jwks = await _get_jwks()
    except JWKSUnavailable as exc:
        raise _jwks_unavailable() from exc

    try:
        user = _decode(credentials.credentials, jwks)
    except UnknownSigningKey as exc:
        # A key rotation is the only invalid-token case that warrants a refresh.
        try:
            refreshed = await _get_jwks(force=True)
        except JWKSUnavailable as refresh_exc:
            raise _jwks_unavailable() from refresh_exc
        try:
            user = _decode(credentials.credentials, refreshed)
        except JWTError as decode_exc:
            raise _invalid_token() from decode_exc
        except JWKSUnavailable as decode_exc:
            raise _jwks_unavailable() from decode_exc
    except JWTError as exc:
        raise _invalid_token() from exc
    except JWKSUnavailable as exc:
        raise _jwks_unavailable() from exc

    subject = user.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise _invalid_token()
    return user


async def require_authenticated(user: dict = Depends(require_user)) -> dict:
    if user.get("role") not in {"authenticated", "service_role"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return user


ADMIN_ROLE = "admin"


def _is_admin(user: dict) -> bool:
    settings = get_settings()
    allowlisted = {s.strip() for s in settings.admin_user_ids.split(",") if s.strip()}
    if user.get("sub") in allowlisted:
        return True
    app_metadata = user.get("app_metadata") or {}
    if app_metadata.get("role") == ADMIN_ROLE:
        return True
    return user.get("role") == "service_role"


async def require_admin(user: dict = Depends(require_authenticated)) -> dict:
    if not _is_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return user
