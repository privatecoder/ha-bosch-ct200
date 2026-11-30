"""Exceptions raised by the Bosch CT200 PointT client."""
from __future__ import annotations


class PointTTransientError(Exception):
    """A temporary failure talking to SingleKey ID / PointT.

    Raised for network errors, timeouts, rate limiting (HTTP 429), server errors
    (5xx) and unexpected/unparseable responses. It never means that the stored
    credentials were rejected, so it must not start a reauth flow.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        """Initialize the error.

        Args:
            message: Human readable reason
            status: HTTP status code, or None for network/timeout errors
            retry_after: Seconds the server asked us to wait (HTTP 429), if known
        """
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
