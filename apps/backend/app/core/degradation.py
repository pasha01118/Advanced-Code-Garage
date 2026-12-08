"""Helpers for read-only API paths that can safely return empty defaults."""

import logging
from collections.abc import Awaitable
from typing import TypeVar

from fastapi import HTTPException

T = TypeVar("T")
logger = logging.getLogger(__name__)


async def safe_read(awaitable: Awaitable[T], fallback: T, *, operation: str) -> tuple[T, bool]:
    """Return a read fallback plus a degradation flag without masking HTTP errors.

    Only use this for optional, read-only data. Writes and authorization checks
    must propagate failures so callers are never told an operation succeeded
    or a permission was absent when its storage source is unavailable.
    """
    try:
        return await awaitable, False
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Read operation %s degraded (%s)", operation, type(exc).__name__)
        return fallback, True
