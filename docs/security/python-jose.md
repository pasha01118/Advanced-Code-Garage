# `python-jose` Security Assessment & PyJWT Migration Plan

- **Advisory:** [GHSA-3qf3-8w2g-rqmx](https://github.com/advisories/GHSA-3qf3-8w2g-rqmx) (no patched upstream version in `python-jose`)
- **Related CVEs:** `CVE-2024-33663` (algorithm confusion), `CVE-2024-33664` (JWE "JWT bomb" DoS)
- **Current dependency:** `python-jose[cryptography]==3.5.0` ([`apps/backend/requirements.txt:8`](../../apps/backend/requirements.txt#L8))
- **Status:** Documented only — auth code is intentionally unchanged in this task.

---

## 1. Exploit Paths

### CVE-2024-33663 — Algorithm Confusion
`python-jose` accepts a broad set of key formats in `jose.jwk.construct()` / `jose.jwt.decode()` (including PEM strings, OpenSSH ECDSA public keys, and JWK dicts). When a verification call permits symmetric HMAC algorithms (`HS256`, `HS384`, `HS512`) alongside asymmetric algorithms (`RS256`, `ES256`)—or omits an explicit `algorithms=[...]` allow-list—an attacker who possesses the server's public key can craft a JWT with `"alg": "HS256"` and sign it using the public key bytes as the HMAC shared secret. In vulnerable `python-jose` key-parsing paths (specifically OpenSSH ECDSA public key handling), the library treats the public key material as an HMAC secret instead of rejecting the key/algorithm mismatch, allowing arbitrary token forgery.

### CVE-2024-33664 — JWE Compression "JWT Bomb" (DoS)
`python-jose` supports JWE tokens with `DEF` (zlib deflate) payload compression. When parsing untrusted tokens through `python-jose` JWE/JWT routines that process compressed payloads without bounded decompression, an attacker can send a tiny, highly compressed JWE payload (e.g., megabytes of repeated bytes compressed into a few kilobytes). Decompressing the payload exhausts process memory or CPU per request, enabling unauthenticated denial of service.

---

## 2. Affected Call Sites (`jose` Imports & Usages)

Grep across `apps/backend/app` and `apps/backend/tests` identified the following locations:

| File & Line | Symbol / Usage | Purpose |
|---|---|---|
| `apps/backend/requirements.txt:8` | `python-jose[cryptography]==3.5.0` | Package dependency pin |
| `apps/backend/app/core/auth.py:7` | `from jose import JWTError, jwk, jwt` | Imports JWT decoder, JWK builder, and error type |
| `apps/backend/app/core/auth.py:20` | `ALGORITHMS = ["ES256", "RS256"]` | Asymmetric algorithm allow-list |
| `apps/backend/app/core/auth.py:49` | `unverified = jwt.get_unverified_header(token)` | Reads `kid` from token header before key lookup |
| `apps/backend/app/core/auth.py:53` | `raise JWTError("Unknown signing key")` | Triggers bounded JWKS refresh on unknown `kid` |
| `apps/backend/app/core/auth.py:54` | `rsa_key = jwk.construct(keys[kid])` | Builds verification key from Supabase JWKS entry |
| `apps/backend/app/core/auth.py:55-61` | `jwt.decode(token, rsa_key, algorithms=ALGORITHMS, issuer=..., audience="authenticated")` | Verifies Supabase access token signature and claims |
| `apps/backend/app/core/auth.py:72` | `except JWTError as exc:` | Catches verification failures in `require_user` |
| `apps/backend/app/services/github_app.py:10` | `from jose import jwt` | Imports JWT encoder |
| `apps/backend/app/services/github_app.py:64-68` | `jwt.encode({"iat": ..., "exp": ..., "iss": ...}, key, algorithm="RS256")` | Signs outbound GitHub App installation JWT (no `decode`) |
| `apps/backend/tests/test_auth.py:7` | `from jose import jwt` | Imports JWT encoder for test fixtures |
| `apps/backend/tests/test_auth.py:71-82` | `jwt.encode(..., key, algorithm="ES256", headers={"kid": "kid-ec"})` | Mints ES256 test JWT |
| `apps/backend/tests/test_auth.py:90-101` | `jwt.encode(..., pem, algorithm="RS256", headers={"kid": "kid-rsa"})` | Mints RS256 test JWT |
| `apps/backend/tests/test_auth.py:108-119` | `jwt.encode(..., key, algorithm="ES256", headers={"kid": "kid-ec"})` | Mints ES256 test JWT with wrong `iss` |

*(Note: `apps/backend/app/core/config.py:68` defines an unused legacy field `algorithm: str = "HS256"`, which is not referenced by `auth.py` or `github_app.py`.)*

---

## 3. Current Risk Assessment

- **Is `algorithms` allow-listed?** **Yes.** `apps/backend/app/core/auth.py:20` defines `ALGORITHMS = ["ES256", "RS256"]`, and `apps/backend/app/core/auth.py:58` passes `algorithms=ALGORITHMS` explicitly to `jwt.decode()`. Default `jose.jwt` behavior is not relied upon without an algorithm list.
- **Is a symmetric key used?** **No.**
  - Inbound request authentication (`apps/backend/app/core/auth.py:33-61`) fetches asymmetric public keys from the configured Supabase JWKS endpoint (`{supabase_url}/auth/v1/.well-known/jwks.json`), requires a matching `kid` in the cached JWKS before calling `jwt.decode()`, and validates both `issuer` and `audience="authenticated"`.
  - Outbound GitHub App authentication (`apps/backend/app/services/github_app.py:64-68`) only calls `jwt.encode(..., algorithm="RS256")` using the configured RSA private key and never decodes untrusted input.
- **Residual risk:**
  - Direct exploitability of **CVE-2024-33663** is currently mitigated because `HS256`/`HS384`/`HS512` are absent from `ALGORITHMS` and keys are constructed strictly from JWKS entries keyed by `kid`.
  - Direct exploitability of **CVE-2024-33664** is limited because `jose.jwe` is not called and `auth.py:49-53` rejects tokens without a valid JWKS `kid` prior to `jwt.decode()`.
  - **Why migration is still required:** `python-jose` (`3.5.0`) has no patched release for `GHSA-3qf3-8w2g-rqmx`, depends on legacy `ecdsa`/`rsa` primitives, continues to trigger vulnerability alerts in CI/SCA scanners, and would become immediately vulnerable if a future change introduced an `HS256` fallback (e.g., wiring `settings.algorithm` from `config.py:68`) or JWE parsing.

---

## 4. Concrete PyJWT Migration Plan

### Step 1 — Replace dependency in `apps/backend/requirements.txt`
- Remove `python-jose[cryptography]==3.5.0` (`requirements.txt:8`).
- Add `PyJWT[crypto]>=2.10.1` (note `cryptography>=42.0.0` is already present at `requirements.txt:9`).

### Step 2 — Migrate token verification in `apps/backend/app/core/auth.py`
Replace `from jose import JWTError, jwk, jwt` with `PyJWT` equivalents:

```python
import jwt
from jwt import InvalidTokenError, PyJWK
```

In `_decode(token: str, jwks: dict) -> dict`:
- Parse the unverified header with `jwt.get_unverified_header(token)`.
- Look up `kid` in `jwks["keys"]`; if missing, raise `InvalidTokenError("Unknown signing key")` (preserving the cooldown refresh check in `require_user`).
- Construct the public key via `signing_key = PyJWK.from_dict(keys[kid]).key`.
- Decode with explicit asymmetric `algorithms=ALGORITHMS` (`["ES256", "RS256"]`), `issuer`, `audience`, and required claims:

```python
return jwt.decode(
    token,
    signing_key,
    algorithms=ALGORITHMS,
    issuer=f"{settings.supabase_url.rstrip('/')}/auth/v1",
    audience="authenticated",
    options={"require": ["iss", "aud", "sub"]},
)
```

In `require_user`:
- Catch `InvalidTokenError` instead of `JWTError`, keeping the existing `"Unknown signing key"` check before triggering `_get_jwks(force=True)`.

### Step 3 — Rule for any symmetric (`HS256`) verification path
If symmetric JWT verification is ever needed (for example, internal service tokens or legacy HS256 Supabase secrets tied to `settings.algorithm` in `config.py:68`), **never** mix `"HS256"` into `ALGORITHMS = ["ES256", "RS256"]`. Use a separate decoder with an explicit symmetric algorithm list plus mandatory `audience` and `issuer` checks:

```python
payload = jwt.decode(
    token,
    settings.secret_key,
    algorithms=["HS256"],
    audience="authenticated",
    issuer=expected_issuer,
    options={"require": ["exp", "iss", "aud", "sub"]},
)
```

Also clean up or remove the unused `algorithm: str = "HS256"` / `access_token_expire_minutes` settings in `apps/backend/app/core/config.py:68-69` if no HS256 tokens are issued.

### Step 4 — Migrate GitHub App JWT encoding in `apps/backend/app/services/github_app.py`
- Replace `from jose import jwt` (`github_app.py:10`) with `import jwt`.
- Keep the existing `jwt.encode({"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id}, key, algorithm="RS256")` call (`github_app.py:64-68`); in PyJWT 2.x, `jwt.encode()` returns `str`, matching `python-jose`.

### Step 5 — Update tests in `apps/backend/tests/test_auth.py`
- Replace `from jose import jwt` (`test_auth.py:7`) with `import jwt`.
- Keep existing `ES256`, `RS256`, and wrong-issuer tests (PyJWT 2.x `jwt.encode` accepts `ec.EllipticCurvePrivateKey` objects and PEM strings directly).
- Add negative regression tests covering:
  - `alg="HS256"` token signed with the public key / JWK bytes is rejected (`InvalidAlgorithmError` / `InvalidTokenError`).
  - `alg="none"` unsigned token is rejected.
  - Wrong `aud` claim is rejected.
  - Missing `kid` or unknown `kid` raises `InvalidTokenError("Unknown signing key")`.

### Step 6 — Verification checklist (when executing the migration)
1. Install updated requirements in a clean backend virtualenv and confirm `python-jose` and `ecdsa` are no longer installed (`pip show python-jose` fails).
2. Run `cd apps/backend && python -m pytest -q` and verify `tests/test_auth.py` and the full backend suite pass.
3. Run `pip-audit` against `apps/backend/requirements.txt` to confirm `GHSA-3qf3-8w2g-rqmx` is cleared.
