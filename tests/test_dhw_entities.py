"""DHW number ranges, placeholder handling and the disinfection time entity."""
from __future__ import annotations

from datetime import time as dt_time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch import number as number_platform
from custom_components.bosch import time as time_platform
from custom_components.bosch.const import COORDINATOR, DOMAIN, GATEWAY, TIME
from custom_components.bosch.rest_dhw_circuit import RestDhwCircuit
from custom_components.bosch.time import (
    RestDhwThermalDisinfectTime,
    minutes_to_time,
    time_to_minutes,
)

from .test_reliability import _coordinator, _make_wrapper, _seed

DHW = "/dhwCircuits/dhw1"


def _setup_hass(wrapper):
    dhw = RestDhwCircuit(
        client=wrapper.client, dhw_id="dhw1", device_id="123456789", gateway_wrapper=wrapper
    )
    gateway = SimpleNamespace(
        zones=[],
        rest_heating_circuits=[],
        dhw_circuits=[dhw],
        device_model="Bosch",
        device_type="CT200",
        firmware="x",
        system_cache={},
        set_resource_value=wrapper.set_resource_value,
        is_path_fresh=wrapper.is_path_fresh,
    )
    hass = MagicMock()
    hass.data = {DOMAIN: {"uuid-1": {COORDINATOR: _coordinator(), GATEWAY: gateway}}}
    entry = MagicMock()
    entry.data = {"uuid": "uuid-1"}
    entry.options = {}
    return hass, entry, dhw


async def _dhw_numbers(wrapper):
    hass, entry, dhw = _setup_hass(wrapper)
    added = []
    await number_platform.async_setup_entry(hass, entry, added.extend)
    return {n._number_type: n for n in added if hasattr(n, "_dhw")}, dhw


@pytest.mark.asyncio
async def test_dhw_number_ranges_match_ct200_limits():
    """Write limits follow the CT200 metadata (minValue/maxValue/stepSize)."""
    wrapper, _, _, _ = _make_wrapper()
    numbers, _ = await _dhw_numbers(wrapper)

    duration = numbers["extra_dhw_duration"]
    assert (duration.native_min_value, duration.native_max_value, duration.native_step) == (
        15.0,
        2880.0,
        15.0,
    )
    high = numbers["temp_high"]
    assert (high.native_min_value, high.native_max_value, high.native_step) == (10.0, 80.0, 1.0)
    # The disinfection time is no longer a number entity.
    assert "thermal_disinfect_time" not in numbers


@pytest.mark.asyncio
async def test_dhw_number_placeholder_outside_range_is_unknown():
    """temperatureLevels/high reads 0 on instantaneous DHW: not a setpoint."""
    wrapper, _, _, _ = _make_wrapper()
    numbers, dhw = await _dhw_numbers(wrapper)
    await _seed(wrapper, {f"{DHW}/temperatureLevels/high": 0.0, f"{DHW}/extraDhwDuration": 15.0})
    await dhw.update()

    assert numbers["temp_high"].native_value is None
    assert numbers["extra_dhw_duration"].native_value == 15.0


@pytest.mark.asyncio
async def test_dhw_number_rejects_old_out_of_range_values():
    """Values allowed by the old limits but not by the CT200 are refused unsent."""
    wrapper, client, _, _ = _make_wrapper()
    numbers, _ = await _dhw_numbers(wrapper)

    with pytest.raises(ServiceValidationError):
        await numbers["extra_dhw_duration"].async_set_native_value(5.0)
    with pytest.raises(ServiceValidationError):
        await numbers["extra_dhw_duration"].async_set_native_value(3000.0)
    client.set_resource.assert_not_awaited()


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (0, dt_time(0, 0)),
        (60.0, dt_time(1, 0)),
        (61, dt_time(1, 1)),
        (1439, dt_time(23, 59)),
        (1440, None),
        (-1, None),
        (60.5, None),
        ("x", None),
        (None, None),
    ],
)
def test_minutes_to_time(minutes, expected):
    assert minutes_to_time(minutes) == expected


def test_time_to_minutes():
    assert time_to_minutes(dt_time(1, 0)) == 60
    assert time_to_minutes(dt_time(23, 59)) == 1439
    with pytest.raises(ServiceValidationError):
        time_to_minutes(dt_time(1, 0, 30))


@pytest.mark.asyncio
async def test_disinfect_time_reads_and_writes_minutes_after_midnight():
    wrapper, client, _, _ = _make_wrapper()
    hass, _, dhw = _setup_hass(wrapper)
    coordinator = _coordinator()
    entity = RestDhwThermalDisinfectTime(coordinator, hass, "uuid-1", dhw, wrapper)
    await _seed(wrapper, {f"{DHW}/thermalDisinfect/time": 60.0})
    await dhw.update()

    assert entity.native_value == dt_time(1, 0)
    assert entity.unique_id == "uuid-1dhw1_thermal_disinfect_time"

    await entity.async_set_value(dt_time(2, 30))

    client.set_resource.assert_awaited_once()
    assert client.set_resource.await_args.args[:2] == (f"{DHW}/thermalDisinfect/time", 150)
    assert entity.native_value == dt_time(2, 30)
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("number_type", "value", "valid"),
    [
        ("extra_dhw_duration", 15.0, True),
        ("extra_dhw_duration", 2880.0, True),
        ("extra_dhw_duration", 45.0, True),
        ("extra_dhw_duration", 16.0, False),
        ("temp_high", 10.0, True),
        ("temp_high", 80.0, True),
        ("temp_high", 55.5, False),
    ],
)
async def test_dhw_number_step_grid(number_type, value, valid):
    """Values off the CT200 step grid are refused before the PUT."""
    wrapper, client, _, _ = _make_wrapper()
    numbers, _ = await _dhw_numbers(wrapper)

    if valid:
        await numbers[number_type].async_set_native_value(value)
        client.set_resource.assert_awaited_once()
        assert client.set_resource.await_args.args[1] == value
    else:
        with pytest.raises(ServiceValidationError):
            await numbers[number_type].async_set_native_value(value)
        client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "created"),
    [({}, 1), ({"preset": "combi_external_rooms"}, 0), ({"groups": ["dhw_storage"]}, 1)],
)
async def test_time_platform_respects_scope(options, created):
    wrapper, _, _, _ = _make_wrapper()
    hass, entry, _ = _setup_hass(wrapper)
    entry.options = options
    added = []

    await time_platform.async_setup_entry(hass, entry, added.extend)

    assert len(added) == created
    assert hass.data[DOMAIN]["uuid-1"][TIME] == added
