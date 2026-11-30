"""Tests for PointT REST API client."""
import sys
import pytest
import aiohttp
from aiohttp import ClientSession
from unittest.mock import AsyncMock, MagicMock, patch
import importlib.util
from pathlib import Path
from types import ModuleType

# Load pointt_rest_client module directly without triggering package __init__.py
pointt_rest_client_path = Path(__file__).parent.parent / "custom_components" / "bosch" / "pointt_rest_client.py"
custom_components_pkg = ModuleType("custom_components")
bosch_pkg = ModuleType("custom_components.bosch")
bosch_pkg.__path__ = [str(pointt_rest_client_path.parent)]

# Scope the stub package to loading this module only; previously it replaced
# the real `custom_components.bosch` package for the rest of the test session.
# Shared modules are imported first so their classes stay identical.
import homeassistant.exceptions  # noqa: E402,F401

_stub_modules = {"custom_components.bosch": bosch_pkg}
if "custom_components" not in sys.modules:
    _stub_modules["custom_components"] = custom_components_pkg

with patch.dict(sys.modules, _stub_modules):

    spec = importlib.util.spec_from_file_location(
        "custom_components.bosch.pointt_rest_client",
        pointt_rest_client_path,
    )
    pointt_rest_client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pointt_rest_client)

PointTRestClient = pointt_rest_client.PointTRestClient


@pytest.fixture
def mock_session():
    """Create a mock aiohttp session."""
    return MagicMock(spec=ClientSession)


def test_client_initialization(mock_session):
    """Test client initializes with correct parameters."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="test_access_token",
        refresh_token="test_refresh_token"
    )

    assert client.device_id == "101270435"
    assert client._access_token == "test_access_token"
    assert client._refresh_token == "test_refresh_token"
    assert client._session == mock_session
    assert client.base_url == "https://pointt-api.bosch-thermotechnology.com"


@pytest.mark.asyncio
async def test_exchange_code_for_tokens(mock_session):
    """Test exchanging authorization code for tokens."""
    exchange_code_for_tokens = pointt_rest_client.exchange_code_for_tokens

    # Mock successful token response
    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={
        "access_token": "new_access_token",
        "refresh_token": "new_refresh_token",
        "expires_in": 3600,
        "token_type": "Bearer"
    })
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    # Make session.post return the mock response
    mock_session.post = MagicMock(return_value=mock_response)

    access_token, refresh_token = await exchange_code_for_tokens(
        session=mock_session,
        code="test_auth_code",
        code_verifier="test_verifier"
    )

    assert access_token == "new_access_token"
    assert refresh_token == "new_refresh_token"

    # Verify correct API call was made
    mock_session.post.assert_called_once()
    call_args = mock_session.post.call_args
    assert call_args[0][0] == "https://singlekey-id.com/auth/connect/token"

    # Verify POST data payload
    assert call_args[1]['data']['grant_type'] == 'authorization_code'
    assert call_args[1]['data']['code'] == 'test_auth_code'
    assert call_args[1]['data']['code_verifier'] == 'test_verifier'
    assert call_args[1]['data']['client_id'] == '762162C0-FA2D-4540-AE66-6489F189FADC'
    assert call_args[1]['data']['redirect_uri'] == 'com.bosch.tt.dashtt.pointt://app/login'


@pytest.mark.asyncio
async def test_exchange_code_for_tokens_non_200_response(mock_session):
    """Test token exchange handles non-200 HTTP responses."""
    from homeassistant.exceptions import ConfigEntryAuthFailed
    exchange_code_for_tokens = pointt_rest_client.exchange_code_for_tokens

    # Mock error response
    mock_response = AsyncMock()
    mock_response.status = 400
    mock_response.text = AsyncMock(return_value="Bad Request: invalid code")
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    mock_session.post = MagicMock(return_value=mock_response)

    # Should raise ConfigEntryAuthFailed
    with pytest.raises(ConfigEntryAuthFailed, match="Failed to exchange authorization code"):
        await exchange_code_for_tokens(
            session=mock_session,
            code="invalid_code",
            code_verifier="test_verifier"
        )


@pytest.mark.asyncio
async def test_exchange_code_for_tokens_network_error(mock_session):
    """Test token exchange handles network errors."""
    from homeassistant.exceptions import ConfigEntryAuthFailed
    exchange_code_for_tokens = pointt_rest_client.exchange_code_for_tokens

    # Mock network error
    mock_session.post = MagicMock(side_effect=aiohttp.ClientError("Connection timeout"))

    # A network error is transient, not an invalid code / credential rejection (A9).
    with pytest.raises(pointt_rest_client.PointTTransientError, match="Cannot connect to authentication server") as exc_info:
        await exchange_code_for_tokens(
            session=mock_session,
            code="test_code",
            code_verifier="test_verifier"
        )
    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)


@pytest.mark.asyncio
async def test_exchange_code_for_tokens_invalid_json_response(mock_session):
    """Test token exchange handles invalid JSON response (missing keys)."""
    from homeassistant.exceptions import ConfigEntryAuthFailed
    exchange_code_for_tokens = pointt_rest_client.exchange_code_for_tokens

    # Mock response with missing token keys
    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={
        "expires_in": 3600,
        "token_type": "Bearer"
        # Missing access_token and refresh_token
    })
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    mock_session.post = MagicMock(return_value=mock_response)

    # Review round 1 / M4: a 200 answer without tokens is a defective server
    # response (transient), not a rejected code -> no ConfigEntryAuthFailed.
    with pytest.raises(pointt_rest_client.PointTTransientError, match="Invalid response from authentication server") as exc_info:
        await exchange_code_for_tokens(
            session=mock_session,
            code="test_code",
            code_verifier="test_verifier"
        )
    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)


@pytest.mark.asyncio
async def test_refresh_access_token(mock_session):
    """Test refreshing an expired access token."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123"
    )

    # Mock successful token response
    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={
        "access_token": "new_access_token",
        "refresh_token": "new_refresh_token",
        "expires_in": 3600
    })
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    # Mock post method to return the context manager properly
    mock_session.post = MagicMock(return_value=mock_response)

    new_token = await client.refresh_access_token()

    assert new_token == "new_access_token"
    assert client._access_token == "new_access_token"
    assert client._refresh_token == "new_refresh_token"


