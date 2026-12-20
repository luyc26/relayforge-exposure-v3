"""Exposure Stage 1 core.

The HTTP wiring imports `Service` and `ApiError` from here::

    from app import Service, ApiError

    service = Service()

Every `Service` method is thread-safe and either returns a JSON-ready value (or a
`(status, body)` pair for the idempotent writes) or raises `ApiError`.
"""
from __future__ import annotations

from .errors import ApiError
from .service import Caller, Service, State

__all__ = ["ApiError", "Caller", "Service", "State"]
