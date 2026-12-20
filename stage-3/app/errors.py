"""Error types shared by the Exposure core and its HTTP wiring.

Every failure the service reports has one shape (spec section 4):

    {"error": {"code": "<code>", "message": "<text>"}}

`ApiError` carries the HTTP status and the stable `code`; the message is free text
and is never asserted on by the harness.
"""
from __future__ import annotations


class ApiError(Exception):
    """A failure that maps directly to an HTTP status and an error envelope."""

    def __init__(self, status: int, code: str, message: str | None = None):
        self.status = int(status)
        self.code = str(code)
        self.message = str(message) if message is not None else self.code
        super().__init__(f"{self.status} {self.code}: {self.message}")

    def to_body(self) -> dict:
        """The JSON body this failure is sent as."""
        return {"error": {"code": self.code, "message": self.message}}


def validation_failed(message: str = "validation_failed") -> ApiError:
    """422 validation_failed (malformed body, wrong type, out-of-range value)."""
    return ApiError(422, "validation_failed", message)


def not_found(message: str = "not_found") -> ApiError:
    """404 not_found (unknown id in a path, or another team's deployment)."""
    return ApiError(404, "not_found", message)


def unauthenticated(message: str = "unauthenticated") -> ApiError:
    """401 unauthenticated (missing or unknown bearer token)."""
    return ApiError(401, "unauthenticated", message)


def forbidden(message: str = "forbidden") -> ApiError:
    """403 forbidden (known caller, not allowed to make this call)."""
    return ApiError(403, "forbidden", message)


def stale_time(message: str = "stale_time") -> ApiError:
    """409 stale_time (request day below the highest accepted day)."""
    return ApiError(409, "stale_time", message)