@pytest.mark.asyncio
async def test_get_resource_success(mock_session):
    """Test getting a resource successfully."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="test_access_token",
        refresh_token="refresh_token_123"
    )

    # Mock successful resource response
    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={
        "value": 21.5,
        "type": "float"
    })
    mock_response.raise_for_status = MagicMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    mock_session.get = MagicMock(return_value=mock_response)

    result = await client.get_resource("/zones/zn1/currentTemperature")

    assert result == {"value": 21.5, "type": "float"}
    # Verify correct URL and headers
    mock_session.get.assert_called_once()
    call_args = mock_session.get.call_args
    assert "/zones/zn1/currentTemperature" in call_args[0][0]
    assert "Bearer test_access_token" in call_args[1]["headers"]["Authorization"]


@pytest.mark.asyncio
async def test_get_resource_with_token_refresh_on_401(mock_session):
    """Test get_resource refreshes token on 401 and retries."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123"
    )

    # Mock token refresh response
    token_response = AsyncMock()
    token_response.status = 200
    token_response.json = AsyncMock(return_value={
        "access_token": "new_access_token",
        "refresh_token": "new_refresh_token",
        "expires_in": 3600
    })
    token_response.__aenter__ = AsyncMock(return_value=token_response)
    token_response.__aexit__ = AsyncMock(return_value=None)

    # Mock first get response (401 Unauthorized)
    error_response = AsyncMock()
    error_response.status = 401
    error_response.raise_for_status = MagicMock(
        side_effect=aiohttp.ClientResponseError(
            request_info=MagicMock(),
            history=(),
            status=401,
            message="Unauthorized",
            headers={}
        )
    )
    error_response.__aenter__ = AsyncMock(return_value=error_response)
    error_response.__aexit__ = AsyncMock(return_value=None)

    # Mock second get response (success after token refresh)
    success_response = AsyncMock()
    success_response.status = 200
    success_response.json = AsyncMock(return_value={
        "value": 21.5,
        "type": "float"
    })
    success_response.raise_for_status = MagicMock()
    success_response.__aenter__ = AsyncMock(return_value=success_response)
    success_response.__aexit__ = AsyncMock(return_value=None)

    # Setup mock_session.post for token refresh and get for resource requests
    mock_session.post = MagicMock(return_value=token_response)
    mock_session.get = MagicMock(side_effect=[error_response, success_response])

    result = await client.get_resource("/zones/zn1/currentTemperature")

    # Verify result
    assert result == {"value": 21.5, "type": "float"}
    # Verify token was refreshed
    assert client._access_token == "new_access_token"
    # Verify get was called twice (first 401, then retry after refresh)
    assert mock_session.get.call_count == 2
    # Verify post was called once (token refresh)
    assert mock_session.post.call_count == 1


