import pytest
from starlette.requests import Request

from app.api.v1.development.route import stream_session
from app.api.v1.logs.route import stream_logs


def _request(path: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "path": path,
            "query_string": b"",
            "headers": [(b"authorization", b"Bearer stream-test-token")],
        }
    )


def _assert_stream_headers(response):
    assert response.media_type == "text/event-stream"
    assert "no-cache" in response.headers["cache-control"]
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["connection"] == "keep-alive"


@pytest.mark.asyncio
async def test_terminal_log_stream_disables_proxy_caching_and_buffering():
    response = await stream_logs(
        _request("/api/v1/logs/stream"),
        {"sub": "stream-owner"},
    )

    _assert_stream_headers(response)


@pytest.mark.asyncio
async def test_development_stream_disables_proxy_caching_and_buffering():
    class Service:
        async def get_session(self, _owner_id, session_id):
            return {"id": session_id}

    response = await stream_session(
        "session-1",
        _request("/api/v1/development/sessions/session-1/stream"),
        {"sub": "stream-owner"},
        service=Service(),
    )

    _assert_stream_headers(response)
