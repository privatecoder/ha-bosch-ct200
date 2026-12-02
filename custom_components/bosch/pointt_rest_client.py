"""PointT REST API client for OAuth2 authentication."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import (
    OAUTH_CLIENT_ID,
    OAUTH_REDIRECT_URI,
    OAUTH_TOKEN_URL,
    POINTT_API_BASE_URL,
)
from .exceptions import PointTTransientError

from .const import get_logger  # noqa: E402

_LOGGER = get_logger(__name__)

BULK_URL = f"{POINTT_API_BASE_URL}/pointt-api/api/v1/bulk"

# OAuth error codes (RFC 6749 §5.2) that confirm the client/refresh token was
# rejected. Only these (with HTTP 400) or HTTP 401/403 trigger a reauth.
AUTH_REJECTION_ERRORS = frozenset({"invalid_grant", "invalid_client", "unauthorized_client"})
# Wait-time policy: longer (representable) Retry-After values are capped to
# one day, so the next attempt is not made after the normal interval.
MAX_RETRY_AFTER_SECONDS = 86400
# Overflow guard (independent of the policy above): more significant digits
# than a float represents exactly are treated as unusable and discarded.
MAX_RETRY_AFTER_DIGITS = 15


def _parse_retry_after(response: Any) -> float | None:
    """Return the Retry-After header in seconds, if present and numeric."""
    headers = getattr(response, "headers", None) or {}
    try:
        value = headers.get("Retry-After")
    except AttributeError:
        return None
    if not isinstance(value, str):
        return None
    value = value.strip()
    # Only the delay-seconds form (RFC 9110: 1*DIGIT) is supported. This
    # rejects inf/nan, negatives, fractions and exponents; the HTTP-date form
    # is not interpreted (the coordinator interval applies then).
    if not value.isascii() or not value.isdigit():
        return None
    # Leading zeros carry no value ("000120" == 120 s).
    significant = value.lstrip("0") or "0"
    # Overflow guard: checked on the length before int(), so huge digit
    # strings can neither overflow nor hit the int-conversion limit.
    if len(significant) > MAX_RETRY_AFTER_DIGITS:
        return None
    # Wait-time policy: cap to one day instead of discarding.
    return float(min(int(significant), MAX_RETRY_AFTER_SECONDS))


def _valid_token(value: Any) -> bool:
    """Return True for a usable token value (non-empty string)."""
    return isinstance(value, str) and bool(value.strip())


async def _read_oauth_error(response: Any) -> str | None:
    """Return the OAuth `error` code from a JSON error body, if any."""
    try:
        body = await response.json(content_type=None)
    except Exception:  # pylint: disable=broad-except
        return None
    if isinstance(body, dict):
        error = body.get("error")
        return error if isinstance(error, str) else None
    return None


def _transient_for_status(response: Any, action: str) -> PointTTransientError:
    """Build a transient error for a non-rejection HTTP status."""
    status = response.status
    retry_after = _parse_retry_after(response) if status == 429 else None
    return PointTTransientError(
        f"{action} failed with HTTP {status}",
        status=status,
        retry_after=retry_after,
    )


async def exchange_code_for_tokens(
    session: aiohttp.ClientSession,
    code: str,
    code_verifier: str,
) -> tuple[str, str]:
    """Exchange authorization code for access and refresh tokens.

    Args:
        session: aiohttp ClientSession
        code: Authorization code from OAuth redirect
        code_verifier: PKCE code verifier

    Returns:
        tuple: (access_token, refresh_token)

    Raises:
        ConfigEntryAuthFailed: If the code was rejected (HTTP 4xx except 429) or
            the token response lacks the tokens
        PointTTransientError: On network errors, timeouts, HTTP 429/5xx or an
            unparseable response
    """
    data = {
        'grant_type': 'authorization_code',
        'client_id': OAUTH_CLIENT_ID,
        'code': code,
        'redirect_uri': OAUTH_REDIRECT_URI,
        'code_verifier': code_verifier,
    }

    try:
        async with session.post(OAUTH_TOKEN_URL, data=data) as response:
            if response.status == 429 or response.status >= 500:
                _LOGGER.warning(
                    "Token exchange temporarily failed (HTTP %s)", response.status
                )
                raise _transient_for_status(response, "Token exchange")
            if response.status != 200:
                _LOGGER.error("Token exchange rejected (HTTP %s)", response.status)
                raise ConfigEntryAuthFailed("Failed to exchange authorization code")

            try:
                token_data = await response.json()
            except (ValueError, aiohttp.ContentTypeError) as err:
                raise PointTTransientError(
                    "Token exchange returned an unparseable response",
                    status=response.status,
                ) from err
            # A 200 answer without both tokens as non-empty strings is a
            # defective server response, not a rejected code.
            if not (
                isinstance(token_data, dict)
                and _valid_token(token_data.get('access_token'))
                and _valid_token(token_data.get('refresh_token'))
            ):
                _LOGGER.error("Invalid token response: access/refresh token missing or empty")
                raise PointTTransientError(
                    "Invalid response from authentication server",
                    status=response.status,
                )
            return token_data['access_token'], token_data['refresh_token']

    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        _LOGGER.error("Network error during token exchange: %s", err)
        raise PointTTransientError("Cannot connect to authentication server") from err


class PointTRestClient:
    """Client for PointT REST API with OAuth2 token management."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        device_id: str,
        access_token: str,
        refresh_token: str,
        token_update_callback=None,
    ):
        """Initialize the PointT REST client.

        Args:
            session: aiohttp ClientSession for making requests
            device_id: The Bosch gateway device ID
            access_token: OAuth2 access token
            refresh_token: OAuth2 refresh token for token renewal
            token_update_callback: Optional async callback to persist updated tokens
                                   Called with (access_token, refresh_token) after refresh
        """
        self._session = session
        self.device_id = device_id
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._token_update_callback = token_update_callback
        self._refresh_lock = asyncio.Lock()
        self.base_url = POINTT_API_BASE_URL

    async def refresh_access_token(self, stale_token: str | None = None) -> str:
        """Refresh the access token using the refresh token.

        Refreshes are serialized per client. The access token that was rejected
        (``stale_token``, default: the current one) is remembered before waiting
        for the lock; if another caller already replaced it meanwhile, no second
        refresh is made and the refresh token is not reused.

        Returns:
            str: The current (new) access token

        Raises:
            ConfigEntryAuthFailed: Only if SingleKey ID confirmed the rejection
                (HTTP 401/403, or HTTP 400 with invalid_grant / invalid_client /
                unauthorized_client)
            PointTTransientError: For every other failure (429, 5xx, other
                status codes, network errors, timeouts, invalid JSON)
        """
        if stale_token is None:
            stale_token = self._access_token

        async with self._refresh_lock:
            if self._access_token != stale_token:
                _LOGGER.debug("Access token already refreshed by a concurrent request")
                return self._access_token
            return await self._refresh_access_token_locked()

    async def _refresh_access_token_locked(self) -> str:
        """Perform the token refresh. Caller must hold the refresh lock."""
        data = {
            'grant_type': 'refresh_token',
            'client_id': OAUTH_CLIENT_ID,
            'refresh_token': self._refresh_token,
        }
        try:
            async with self._session.post(OAUTH_TOKEN_URL, data=data) as response:
                if response.status in (401, 403):
                    _LOGGER.error(
                        "Refresh token rejected (HTTP %s) - re-authentication required",
                        response.status,
                    )
                    raise ConfigEntryAuthFailed(
                        "Refresh token expired - re-authentication required"
                    )
                if response.status == 400:
                    oauth_error = await _read_oauth_error(response)
                    if oauth_error in AUTH_REJECTION_ERRORS:
                        _LOGGER.error(
                            "Refresh token rejected (%s) - re-authentication required",
                            oauth_error,
                        )
                        raise ConfigEntryAuthFailed(
                            f"Refresh token rejected ({oauth_error}) - re-authentication required"
                        )
                    _LOGGER.warning(
                        "Token refresh failed with HTTP 400 (%s); treating as transient",
                        oauth_error or "no error code",
                    )
                    raise _transient_for_status(response, "Token refresh")
                if response.status != 200:
                    _LOGGER.warning(
                        "Token refresh temporarily failed (HTTP %s)", response.status
                    )
                    raise _transient_for_status(response, "Token refresh")

                try:
                    token_data = await response.json()
                except (ValueError, aiohttp.ContentTypeError) as err:
                    raise PointTTransientError(
                        "Token refresh returned an unparseable response",
                        status=response.status,
                    ) from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("Network error during token refresh: %s", err)
            raise PointTTransientError("Cannot connect to authentication server") from err

        # Validate the complete new pair before mutating anything, so a
        # defective 200 answer can never overwrite (or persist) valid tokens.
        if not isinstance(token_data, dict) or not _valid_token(token_data.get('access_token')):
            raise PointTTransientError(
                "Token refresh returned no usable access token", status=200
            )
        if 'refresh_token' in token_data:
            refresh_token = token_data['refresh_token']
            if not _valid_token(refresh_token):
                raise PointTTransientError(
                    "Token refresh returned an empty or invalid refresh token", status=200
                )
        else:
            # The refresh token is optional in a refresh response: keep ours.
            refresh_token = self._refresh_token

        self._access_token = token_data['access_token']
        self._refresh_token = refresh_token
        _LOGGER.debug("Access token refreshed successfully")

        # Persist updated tokens to config entry
        if self._token_update_callback:
            await self._token_update_callback(self._access_token, self._refresh_token)
            _LOGGER.debug("Updated tokens saved to config entry")

        return self._access_token

    async def _authorized_request(
        self,
        method: str,
        url: str,
        handler: Callable[[Any], Awaitable[Any]],
        *,
        json_body: Any = None,
        timeout: float = 10,
    ) -> Any:
        """Send an authorized request; on HTTP 401 refresh the token and retry once.

        ``handler`` receives the response inside the context manager and must
        raise ``aiohttp.ClientResponseError`` for HTTP errors.
        """
        for attempt in range(2):
            token = self._access_token
            headers = {"Authorization": f"Bearer {token}"}
            kwargs: dict[str, Any] = {"headers": headers, "timeout": timeout}
            if json_body is not None:
                headers["Content-Type"] = "application/json"
                kwargs["json"] = json_body
            try:
                async with getattr(self._session, method)(url, **kwargs) as response:
                    return await handler(response)
            except aiohttp.ClientResponseError as err:
                if err.status != 401 or attempt == 1:
                    raise
                _LOGGER.debug("Access token rejected (401), refreshing...")
                await self.refresh_access_token(stale_token=token)
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    async def _json_handler(response: Any) -> Any:
        response.raise_for_status()
        return await response.json()

    @staticmethod
    async def _status_handler(response: Any) -> bool:
        response.raise_for_status()
        return True

    @staticmethod
    async def _bulk_handler(response: Any) -> list[dict[str, Any]]:
        if response.status != 200:
            error_text = await response.text()
            raise aiohttp.ClientResponseError(
                response.request_info,
                response.history,
                status=response.status,
                message=error_text,
                headers=response.headers,
            )
        data = await response.json()
        return data if isinstance(data, list) else []

    async def get_resource(self, path: str) -> dict[str, Any] | None:
        """Get a resource from the PointT API.

        Automatically refreshes token on 401 and retries.

        Args:
            path: API endpoint path (e.g., "/zones/zn1/currentTemperature")

        Returns:
            dict: Resource data, or None if not found (404) / not available (403, 412)

        Raises:
            aiohttp.ClientError: If API request fails
            asyncio.TimeoutError: If request times out
            PointTTransientError: If a needed token refresh failed temporarily
            ConfigEntryAuthFailed: If a needed token refresh was rejected
        """
        url = f"{self.base_url}/pointt-api/api/v1/gateways/{self.device_id}/resource{path}"
        try:
            return await self._authorized_request("get", url, self._json_handler)
        except aiohttp.ClientResponseError as err:
            if err.status == 404:
                _LOGGER.debug("Resource not found: %s", path)
                return None
            if err.status in (403, 412):
                # 403 Forbidden - endpoint not accessible (common during discovery)
                # 412 Precondition Failed - endpoint requires conditions not met
                _LOGGER.debug("Resource not available (%s): %s", err.status, path)
                return None
            _LOGGER.error("API error getting resource %s: %s", path, err)
            raise
        except asyncio.TimeoutError:
            _LOGGER.error("Timeout getting resource: %s", path)
            raise

    async def set_resource(self, path: str, value: Any) -> bool:
        """Set a resource value in the PointT API.

        Automatically refreshes token on 401 and retries.

        Args:
            path: API endpoint path (e.g., "/zones/zn1/temperatureHeatingSetpoint")
            value: The value to set

        Returns:
            bool: True if successful

        Raises:
            aiohttp.ClientError: If API request fails
            asyncio.TimeoutError: If request times out
            PointTTransientError: If a needed token refresh failed temporarily
            ConfigEntryAuthFailed: If a needed token refresh was rejected
        """
        url = f"{self.base_url}/pointt-api/api/v1/gateways/{self.device_id}/resource{path}"
        try:
            return await self._authorized_request(
                "put", url, self._status_handler, json_body={"value": value}
            )
        except aiohttp.ClientResponseError as err:
            _LOGGER.error("API error setting resource %s: %s", path, err)
            raise
        except asyncio.TimeoutError:
            _LOGGER.error("Timeout setting resource: %s", path)
            raise

    async def get_gateways(self) -> list[dict[str, Any]]:
        """Get list of available gateways for this account.

        Returns:
            List of gateway dicts with deviceId and deviceType

        Raises:
            ConfigEntryAuthFailed: If authentication fails
        """
        url = f"{self.base_url}/pointt-api/api/v1/gateways/"
        try:
            return await self._authorized_request("get", url, self._json_handler)
        except aiohttp.ClientResponseError as err:
            _LOGGER.error("API error getting gateways: %s", err)
            raise

    async def post_bulk_resources(self, resource_paths: list[str]) -> list[dict[str, Any]]:
        """Fetch multiple resources through the PointT bulk endpoint."""
        payload = [{"gatewayId": self.device_id, "resourcePaths": resource_paths}]
        try:
            return await self._authorized_request(
                "post", BULK_URL, self._bulk_handler, json_body=payload, timeout=15
            )
        except aiohttp.ClientResponseError as err:
            _LOGGER.error(
                "Bulk API request failed for %d endpoints: %s",
                len(resource_paths),
                err,
            )
            raise

    async def get_device_info(self) -> dict[str, Any]:
        """Get basic device information.

        Returns:
            Dict with uuid, firmware, and product_id
        """
        uuid_data = await self.get_resource("/gateway/uuid")
        firmware_data = await self.get_resource("/gateway/versionFirmware")
        product_data = await self.get_resource("/gateway/productID")

        return {
            "uuid": uuid_data.get("value") if uuid_data else None,
            "firmware": firmware_data.get("value") if firmware_data else None,
            "product_id": product_data.get("value") if product_data else None,
        }
