"""Exception hierarchy for the Ed API client."""

from __future__ import annotations


class EdError(Exception):
    """Base class for all Ed-related errors."""


class EdAuthError(EdError):
    """Authentication failed (401)."""


class EdPermissionError(EdError):
    """Forbidden (403) — token lacks permission for the resource."""


class EdNotFoundError(EdError):
    """Resource not found (404)."""


class EdRateLimitError(EdError):
    """Rate limited (429) after exhausting retries."""


class EdServerError(EdError):
    """5xx server error after exhausting retries."""


class EdBadRequestError(EdError):
    """400 — usually a malformed payload or invalid parameters."""


class EdNetworkError(EdError):
    """Underlying transport failure (timeout, connection reset)."""


class EdApiError(EdError):
    """Catch-all for API failures that don't fit the categories above."""

    def __init__(self, status: int, body: str, message: str | None = None) -> None:
        self.status = status
        self.body = body
        super().__init__(message or f"Ed API error ({status}): {body}")
