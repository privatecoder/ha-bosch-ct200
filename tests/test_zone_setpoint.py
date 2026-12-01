"""Zone setpoint writes: mode-specific path, live mode check, combined mode change."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch.climate import RestBoschThermostat
from custom_components.bosch.rest_zone import RestZone

from .test_reliability import ZONE_TEMP, _coordinator, _http_error, _make_wrapper, _seed

MODE = "/zones/zn1/userMode"
EFFECTIVE = "/zones/zn1/temperatureHeatingSetpoint"
MANUAL = "/zones/zn1/manualTemperatureHeating"
OVERRIDE = "/zones/zn1/clockOverride/temperatureHeating"


async def _climate(cached_mode: str | None = "manual"):
    wrapper, client, _, _ = _make_wrapper()
    zone = RestZone(client=client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    seed = {ZONE_TEMP: 19.0, EFFECTIVE: 21.5}
    if cached_mode is not None:
        seed[MODE] = cached_mode
    await _seed(wrapper, seed)
    await zone.update()
    coordinator = _coordinator()
    climate = RestBoschThermostat(coordinator, MagicMock(), "uuid-1", zone, wrapper)
    return climate, zone, client, coordinator


def _writes(client):
    return [call.args[:2] for call in client.set_resource.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("live_mode", "expected_path", "attribute"),
    [
        ("manual", MANUAL, "manual_temp_heating"),
        ("automatic", OVERRIDE, "clock_override_temp"),
    ],
)
async def test_writes_setpoint_of_live_mode(live_mode, expected_path, attribute):
    """The live mode selects the path; the effective setpoint is not assumed."""
    climate, zone, client, coordinator = await _climate("manual")
    client.get_resource = AsyncMock(return_value={"value": live_mode})

    await climate.async_set_temperature(temperature=22.0)

    client.get_resource.assert_awaited_once_with(MODE)
    assert _writes(client) == [(expected_path, 22.0)]
    assert getattr(zone, attribute) == 22.0
    # Only the next poll of temperatureHeatingSetpoint changes the target.
    assert zone.target_temperature == 21.5
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_mode_changed_in_app_overrides_cached_mode():
    """Cache says manual, Bosch says automatic: write the override, not manual."""
    climate, zone, client, _ = await _climate("manual")
    client.get_resource = AsyncMock(return_value={"value": "automatic"})

    await climate.async_set_temperature(temperature=23.0)

    assert _writes(client) == [(OVERRIDE, 23.0)]
    assert zone.hvac_mode == "auto"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "live_read",
    [
        AsyncMock(side_effect=asyncio.TimeoutError()),
        AsyncMock(side_effect=_http_error(500)),
        AsyncMock(return_value=None),
        AsyncMock(return_value={"value": "holiday"}),
        AsyncMock(return_value={"oops": 1}),
    ],
    ids=["timeout", "http500", "missing", "unknown", "malformed"],
)
async def test_unconfirmed_mode_blocks_write(live_read):
    """A failed or unknown live mode read aborts before any write."""
    climate, zone, client, _ = await _climate("manual")
    client.get_resource = live_read

    with pytest.raises(HomeAssistantError) as exc:
        await climate.async_set_temperature(temperature=22.0)

    assert not isinstance(exc.value, ServiceValidationError)
    client.set_resource.assert_not_awaited()
    assert zone.manual_temp_heating is None or zone.manual_temp_heating != 22.0


@pytest.mark.asyncio
@pytest.mark.parametrize("cached_mode", ["manual", None])
async def test_live_mode_off_is_validation_error(cached_mode):
    climate, _, client, _ = await _climate(cached_mode)
    client.get_resource = AsyncMock(return_value={"value": "off"})

    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=22.0)

    client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cached_mode", "hvac_mode", "expected"),
    [
        ("manual", "auto", [(MODE, "automatic"), (OVERRIDE, 22.0)]),
        ("automatic", "heat", [(MODE, "manual"), (MANUAL, 22.0)]),
        ("off", "heat", [(MODE, "manual"), (MANUAL, 22.0)]),
        ("off", "auto", [(MODE, "automatic"), (OVERRIDE, 22.0)]),
    ],
)
async def test_explicit_mode_is_applied_first(cached_mode, hvac_mode, expected):
    """set_temperature with hvac_mode switches the mode, then writes its setpoint."""
    climate, zone, client, _ = await _climate(cached_mode)
    client.get_resource = AsyncMock()

    await climate.async_set_temperature(temperature=22.0, hvac_mode=hvac_mode)

    assert _writes(client) == expected
    client.get_resource.assert_not_awaited()
    assert zone.hvac_mode == hvac_mode


@pytest.mark.asyncio
@pytest.mark.parametrize("hvac_mode", ["off", "cool"])
async def test_conflicting_or_unknown_mode_rejected_before_any_write(hvac_mode):
    climate, _, client, _ = await _climate("manual")

    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=22.0, hvac_mode=hvac_mode)

    client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_mode_write_skips_setpoint():
    climate, zone, client, coordinator = await _climate("manual")
    client.set_resource = AsyncMock(side_effect=_http_error(400))

    with pytest.raises(HomeAssistantError):
        await climate.async_set_temperature(temperature=22.0, hvac_mode="auto")

    assert _writes(client) == [(MODE, "automatic")]
    assert zone.hvac_mode == "heat"
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_setpoint_after_mode_change_reports_partial_failure():
    """Mode switched but setpoint rejected: the error says so and state is re-read."""
    climate, zone, client, coordinator = await _climate("manual")
    client.set_resource = AsyncMock(side_effect=[True, _http_error(400)])

    with pytest.raises(HomeAssistantError, match="was switched to 'auto'"):
        await climate.async_set_temperature(temperature=22.0, hvac_mode="auto")

    assert _writes(client) == [(MODE, "automatic"), (OVERRIDE, 22.0)]
    assert zone.hvac_mode == "auto"
    assert zone.clock_override_temp != 22.0
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_commands_for_one_zone_are_serialized():
    """A mode change waits until a running setpoint command has finished."""
    climate, _, client, _ = await _climate("manual")
    release = asyncio.Event()
    order = []

    async def _slow_read(path):
        order.append("read")
        await release.wait()
        return {"value": "manual"}

    async def _write(path, value):
        order.append(path)
        return True

    client.get_resource = AsyncMock(side_effect=_slow_read)
    client.set_resource = AsyncMock(side_effect=_write)

    first = asyncio.create_task(climate.async_set_temperature(temperature=22.0))
    await asyncio.sleep(0)
    second = asyncio.create_task(climate.async_set_hvac_mode("auto"))
    await asyncio.sleep(0)
    assert order == ["read"]
    release.set()
    await asyncio.gather(first, second)

    assert order == ["read", MANUAL, MODE]
