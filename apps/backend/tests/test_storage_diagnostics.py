from types import SimpleNamespace

import httpx
import pytest
from postgrest.exceptions import APIError

import app.core.supabase as supabase
from app.core.storage_diagnostics import storage_failure_reason
from app.core.supabase import SupabaseConfigurationError


def test_storage_diagnostics_classify_configuration_timeout_and_missing_table():
    missing_url = SupabaseConfigurationError(
        "SUPABASE_URL must be set", reason="missing_supabase_url"
    )
    timeout = httpx.ConnectTimeout("connection to https://db.invalid?key=private timed out")
    missing_table = APIError(
        {
            "code": "PGRST205",
            "message": "Could not find table public.app_state; private detail",
        }
    )

    assert storage_failure_reason(missing_url) == "missing_supabase_url"
    assert storage_failure_reason(timeout) == "connection_timeout"
    assert storage_failure_reason(missing_table) == "missing_table"
    assert "private" not in storage_failure_reason(timeout)
    assert "private" not in storage_failure_reason(missing_table)


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (SimpleNamespace(supabase_url="", supabase_service_role_key="", supabase_anon_key=""), "missing_supabase_url"),
        (
            SimpleNamespace(
                supabase_url="https://acg-test.supabase.co",
                supabase_service_role_key="",
                supabase_anon_key="",
            ),
            "missing_supabase_key",
        ),
    ],
)
def test_supabase_configuration_errors_include_safe_missing_env_reason(
    monkeypatch, settings, expected
):
    monkeypatch.setattr(supabase, "_supabase", None)
    monkeypatch.setattr(supabase, "get_settings", lambda: settings)

    with pytest.raises(SupabaseConfigurationError) as raised:
        supabase.get_supabase()

    assert storage_failure_reason(raised.value) == expected


def test_storage_diagnostics_reject_untrusted_provider_codes():
    invalid_code = APIError(
        {
            "code": "PGRST205\nsecret=value",
            "message": "Could not find the table",
        }
    )

    assert storage_failure_reason(invalid_code) == "missing_table"