@pytest.mark.asyncio
async def test_get_resource_404_not_found(mock_session):
    """Test get_resource returns None for 404."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="test_access_token",
        refresh_token="refresh_token_123"
    )

    # Mock 404 response
    mock_response = AsyncMock()
    mock_response.status = 404
    mock_response.raise_for_status = MagicMock(
        side_effect=aiohttp.ClientResponseError(
            request_info=MagicMock(),
            history=(),
            status=404,
            message="Not Found",
            headers={}
        )
    )
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    mock_session.get = MagicMock(return_value=mock_response)

    result = await client.get_resource("/invalid/path")

    assert result is None


@pytest.mark.asyncio
async def test_set_resource_success(mock_session):
    """Test setting a resource successfully."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="test_access_token",
        refresh_token="refresh_token_123"
    )

    # Mock successful put response
    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.raise_for_status = MagicMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    mock_session.put = MagicMock(return_value=mock_response)

    result = await client.set_resource("/zones/zn1/temperatureHeatingSetpoint", 21.5)

    assert result is True
    # Verify correct URL, headers, and payload
    mock_session.put.assert_called_once()
    call_args = mock_session.put.call_args
    assert "/zones/zn1/temperatureHeatingSetpoint" in call_args[0][0]
    assert "Bearer test_access_token" in call_args[1]["headers"]["Authorization"]
    assert call_args[1]["json"] == {"value": 21.5}


@pytest.mark.asyncio
async def test_set_resource_with_token_refresh_on_401(mock_session):
    """Test set_resource refreshes token on 401 and retries."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123"
    )

    # Mock token refresh response
    token_response = AsyncMock()
    token_response.status = 200
    token_response.json = AsyncMock(return_value={
        "access_token": "new_access_token",
        "refresh_token": "new_refresh_token",
        "expires_in": 3600
    })
    token_response.__aenter__ = AsyncMock(return_value=token_response)
    token_response.__aexit__ = AsyncMock(return_value=None)

    # Mock first put response (401 Unauthorized)
    error_response = AsyncMock()
    error_response.status = 401
    error_response.raise_for_status = MagicMock(
        side_effect=aiohttp.ClientResponseError(
            request_info=MagicMock(),
            history=(),
            status=401,
            message="Unauthorized",
            headers={}
        )
    )
    error_response.__aenter__ = AsyncMock(return_value=error_response)
    error_response.__aexit__ = AsyncMock(return_value=None)

    # Mock second put response (success after token refresh)
    success_response = AsyncMock()
    success_response.status = 200
    success_response.raise_for_status = MagicMock()
    success_response.__aenter__ = AsyncMock(return_value=success_response)
    success_response.__aexit__ = AsyncMock(return_value=None)

    # Setup mocks
    mock_session.post = MagicMock(return_value=token_response)
    mock_session.put = MagicMock(side_effect=[error_response, success_response])

    result = await client.set_resource("/zones/zn1/temperatureHeatingSetpoint", 21.5)

    assert result is True
    # Verify token was refreshed
    assert client._access_token == "new_access_token"
    # Verify put was called twice (first 401, then retry after refresh)
    assert mock_session.put.call_count == 2
    # Verify post was called once (token refresh)
    assert mock_session.post.call_count == 1


@pytest.mark.asyncio
async def test_get_gateways(mock_session):
    """Test listing available gateways."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="valid_token",
        refresh_token="refresh_token_123"
    )

    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value=[
        {"deviceId": "101270435", "deviceType": "rrc2"},
        {"deviceId": "987654321", "deviceType": "rrc2"}
    ])
    mock_response.raise_for_status = MagicMock()

    mock_session.get = MagicMock(return_value=mock_response)
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=None)

    gateways = await client.get_gateways()

    assert len(gateways) == 2
    assert gateways[0]["deviceId"] == "101270435"


