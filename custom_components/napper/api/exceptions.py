"""Exceptions for the Napper API client."""

from __future__ import annotations


class NapperError(Exception):
    """Base exception for Napper client errors."""


class NapperAuthError(NapperError):
    """Authentication failed or refresh token is no longer valid."""


class NapperConnectionError(NapperError):
    """Transient network or timeout error communicating with Napper."""


class NapperRateLimitError(NapperError):
    """Napper rate limited the request (HTTP 429)."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class NapperApiError(NapperError):
    """Non-success API response from Napper."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status
