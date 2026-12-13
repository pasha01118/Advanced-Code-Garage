"""Sanitized diagnostics for Supabase/PostgREST storage failures.

Only stable error categories and validated PostgREST codes are returned. Raw
exception text can contain URLs, query data, or provider details and must never
be copied into logs or API responses.
"""

import re

import httpx

from app.core.supabase import SupabaseConfigurationError

_SAFE_CODE = re.compile(r"^[A-Z0-9_-]{1,32}$")
_SAFE_REASON = re.compile(r"^[a-z0-9_]{1,64}$")
_MISSING_TABLE_CODES = {"42P01", "PGRST205"}
_MISSING_COLUMN_CODES = {"42703", "PGRST204"}
_CONNECTION_CODES = {"PGRST000", "PGRST001", "PGRST002"}
_TIMEOUT_CODES = {"57014", "PGRST003"}


def _error_code(error: Exception) -> str | None:
    """Read a machine error code without trusting arbitrary provider text."""
    candidates = [getattr(error, "code", None)]
    raw_error = getattr(error, "_raw_error", None)
    if isinstance(raw_error, dict):
        candidates.append(raw_error.get("code"))
    args = getattr(error, "args", ())
    if args and isinstance(args[0], dict):
        candidates.append(args[0].get("code"))

    for candidate in candidates:
        if isinstance(candidate, str):
            code = candidate.upper()
            if _SAFE_CODE.fullmatch(code):
                return code
    return None


def storage_failure_reason(error: Exception) -> str:
    """Classify storage errors without including the exception's message."""
    if isinstance(error, SupabaseConfigurationError):
        reason = error.reason
        return reason if _SAFE_REASON.fullmatch(reason) else "supabase_configuration_error"
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return "connection_timeout"

    code = _error_code(error)
    if code in _MISSING_TABLE_CODES:
        return "missing_table"
    if code in _MISSING_COLUMN_CODES:
        return "missing_column"
    if code in _TIMEOUT_CODES:
        return "connection_timeout"
    if code in _CONNECTION_CODES or (code and code.startswith("08")):
        return "connection_failed"

    # Some clients expose a useful status message but no SQLSTATE. Inspect it
    # only for known phrases; never return or log the message itself.
    message = str(error).lower()
    if "could not find the table" in message or "relation does not exist" in message:
        return "missing_table"
    if "could not find the column" in message or "column does not exist" in message:
        return "missing_column"
    if "timed out" in message or "timeout" in message:
        return "connection_timeout"
    if "connection refused" in message or "connection reset" in message:
        return "connection_failed"
    if isinstance(error, httpx.ConnectError):
        return "connection_failed"
    if isinstance(error, httpx.RequestError):
        return "network_error"
    if code:
        return f"postgrest_error:{code}"
    return "storage_error"