@pytest.mark.asyncio
async def test_get_device_info(mock_session):
    """Test getting device information."""
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="valid_token",
        refresh_token="refresh_token_123"
    )

    # Mock multiple resource calls
    uuid_response = {"id": "/gateway/uuid", "value": "101270435"}
    firmware_response = {"id": "/gateway/versionFirmware", "value": "05.04.00"}
    product_response = {"id": "/gateway/productID", "value": "8737906739"}

    mock_session.get = AsyncMock()

    async def mock_get_resource(path):
        """Mock get_resource based on path."""
        if "uuid" in path:
            return uuid_response
        elif "versionFirmware" in path:
            return firmware_response
        elif "productID" in path:
            return product_response
        return None

    client.get_resource = AsyncMock(side_effect=mock_get_resource)

    device_info = await client.get_device_info()

    assert device_info["uuid"] == "101270435"
    assert device_info["firmware"] == "05.04.00"
    assert device_info["product_id"] == "8737906739"


# ---------------------------------------------------------------------------
# A9: reauth only on a confirmed credential rejection, serialized refresh
# ---------------------------------------------------------------------------


def _token_response(status, *, json_body=None, text="", headers=None, json_error=None):
    """Build a mocked token endpoint response usable as async context manager."""
    response = AsyncMock()
    response.status = status
    response.headers = headers or {}
    if json_error is not None:
        response.json = AsyncMock(side_effect=json_error)
    else:
        response.json = AsyncMock(return_value=json_body)
    response.text = AsyncMock(return_value=text)
    response.__aenter__ = AsyncMock(return_value=response)
    response.__aexit__ = AsyncMock(return_value=None)
    return response


def _refresh_client(mock_session):
    return PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123",
    )


@pytest.mark.asyncio
async def test_refresh_503_is_transient_not_auth_failed(mock_session):
    """A temporary server error at SingleKey ID must not start a reauth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    mock_session.post = MagicMock(return_value=_token_response(503, text="unavailable"))
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()

    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)
    assert exc_info.value.status == 503
    assert client._refresh_token == "refresh_token_123"


@pytest.mark.asyncio
async def test_refresh_429_is_transient_with_retry_after(mock_session):
    """Rate limiting is transient and carries the server's Retry-After seconds."""
    mock_session.post = MagicMock(
        return_value=_token_response(429, headers={"Retry-After": "120"})
    )
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()

    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == 120.0


@pytest.mark.asyncio
async def test_refresh_client_error_is_transient(mock_session):
    """Network failures while refreshing are transient."""
    mock_session.post = MagicMock(side_effect=aiohttp.ClientError("connection reset"))
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError):
        await client.refresh_access_token()


@pytest.mark.asyncio
async def test_refresh_timeout_is_transient(mock_session):
    """Timeouts while refreshing are transient."""
    import asyncio

    mock_session.post = MagicMock(side_effect=asyncio.TimeoutError())
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError):
        await client.refresh_access_token()


@pytest.mark.asyncio
async def test_refresh_invalid_json_is_transient(mock_session):
    """A 200 answer without parseable JSON is a server problem, not bad credentials."""
    mock_session.post = MagicMock(
        return_value=_token_response(200, json_error=ValueError("not json"))
    )
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError):
        await client.refresh_access_token()


@pytest.mark.asyncio
@pytest.mark.parametrize("oauth_error", ["invalid_grant", "invalid_client", "unauthorized_client"])
async def test_refresh_400_with_rejection_error_is_auth_failed(mock_session, oauth_error):
    """A revoked/invalid refresh token must trigger reauth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    mock_session.post = MagicMock(
        return_value=_token_response(400, json_body={"error": oauth_error})
    )
    client = _refresh_client(mock_session)

    with pytest.raises(ConfigEntryAuthFailed):
        await client.refresh_access_token()


@pytest.mark.asyncio
async def test_refresh_400_with_other_error_is_transient(mock_session):
    """A 400 without a credential-rejection error code is not treated as reauth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    mock_session.post = MagicMock(
        return_value=_token_response(400, json_body={"error": "invalid_request"})
    )
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()
    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_refresh_401_403_is_auth_failed(mock_session, status):
    """401/403 from the token endpoint are confirmed credential rejections."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    mock_session.post = MagicMock(return_value=_token_response(status))
    client = _refresh_client(mock_session)

    with pytest.raises(ConfigEntryAuthFailed):
        await client.refresh_access_token()


@pytest.mark.asyncio
async def test_parallel_401s_refresh_token_exactly_once(mock_session):
    """Two concurrent requests hitting 401 must share a single token refresh."""
    import asyncio

    client = _refresh_client(mock_session)
    both_rejected = asyncio.Event()
    rejected_count = 0

    def _make_get_response(url, headers, timeout):
        del url, timeout
        response = AsyncMock()
        if headers["Authorization"] == "Bearer old_token":

            async def _enter_rejected(*_args):
                nonlocal rejected_count
                rejected_count += 1
                if rejected_count == 2:
                    both_rejected.set()
                await both_rejected.wait()
                return response

            response.__aenter__ = _enter_rejected
            response.raise_for_status = MagicMock(
                side_effect=aiohttp.ClientResponseError(
                    request_info=MagicMock(), history=(), status=401, message="Unauthorized"
                )
            )
        else:
            response.__aenter__ = AsyncMock(return_value=response)
            response.raise_for_status = MagicMock()
            response.json = AsyncMock(return_value={"value": 21.5})
        response.__aexit__ = AsyncMock(return_value=None)
        return response

    token_response = _token_response(
        200, json_body={"access_token": "new_token", "refresh_token": "new_refresh"}
    )

    async def _enter_token(*_args):
        await asyncio.sleep(0)
        return token_response

    token_response.__aenter__ = _enter_token
    mock_session.get = MagicMock(side_effect=_make_get_response)
    mock_session.post = MagicMock(return_value=token_response)

    results = await asyncio.gather(
        client.get_resource("/zones/zn1/temperatureActual"),
        client.get_resource("/zones/zn1/temperatureHeatingSetpoint"),
    )

    assert results == [{"value": 21.5}, {"value": 21.5}]
    assert mock_session.post.call_count == 1
    assert client._access_token == "new_token"


@pytest.mark.asyncio
async def test_bulk_retries_once_after_401_with_refreshed_token(mock_session):
    """The bulk endpoint shares the 401-refresh-retry behaviour."""
    client = _refresh_client(mock_session)

    unauthorized = _token_response(401, text="Unauthorized")
    success = _token_response(200, json_body=[{"gatewayId": "101270435", "resourcePaths": []}])
    token_response = _token_response(
        200, json_body={"access_token": "new_token", "refresh_token": "new_refresh"}
    )
    mock_session.post = MagicMock(side_effect=[unauthorized, token_response, success])

    result = await client.post_bulk_resources(["/zones/zn1/temperatureActual"])

    assert result == [{"gatewayId": "101270435", "resourcePaths": []}]
    assert mock_session.post.call_args_list[2].kwargs["headers"]["Authorization"] == "Bearer new_token"


@pytest.mark.asyncio
async def test_exchange_code_server_error_is_transient(mock_session):
    """A 5xx during the code exchange is not an invalid code."""
    mock_session.post = MagicMock(return_value=_token_response(502, text="bad gateway"))

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await pointt_rest_client.exchange_code_for_tokens(
            session=mock_session, code="code", code_verifier="verifier"
        )
    assert exc_info.value.status == 502


# ---------------------------------------------------------------------------
# Review round 1 – M4: a defective HTTP 200 must never overwrite credentials
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"access_token": None, "refresh_token": None},
        {"access_token": "", "refresh_token": "new_refresh"},
        {"access_token": 123, "refresh_token": "new_refresh"},
        {"access_token": "new_token", "refresh_token": None},
        {"access_token": "new_token", "refresh_token": ""},
        {"access_token": "new_token", "refresh_token": ["x"]},
        ["not", "a", "dict"],
    ],
)
async def test_refresh_defective_200_keeps_state_and_skips_callback(mock_session, body):
    """Invalid token pairs are transient: old tokens kept, no persistence, no reauth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    callback = AsyncMock()
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123",
        token_update_callback=callback,
    )
    mock_session.post = MagicMock(return_value=_token_response(200, json_body=body))

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()

    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)
    assert client._access_token == "old_token"
    assert client._refresh_token == "refresh_token_123"
    callback.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_without_refresh_token_key_keeps_existing_one(mock_session):
    """An omitted (optional) refresh_token keeps the current refresh token."""
    callback = AsyncMock()
    client = PointTRestClient(
        session=mock_session,
        device_id="101270435",
        access_token="old_token",
        refresh_token="refresh_token_123",
        token_update_callback=callback,
    )
    mock_session.post = MagicMock(
        return_value=_token_response(200, json_body={"access_token": "new_token"})
    )

    assert await client.refresh_access_token() == "new_token"
    assert client._refresh_token == "refresh_token_123"
    callback.assert_awaited_once_with("new_token", "refresh_token_123")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"access_token": "a", "refresh_token": None},
        {"access_token": None, "refresh_token": "r"},
        {"access_token": "", "refresh_token": "r"},
        {"access_token": "a"},
    ],
)
async def test_exchange_defective_200_is_transient(mock_session, body):
    """The code exchange requires both tokens as non-empty strings."""
    mock_session.post = MagicMock(return_value=_token_response(200, json_body=body))

    with pytest.raises(pointt_rest_client.PointTTransientError):
        await pointt_rest_client.exchange_code_for_tokens(
            session=mock_session, code="code", code_verifier="verifier"
        )


# ---------------------------------------------------------------------------
# Review round 1 – Nit: Retry-After only as non-negative integer seconds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("120", 120.0),
        ("0", 0.0),
        (" 30 ", 30.0),
        ("inf", None),
        ("Infinity", None),
        ("nan", None),
        ("-5", None),
        ("1.5", None),
        ("1e3", None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        (None, None),
    ],
)
def test_retry_after_accepts_only_integer_seconds(header, expected):
    response = MagicMock()
    response.headers = {} if header is None else {"Retry-After": header}
    assert pointt_rest_client._parse_retry_after(response) == expected


# ---------------------------------------------------------------------------
# Review round 2 – F5: oversized Retry-After is discarded
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    # Round 3: values above one day are capped (86401 -> 86400), only
    # unrepresentable digit strings are discarded.
    [("86400", 86400.0), ("86401", 86400.0), ("9" * 20, None), ("1" * 310, None)],
)
def test_retry_after_rejects_oversized_values(header, expected):
    response = MagicMock()
    response.headers = {"Retry-After": header}
    assert pointt_rest_client._parse_retry_after(response) == expected


@pytest.mark.asyncio
async def test_refresh_429_with_oversized_retry_after_stays_transient(mock_session):
    """HTTP 429 with an unrepresentable Retry-After: transient, retry_after None, no reauth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    mock_session.post = MagicMock(
        return_value=_token_response(429, headers={"Retry-After": "1" * 310})
    )
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()

    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)
    assert exc_info.value.status == 429
    assert exc_info.value.retry_after is None
    assert client._refresh_token == "refresh_token_123"


# ---------------------------------------------------------------------------
# Review round 3 – Nit: leading zeros, overflow guard separate from the cap
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("000120", 120.0),
        ("0000", 0.0),
        ("00086400", 86400.0),
        ("86401", 86400.0),
        ("172800", 86400.0),
        ("999999999999999", 86400.0),  # 15 significant digits: representable, capped
        ("0" * 50 + "120", 120.0),  # leading zeros do not count towards the guard
        ("1" * 16, None),  # beyond the overflow guard: discarded
    ],
)
def test_retry_after_leading_zeros_and_cap(header, expected):
    response = MagicMock()
    response.headers = {"Retry-After": header}
    assert pointt_rest_client._parse_retry_after(response) == expected


@pytest.mark.asyncio
async def test_refresh_429_with_long_retry_after_is_capped_to_one_day(mock_session):
    mock_session.post = MagicMock(
        return_value=_token_response(429, headers={"Retry-After": "172800"})
    )
    client = _refresh_client(mock_session)

    with pytest.raises(pointt_rest_client.PointTTransientError) as exc_info:
        await client.refresh_access_token()

    assert exc_info.value.retry_after == 86400.0
