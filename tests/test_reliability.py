"""Reliability tests: cloud outages, stale data and visible write failures (A8, A10)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch import services
from custom_components.bosch.climate import RestBoschThermostat
from custom_components.bosch.const import COORDINATOR, GATEWAY, STALE_AFTER
from custom_components.bosch.exceptions import PointTTransientError
from custom_components.bosch.number import (
    RestDhwNumber,
    RestHeatingCircuitNumber,
    RestSystemNumber,
    RestZoneNumber,
)
from custom_components.bosch.rest_dhw_circuit import RestDhwCircuit
from custom_components.bosch.rest_gateway_wrapper import RestGatewayWrapper
from custom_components.bosch.rest_heating_circuit import RestHeatingCircuit
from custom_components.bosch.rest_zone import RestZone
from custom_components.bosch.select import RestHeatingCircuitSelect, RestSystemSelect
from custom_components.bosch.sensor.dhw_sensor import RestDhwSensor
from custom_components.bosch.sensor.heating_circuit_sensor import RestHeatingCircuitSensor
from custom_components.bosch.sensor.system_sensor import RestSystemSensor
from custom_components.bosch.sensor.zone_sensor import RestZoneSensor
from custom_components.bosch.switch import RestSystemSwitch, RestZoneSwitch

ZONE_TEMP = "/zones/zn1/temperatureActual"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"


class FakeClock:
    """Injectable monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _bulk_entry(path: str, value=1.0) -> dict:
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": {"id": path, "value": value}},
    }


def _make_wrapper(available_paths: set[str] | None = None, *, value=1.0):
    """Wrapper whose bulk endpoint answers only for `available_paths`."""
    client = MagicMock()
    client.device_id = "123456789"
    state = {"available": set(available_paths or ()), "value": value}

    async def _post_bulk(paths):
        return [
            {
                "gatewayId": "123456789",
                "resourcePaths": [
                    _bulk_entry(path, state["value"])
                    for path in paths
                    if path in state["available"]
                ],
            }
        ]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    client.set_resource = AsyncMock(return_value=True)
    entry = MagicMock()
    entry.data = {"device_id": "123456789", "uuid": "uuid-1"}
    hass = MagicMock()
    wrapper = RestGatewayWrapper(client=client, entry=entry, hass=hass)
    clock = FakeClock()
    wrapper._clock = clock
    return wrapper, client, state, clock


def _coordinator(success: bool = True):
    coordinator = MagicMock()
    coordinator.last_update_success = success
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


# ---------------------------------------------------------------------------
# A8: outage detection and per-path freshness
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_outage_raises_update_failed():
    """Every bulk group failing is a failed update, not a silent success."""
    wrapper, client, _, _ = _make_wrapper()
    client.post_bulk_resources = AsyncMock(side_effect=asyncio.TimeoutError())

    with pytest.raises(UpdateFailed):
        await wrapper.update()


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [[], [{"unexpected": True}], {"oops": 1}])
async def test_unexpected_response_structure_is_total_outage(response):
    """A response that yields no valid resource at all counts as total outage."""
    wrapper, client, _, _ = _make_wrapper()
    client.post_bulk_resources = AsyncMock(return_value=response)

    with pytest.raises(UpdateFailed):
        await wrapper.update()


@pytest.mark.asyncio
async def test_path_missing_from_response_counts_as_failed():
    """A requested path that is absent from the response is a failed path."""
    wrapper, _, _, _ = _make_wrapper({ZONE_TEMP})

    failed = await wrapper._update_bulk_cache()

    assert OUTDOOR in failed
    assert ZONE_TEMP not in failed
    assert wrapper.is_path_fresh(ZONE_TEMP)
    assert not wrapper.is_path_fresh(OUTDOOR)


@pytest.mark.asyncio
async def test_partial_outage_updates_good_paths_and_ages_out_missing_ones():
    """Good paths update; a path missing for longer than STALE_AFTER goes stale."""
    wrapper, _, state, clock = _make_wrapper({ZONE_TEMP, OUTDOOR}, value=20.0)
    await wrapper.update()
    assert wrapper.is_path_fresh(OUTDOOR)

    # Outdoor sensor drops out of the answers; zone temperature keeps updating.
    state["available"] = {ZONE_TEMP}
    state["value"] = 21.0
    clock.advance(STALE_AFTER.total_seconds() - 1)
    await wrapper.update()
    assert wrapper.get_cached_resource(ZONE_TEMP)["value"] == 21.0
    assert wrapper.is_path_fresh(OUTDOOR), "still within STALE_AFTER"

    clock.advance(2)
    await wrapper.update()
    assert wrapper.is_path_fresh(ZONE_TEMP)
    assert not wrapper.is_path_fresh(OUTDOOR)
    # The last valid value is kept for diagnostics only.
    assert wrapper.get_cached_resource(OUTDOOR)["value"] == 20.0

    # Recovery.
    state["available"] = {ZONE_TEMP, OUTDOOR}
    await wrapper.update()
    assert wrapper.is_path_fresh(OUTDOOR)
    assert wrapper.get_cached_resource(OUTDOOR)["value"] == 21.0


@pytest.mark.asyncio
async def test_optimistic_write_does_not_count_as_received():
    """set_resource_value updates the cache but not the freshness timestamp."""
    wrapper, _, _, _ = _make_wrapper({ZONE_TEMP})
    await wrapper.update()

    await wrapper.set_resource_value(OUTDOOR, 5.0)

    assert wrapper.get_cached_resource(OUTDOOR)["value"] == 5.0
    assert not wrapper.is_path_fresh(OUTDOOR)


@pytest.mark.asyncio
async def test_transient_token_error_aborts_cycle_without_reauth():
    """A transient refresh failure must not be retried per group or become reauth."""
    wrapper, client, _, _ = _make_wrapper()
    client.post_bulk_resources = AsyncMock(
        side_effect=PointTTransientError("Token refresh failed with HTTP 503", status=503)
    )

    with pytest.raises(PointTTransientError):
        await wrapper.update()
    assert client.post_bulk_resources.await_count == 1


def _system_sensor(wrapper, coordinator):
    return RestSystemSensor(
        coordinator,
        hass=MagicMock(),
        uuid="uuid-1",
        gateway=wrapper,
        sensor_type="outdoor_temperature",
        name_suffix="Outdoor Temperature",
        icon="mdi:thermometer",
    )


AWAY_TEMP = "/system/awayMode/temperature"
PIR = "/gateway/pirSensitivity"


def _cache_entities(wrapper, coordinator):
    """System entities whose value is only kept in a cache refresh."""
    common = {"coordinator": coordinator, "hass": MagicMock(), "uuid": "uuid-1", "gateway": wrapper}
    return {
        OUTDOOR: (_system_sensor(wrapper, coordinator), "native_value"),
        AWAY_TEMP: (
            RestSystemNumber(
                number_type="away_temperature", name_suffix="Away", icon="mdi:x",
                min_value=0.0, max_value=100.0, step=0.5, unit=None, **common,
            ),
            "native_value",
        ),
        PIR: (
            RestSystemSelect(
                select_type="pir_sensitivity", name_suffix="PIR", icon="mdi:x",
                options=["low", "medium", "high"], **common,
            ),
            "current_option",
        ),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "first", "second"),
    [(OUTDOOR, 12.0, 13.5), (AWAY_TEMP, 15.0, 17.5), (PIR, "high", "medium")],
)
async def test_entity_takes_polled_value_when_added(path, first, second):
    """Entities added after the first refresh show its data, not unknown.

    The add hook registers the coordinator listener, fills the value without
    writing state (Home Assistant writes the first state), and later updates
    arrive through the listener.
    """
    wrapper, _, state, _ = _make_wrapper({path}, value=first)
    await wrapper.update()
    coordinator = _coordinator()
    entity, attr = _cache_entities(wrapper, coordinator)[path]
    entity.async_write_ha_state = MagicMock()
    assert getattr(entity, attr) is None

    await entity.async_added_to_hass()
    assert getattr(entity, attr) == first
    assert entity.available is True
    entity.async_write_ha_state.assert_not_called()
    coordinator.async_add_listener.assert_called_once()

    state["value"] = second
    await wrapper.update()
    listener = coordinator.async_add_listener.call_args.args[0]
    listener()
    assert getattr(entity, attr) == second
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_entity_without_polled_value_stays_unavailable_when_added():
    """A partial first poll without the entity's path leaves it unavailable."""
    wrapper, _, _, _ = _make_wrapper({ZONE_TEMP}, value=12.0)
    await wrapper.update()
    for entity, attr in _cache_entities(wrapper, _coordinator()).values():
        entity.async_write_ha_state = MagicMock()
        await entity.async_added_to_hass()
        assert getattr(entity, attr) is None
        assert entity.available is False


@pytest.mark.asyncio
async def test_entity_skips_cache_after_failed_refresh():
    """No cache value is taken while the coordinator reports a failure."""
    wrapper, _, _, _ = _make_wrapper({OUTDOOR}, value=12.0)
    await wrapper.update()
    sensor = _system_sensor(wrapper, _coordinator(success=False))
    sensor.async_write_ha_state = MagicMock()
    await sensor.async_added_to_hass()
    assert sensor.native_value is None


@pytest.mark.asyncio
async def test_entity_availability_follows_source_path_freshness():
    """Entities go unavailable when their source path is stale and recover after."""
    wrapper, _, state, clock = _make_wrapper({ZONE_TEMP, OUTDOOR})
    coordinator = _coordinator()
    sensor = _system_sensor(wrapper, coordinator)

    assert sensor.available is False, "never received -> unavailable"

    await wrapper.update()
    assert sensor.available is True

    state["available"] = {ZONE_TEMP}
    clock.advance(STALE_AFTER.total_seconds() + 1)
    await wrapper.update()
    assert sensor.available is False

    state["available"] = {ZONE_TEMP, OUTDOOR}
    await wrapper.update()
    assert sensor.available is True

    coordinator.last_update_success = False
    assert sensor.available is False


@pytest.mark.asyncio
async def test_climate_availability_uses_temperature_actual():
    """Climate stays available while temperatureActual is fresh."""
    wrapper, _, state, clock = _make_wrapper({ZONE_TEMP})
    zone = RestZone(client=wrapper.client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    coordinator = _coordinator()
    climate = RestBoschThermostat(coordinator, MagicMock(), "uuid-1", zone, wrapper)

    await wrapper.update()
    assert climate.available is True

    state["available"] = set()
    clock.advance(STALE_AFTER.total_seconds() + 1)
    with pytest.raises(UpdateFailed):
        await wrapper.update()
    assert climate.available is False


def _hc_and_dhw(wrapper):
    hc = RestHeatingCircuit(client=wrapper.client, hc_id="hc1", device_id="123456789", gateway_wrapper=wrapper)
    dhw = RestDhwCircuit(client=wrapper.client, dhw_id="dhw1", device_id="123456789", gateway_wrapper=wrapper)
    zone = RestZone(client=wrapper.client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    return zone, hc, dhw


def _all_entities(wrapper, coordinator):
    zone, hc, dhw = _hc_and_dhw(wrapper)
    hass = MagicMock()
    common = {"coordinator": coordinator, "hass": hass, "uuid": "uuid-1", "gateway": wrapper}
    number_args = {"icon": "mdi:x", "min_value": 0.0, "max_value": 100.0, "step": 1.0, "unit": None}
    return {
        "/zones/zn1/actualValvePosition": RestZoneSensor(
            coordinator, hass=hass, uuid="uuid-1", zone=zone, gateway=wrapper,
            sensor_type="valve_position", name_suffix="Valve Position", icon="mdi:valve",
        ),
        "/heatingCircuits/hc1/supplyTemperatureSetpoint": RestHeatingCircuitSensor(
            coordinator, hass=hass, uuid="uuid-1", hc=hc, gateway=wrapper,
            sensor_type="supply_temp_setpoint", name_suffix="Supply", icon="mdi:x",
        ),
        "/dhwCircuits/dhw1/actualTemp": RestDhwSensor(
            coordinator, hass=hass, uuid="uuid-1", dhw=dhw, gateway=wrapper,
            sensor_type="actual_temp", name_suffix="Actual", icon="mdi:x",
        ),
        "/zones/zn1/manualTemperatureHeating": RestZoneNumber(
            zone=zone, number_type="manual_temp_heating", name_suffix="Manual", **common, **number_args,
        ),
        "/heatingCircuits/hc1/heatCurveMax": RestHeatingCircuitNumber(
            hc=hc, number_type="heat_curve_max", name_suffix="Curve", **common, **number_args,
        ),
        "/dhwCircuits/dhw1/extraDhwDuration": RestDhwNumber(
            dhw=dhw, number_type="extra_dhw_duration", name_suffix="Extra", **common, **number_args,
        ),
        "/system/awayMode/temperature": RestSystemNumber(
            number_type="away_temperature", name_suffix="Away", **common, **number_args,
        ),
        "/heatingCircuits/hc1/control": RestHeatingCircuitSelect(
            hc=hc, select_type="control", name_suffix="Control", icon="mdi:x",
            options=["weather", "room", "outdoor"], **common,
        ),
        "/gateway/pirSensitivity": RestSystemSelect(
            select_type="pir_sensitivity", name_suffix="PIR", icon="mdi:x",
            options=["low", "medium", "high"], **common,
        ),
        "/system/awayMode/enabled": RestSystemSwitch(
            switch_type="away_mode", name_suffix="Away", icon="mdi:x", **common,
        ),
        "/zones/zn1/openWindowDetection/enabled": RestZoneSwitch(
            zone=zone, switch_type="window_detection", name_suffix="Window", icon="mdi:x", **common,
        ),
    }


@pytest.mark.asyncio
async def test_every_platform_maps_entities_to_their_source_path():
    """Each entity is available exactly when its own source path is fresh."""
    wrapper, _, state, _ = _make_wrapper()
    entities = _all_entities(wrapper, _coordinator())

    for path, entity in entities.items():
        state["available"] = {path}
        wrapper._last_valid.clear()
        wrapper._group_last_success.clear()  # re-poll slow groups each round
        await wrapper.update()
        for other_path, other in entities.items():
            assert other.available is (other_path == path), (path, other_path)


# ---------------------------------------------------------------------------
# A10: write failures are visible and do not change confirmed state
# ---------------------------------------------------------------------------


def _http_error(status: int) -> aiohttp.ClientResponseError:
    return aiohttp.ClientResponseError(
        request_info=MagicMock(), history=(), status=status, message="Bad Request"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        _http_error(400),
        asyncio.TimeoutError(),
        aiohttp.ClientConnectionError("reset"),
        PointTTransientError("Token refresh failed with HTTP 503", status=503),
    ],
)
async def test_gateway_write_failure_raises_home_assistant_error(error):
    """Rejected PUTs raise HomeAssistantError naming path and reason; cache unchanged."""
    wrapper, client, _, _ = _make_wrapper({"/system/awayMode/temperature"}, value=17.0)
    await wrapper.update()
    client.set_resource = AsyncMock(side_effect=error)

    with pytest.raises(HomeAssistantError, match="/system/awayMode/temperature"):
        await wrapper.set_resource_value("/system/awayMode/temperature", 12.0)

    assert wrapper.get_cached_resource("/system/awayMode/temperature")["value"] == 17.0


@pytest.mark.asyncio
async def test_gateway_write_auth_failure_starts_reauth():
    """A rejected token during a write is reported and starts reauth."""
    wrapper, client, _, _ = _make_wrapper()
    client.set_resource = AsyncMock(side_effect=ConfigEntryAuthFailed("rejected"))

    with pytest.raises(HomeAssistantError) as exc_info:
        await wrapper.set_resource_value("/system/awayMode/enabled", "true")

    assert not isinstance(exc_info.value, ConfigEntryAuthFailed)
    wrapper.entry.async_start_reauth.assert_called_once_with(wrapper.hass)


@pytest.mark.asyncio
async def test_gateway_write_returning_false_raises():
    """A falsy client result is a failed write."""
    wrapper, client, _, _ = _make_wrapper()
    client.set_resource = AsyncMock(return_value=False)

    with pytest.raises(HomeAssistantError):
        await wrapper.set_resource_value("/system/awayMode/enabled", "true")


async def _seed(wrapper, paths_values: dict):
    """Fill the wrapper cache via a successful poll."""
    client = wrapper.client

    async def _post_bulk(paths):
        return [
            {
                "gatewayId": "123456789",
                "resourcePaths": [
                    _bulk_entry(path, paths_values[path]) for path in paths if path in paths_values
                ],
            }
        ]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    await wrapper.update()


@pytest.mark.asyncio
async def test_climate_rejected_put_raises_and_keeps_target():
    """Climate set_temperature surfaces the failure and keeps the confirmed setpoint."""
    wrapper, client, _, _ = _make_wrapper()
    zone = RestZone(client=client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    await _seed(
        wrapper,
        {
            ZONE_TEMP: 19.0,
            "/zones/zn1/temperatureHeatingSetpoint": 21.5,
            "/zones/zn1/userMode": "manual",
        },
    )
    await zone.update()
    coordinator = _coordinator()
    climate = RestBoschThermostat(coordinator, MagicMock(), "uuid-1", zone, wrapper)
    client.get_resource = AsyncMock(return_value={"value": "manual"})
    client.set_resource = AsyncMock(side_effect=_http_error(400))

    with pytest.raises(HomeAssistantError):
        await climate.async_set_temperature(temperature=23.0)

    assert zone.target_temperature == 21.5
    assert climate._target() == 21.5
    assert wrapper.get_cached_resource("/zones/zn1/temperatureHeatingSetpoint")["value"] == 21.5
    coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_climate_rejected_mode_put_raises_and_keeps_mode():
    """Climate set_hvac_mode surfaces the failure and keeps the confirmed mode."""
    wrapper, client, _, _ = _make_wrapper()
    zone = RestZone(client=client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    await _seed(wrapper, {ZONE_TEMP: 19.0, "/zones/zn1/userMode": "manual"})
    await zone.update()
    climate = RestBoschThermostat(_coordinator(), MagicMock(), "uuid-1", zone, wrapper)
    client.set_resource = AsyncMock(side_effect=asyncio.TimeoutError())

    with pytest.raises(HomeAssistantError):
        await climate.async_set_hvac_mode("auto")

    assert zone.hvac_mode == "heat"


@pytest.mark.asyncio
async def test_climate_invalid_input_raises_service_validation_error():
    """Out-of-range temperatures and unknown modes are validation errors."""
    wrapper, client, _, _ = _make_wrapper()
    zone = RestZone(client=client, zone_id="zn1", device_id="123456789", gateway_wrapper=wrapper)
    climate = RestBoschThermostat(_coordinator(), MagicMock(), "uuid-1", zone, wrapper)

    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=45.0)
    with pytest.raises(ServiceValidationError):
        await climate.async_set_hvac_mode("cool")
    client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
async def test_number_rejected_put_raises_and_keeps_value():
    """Every number type surfaces a rejected PUT and keeps its confirmed value."""
    wrapper, client, _, _ = _make_wrapper()
    values = {
        "/zones/zn1/manualTemperatureHeating": 20.0,
        "/heatingCircuits/hc1/heatCurveMax": 42.0,
        "/dhwCircuits/dhw1/extraDhwDuration": 30.0,
        "/system/awayMode/temperature": 17.0,
    }
    await _seed(wrapper, {ZONE_TEMP: 19.0, **values})
    entities = _all_entities(wrapper, _coordinator())
    for obj in {e._bosch_object for e in entities.values()} - {wrapper}:
        await obj.update()
    client.set_resource = AsyncMock(side_effect=_http_error(400))

    for path, confirmed in values.items():
        number = entities[path]
        number._handle_coordinator_update = MagicMock()
        if isinstance(number, RestSystemNumber):
            number._value = confirmed
        with pytest.raises(HomeAssistantError, match=path):
            await number.async_set_native_value(confirmed + 1)
        assert number.native_value == confirmed, path
        assert wrapper.get_cached_resource(path)["value"] == confirmed, path


@pytest.mark.asyncio
async def test_number_out_of_range_raises_service_validation_error():
    """Values outside min/max are rejected before any PUT."""
    wrapper, client, _, _ = _make_wrapper()
    entities = _all_entities(wrapper, _coordinator())

    with pytest.raises(ServiceValidationError):
        await entities["/system/awayMode/temperature"].async_set_native_value(101.0)
    with pytest.raises(ServiceValidationError):
        await entities["/heatingCircuits/hc1/heatCurveMax"].async_set_native_value(-1.0)
    client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
async def test_select_rejected_put_raises_and_keeps_option():
    """Selects surface a rejected PUT and keep the confirmed option."""
    wrapper, client, _, _ = _make_wrapper()
    await _seed(
        wrapper,
        {ZONE_TEMP: 19.0, "/heatingCircuits/hc1/control": "weather", "/gateway/pirSensitivity": "low"},
    )
    entities = _all_entities(wrapper, _coordinator())
    hc_select = entities["/heatingCircuits/hc1/control"]
    await hc_select._hc.update()
    system_select = entities["/gateway/pirSensitivity"]
    system_select._value = "low"
    client.set_resource = AsyncMock(side_effect=_http_error(400))

    with pytest.raises(HomeAssistantError):
        await hc_select.async_select_option("room")
    assert hc_select.current_option == "weather"

    with pytest.raises(HomeAssistantError):
        await system_select.async_select_option("high")
    assert system_select.current_option == "low"


@pytest.mark.asyncio
async def test_select_invalid_option_raises_service_validation_error():
    """Unknown options are validation errors and never written."""
    wrapper, client, _, _ = _make_wrapper()
    entities = _all_entities(wrapper, _coordinator())

    with pytest.raises(ServiceValidationError):
        await entities["/heatingCircuits/hc1/control"].async_select_option("turbo")
    with pytest.raises(ServiceValidationError):
        await entities["/gateway/pirSensitivity"].async_select_option("max")
    client.set_resource.assert_not_awaited()


@pytest.mark.asyncio
async def test_switch_rejected_put_raises_and_keeps_state():
    """Switches surface a rejected PUT and keep the confirmed state."""
    wrapper, client, _, _ = _make_wrapper()
    await _seed(
        wrapper,
        {
            ZONE_TEMP: 19.0,
            "/system/awayMode/enabled": "false",
            "/zones/zn1/openWindowDetection/enabled": "off",
        },
    )
    entities = _all_entities(wrapper, _coordinator())
    system_switch = entities["/system/awayMode/enabled"]
    zone_switch = entities["/zones/zn1/openWindowDetection/enabled"]
    await zone_switch._zone.update()
    zone_switch._state = zone_switch._zone.window_detection_enabled
    client.set_resource = AsyncMock(side_effect=_http_error(500))

    with pytest.raises(HomeAssistantError):
        await system_switch.async_turn_on()
    assert system_switch.is_on is False

    with pytest.raises(HomeAssistantError):
        await zone_switch.async_turn_on()
    assert zone_switch.is_on is False


@pytest.mark.asyncio
async def test_successful_write_still_requests_refresh():
    """The happy path keeps working: PUT, optimistic state, coordinator refresh."""
    wrapper, client, _, _ = _make_wrapper()
    coordinator = _coordinator()
    entities = _all_entities(wrapper, coordinator)
    switch = entities["/system/awayMode/enabled"]
    switch.async_write_ha_state = MagicMock()

    await switch.async_turn_on()

    client.set_resource.assert_awaited_once_with("/system/awayMode/enabled", "true")
    assert switch.is_on is True
    coordinator.async_request_refresh.assert_awaited()


@pytest.mark.asyncio
async def test_put_service_raises_on_failed_write():
    """send_custom_put_* must fail visibly instead of returning silently."""
    wrapper, client, _, _ = _make_wrapper()
    client.set_resource = AsyncMock(side_effect=_http_error(400))
    coordinator = _coordinator()
    registered = {}
    hass = SimpleNamespace(
        services=SimpleNamespace(
            has_service=lambda domain, name: False,
            async_register=lambda domain, name, handler, *args, **kwargs: registered.__setitem__(name, handler),
        )
    )
    services.async_register_services(hass, None)
    original = services._resolve_entry_contexts
    services._resolve_entry_contexts = lambda hass, device_ids, **kwargs: [
        {GATEWAY: wrapper, COORDINATOR: coordinator}
    ]
    try:
        call = SimpleNamespace(data={"device_id": ["dev"], "path": "/system/awayMode/temperature", "value": 12.0})
        with pytest.raises(HomeAssistantError, match="/system/awayMode/temperature"):
            await registered["send_custom_put_float"](call)

        services._resolve_entry_contexts = lambda hass, device_ids, **kwargs: []
        with pytest.raises(ServiceValidationError):
            await registered["send_custom_put_float"](call)
    finally:
        services._resolve_entry_contexts = original
    coordinator.async_request_refresh.assert_not_awaited()


# ---------------------------------------------------------------------------
# Review round 1 – M1: only usable values count as received
# ---------------------------------------------------------------------------


def _status_entry(path: str, payload) -> dict:
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": payload},
    }


async def _initialized_wrapper(answer):
    """Wrapper with real zone/HC/DHW models; `answer(path)` -> payload or None (omitted)."""
    wrapper, client, _, clock = _make_wrapper()
    client.get_device_info = AsyncMock(
        return_value={"uuid": "uuid-1", "firmware": "1.0", "product_id": "x"}
    )

    async def _post_bulk(paths):
        entries = []
        for path in paths:
            payload = answer(path)
            if payload is not None:
                entries.append(_status_entry(path, payload))
        return [{"gatewayId": "123456789", "resourcePaths": entries}]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    assert await wrapper.initialize() is True
    return wrapper, client, clock


HC_SUPPLY = "/heatingCircuits/hc1/supplyTemperatureSetpoint"
VALVE = "/zones/zn1/actualValvePosition"


@pytest.mark.asyncio
async def test_only_empty_payloads_is_update_failed():
    """Status 200 with empty payloads everywhere is not data: UpdateFailed."""
    wrapper, _, _ = await _initialized_wrapper(lambda path: {})

    with pytest.raises(UpdateFailed):
        await wrapper.update()
    assert not wrapper.is_path_fresh(HC_SUPPLY)


@pytest.mark.asyncio
async def test_empty_payload_does_not_refresh_an_old_value():
    """An empty payload after the window must not make the old 29 °C fresh again."""
    state = {"payload": {"id": HC_SUPPLY, "value": 29.0}}

    def answer(path):
        if path == HC_SUPPLY:
            return state["payload"]
        if path == ZONE_TEMP:
            return {"id": path, "value": 19.0}
        return None

    wrapper, _, clock = await _initialized_wrapper(answer)
    await wrapper.update()
    hc = wrapper.rest_heating_circuits[0]
    assert hc.supply_temp_setpoint == 29.0

    state["payload"] = {}
    clock.advance(10_000)
    await wrapper.update()

    assert not wrapper.is_path_fresh(HC_SUPPLY)
    assert wrapper.is_path_fresh(ZONE_TEMP)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", [None, "", "abc", "nan", float("inf"), {"x": 1}])
async def test_broken_zone_value_does_not_block_good_circuit_value(bad_value):
    """Defective zone leaf + good HC leaf: HC updates, zone timestamp stays, zone ages out."""
    state = {"zone": {"id": ZONE_TEMP, "value": 19.0}, "hc": 29.0}

    def answer(path):
        if path == ZONE_TEMP:
            return state["zone"]
        if path == HC_SUPPLY:
            return {"id": path, "value": state["hc"]}
        return None

    wrapper, _, clock = await _initialized_wrapper(answer)
    await wrapper.update()
    zone = wrapper.zones[0]
    hc = wrapper.rest_heating_circuits[0]
    zone_received = wrapper._last_valid[ZONE_TEMP]

    state["zone"] = {"id": ZONE_TEMP, "value": bad_value}
    state["hc"] = 31.0
    clock.advance(30)
    await wrapper.update()

    assert hc.supply_temp_setpoint == 31.0
    assert wrapper._last_valid[ZONE_TEMP] == zone_received
    assert zone.current_temp == 19.0
    assert wrapper.is_path_fresh(ZONE_TEMP)

    clock.advance(STALE_AFTER.total_seconds())
    await wrapper.update()
    assert not wrapper.is_path_fresh(ZONE_TEMP)
    assert wrapper.is_path_fresh(HC_SUPPLY)


@pytest.mark.asyncio
@pytest.mark.parametrize("zero", [0, 0.0, "0"])
async def test_legitimate_zero_is_accepted(zero):
    """0 % valve opening is a real measurement, not a missing value."""
    def answer(path):
        if path == VALVE:
            return {"id": path, "value": zero}
        return None

    wrapper, _, _ = await _initialized_wrapper(answer)
    await wrapper.update()

    assert wrapper.is_path_fresh(VALVE)
    assert wrapper.zones[0].valve_position == 0.0


@pytest.mark.asyncio
async def test_models_survive_unparseable_cached_values():
    """A single unparseable field must not skip the remaining fields of a model."""
    wrapper, _, _ = await _initialized_wrapper(lambda path: None)
    hc = wrapper.rest_heating_circuits[0]
    # Bypass wrapper validation to exercise the model's per-field parsing.
    wrapper._resource_cache["/heatingCircuits/hc1/heatCurveMax"] = {"value": "broken"}
    wrapper._resource_cache["/heatingCircuits/hc1/boostRemainingTime"] = {"value": 5}

    await hc.update()

    assert hc.heat_curve_max is None
    assert hc.boost_remaining_time == 5.0


# ---------------------------------------------------------------------------
# Review round 1 – M2: a poll with nothing requested is not a success
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fully_blacklisted_paths_fail_every_poll():
    """All paths 403 -> first poll fails, and so does the next one (nothing requested)."""
    wrapper, client, _, _ = _make_wrapper()

    async def _forbidden(paths):
        return [
            {
                "gatewayId": "123456789",
                "resourcePaths": [
                    {"resourcePath": p, "serverStatus": 403, "gatewayResponse": None}
                    for p in paths
                ],
            }
        ]

    client.post_bulk_resources = AsyncMock(side_effect=_forbidden)

    with pytest.raises(UpdateFailed):
        await wrapper.update()
    calls_after_first = client.post_bulk_resources.await_count
    with pytest.raises(UpdateFailed):
        await wrapper.update()
    assert client.post_bulk_resources.await_count == calls_after_first


@pytest.mark.asyncio
async def test_client_without_bulk_support_is_update_failed():
    """A client without bulk capability cannot produce a successful poll."""
    wrapper, _, _, _ = _make_wrapper()
    wrapper.client = SimpleNamespace(device_id="123456789")

    with pytest.raises(UpdateFailed):
        await wrapper.update()


# ---------------------------------------------------------------------------
# Review round 1 – Should A8: real models + real DataUpdateCoordinator
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status: int, body) -> None:
        self.status = status
        self._body = body
        self.headers = {}
        self.request_info = MagicMock()
        self.history = ()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def json(self, **kwargs):
        return self._body

    async def text(self):
        return ""

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                self.request_info, self.history, status=self.status, message="error"
            )


class _FakeTransport:
    """aiohttp-session stand-in serving PointT bulk answers from a dict."""

    def __init__(self) -> None:
        self.values: dict[str, object] = {}
        self.down = False
        self.bulk_calls = 0

    def get(self, url, headers=None, timeout=None):
        leaf = url.rsplit("/resource", 1)[-1]
        values = {"/gateway/uuid": "uuid-1", "/gateway/versionFirmware": "05.04"}
        if leaf in values:
            return _FakeResponse(200, {"id": leaf, "value": values[leaf]})
        return _FakeResponse(404, None)

    def post(self, url, headers=None, json=None, timeout=None, data=None):
        self.bulk_calls += 1
        if self.down:
            raise aiohttp.ClientConnectionError("cloud down")
        paths = json[0]["resourcePaths"]
        entries = [
            _status_entry(path, {"id": path, "value": self.values[path]})
            for path in paths
            if path in self.values
        ]
        return _FakeResponse(200, [{"gatewayId": "123456789", "resourcePaths": entries}])


@pytest.mark.asyncio
async def test_end_to_end_with_real_coordinator_models_and_client():
    """First failure, success, partial failure, staleness and recovery through HA's coordinator."""
    import logging

    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import ConfigEntryNotReady
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from custom_components.bosch import async_update_gateway
    from custom_components.bosch.pointt_rest_client import PointTRestClient

    hass = HomeAssistant("/tmp")  # never started; only provides the loop/helpers
    transport = _FakeTransport()
    client = PointTRestClient(
        session=transport, device_id="123456789", access_token="a", refresh_token="r"
    )
    entry = MagicMock()
    entry.data = {"device_id": "123456789", "uuid": "uuid-1"}
    entry.state = ConfigEntryState.SETUP_IN_PROGRESS
    wrapper = RestGatewayWrapper(client=client, entry=entry, hass=hass)
    clock = FakeClock()
    wrapper._clock = clock
    assert await wrapper.initialize() is True

    coordinator = DataUpdateCoordinator(
        hass,
        logging.getLogger(__name__),
        config_entry=entry,
        name="test",
        update_method=lambda: async_update_gateway(wrapper),
        update_interval=None,
    )
    zone = wrapper.zones[0]
    hc = wrapper.rest_heating_circuits[0]
    climate = RestBoschThermostat(coordinator, hass, "uuid-1", zone, wrapper)
    supply = RestHeatingCircuitSensor(
        coordinator, hass=hass, uuid="uuid-1", hc=hc, gateway=wrapper,
        sensor_type="supply_temp_setpoint", name_suffix="Supply", icon="mdi:x",
    )
    valve = RestZoneSensor(
        coordinator, hass=hass, uuid="uuid-1", zone=zone, gateway=wrapper,
        sensor_type="valve_position", name_suffix="Valve", icon="mdi:valve",
    )
    for entity in (climate, supply, valve):
        entity.async_write_ha_state = MagicMock()
        coordinator.async_add_listener(entity._handle_coordinator_update)

    # 1) First refresh during a total outage -> ConfigEntryNotReady, all unavailable.
    transport.down = True
    with pytest.raises(ConfigEntryNotReady):
        await coordinator.async_config_entry_first_refresh()
    assert coordinator.last_update_success is False
    assert not any(e.available for e in (climate, supply, valve))

    # 2) Cloud back -> values and availability.
    transport.down = False
    transport.values = {ZONE_TEMP: 19.5, HC_SUPPLY: 29.0, VALVE: 0}
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert climate.available and climate._current() == 19.5
    assert supply.available and supply.native_value == 29.0
    assert valve.available and valve.native_value == 0.0

    # 3) Partial failure: zone value broken, HC value changes.
    transport.values = {ZONE_TEMP: None, HC_SUPPLY: 31.0, VALVE: 0}
    clock.advance(60)
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert supply.native_value == 31.0
    assert climate.available and climate._current() == 19.5

    clock.advance(STALE_AFTER.total_seconds())
    await coordinator.async_refresh()
    assert climate.available is False
    assert supply.available is True and valve.available is True

    # 4) Total outage after success -> everything unavailable.
    transport.down = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert not any(e.available for e in (climate, supply, valve))

    # 5) Recovery.
    transport.down = False
    transport.values = {ZONE_TEMP: 20.0, HC_SUPPLY: 31.0, VALVE: 12}
    await coordinator.async_refresh()
    assert all(e.available for e in (climate, supply, valve))
    assert climate._current() == 20.0
    assert valve.native_value == 12.0
    await coordinator.async_shutdown()


# ---------------------------------------------------------------------------
# Review round 1 – Should A10: mixed PUT targets
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_put_service_with_unloaded_target_writes_nothing():
    """A valid plus an unloaded/unknown device -> visible error and zero PUTs."""
    wrapper, client, _, _ = _make_wrapper()
    coordinator = _coordinator()
    devices = {
        "dev-loaded": SimpleNamespace(config_entries={"entry-loaded"}),
        "dev-unloaded": SimpleNamespace(config_entries={"entry-unloaded"}),
    }
    entries = {
        "entry-loaded": SimpleNamespace(entry_id="entry-loaded", domain="bosch"),
        "entry-unloaded": SimpleNamespace(entry_id="entry-unloaded", domain="bosch"),
    }
    registered = {}
    hass = SimpleNamespace(
        data={"bosch": {"uuid-1": {"entry_id": "entry-loaded", GATEWAY: wrapper, COORDINATOR: coordinator}}},
        config_entries=SimpleNamespace(async_get_entry=entries.get),
        services=SimpleNamespace(
            has_service=lambda domain, name: False,
            async_register=lambda domain, name, handler, *args, **kwargs: registered.__setitem__(name, handler),
        ),
    )
    original_dr = services.dr
    services.dr = SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_get=devices.get))
    try:
        services.async_register_services(hass, None)
        for targets in (["dev-loaded", "dev-unloaded"], ["dev-loaded", "dev-missing"]):
            call = SimpleNamespace(
                data={"device_id": targets, "path": "/system/awayMode/temperature", "value": 12.0}
            )
            with pytest.raises(ServiceValidationError):
                await registered["send_custom_put_float"](call)

        call = SimpleNamespace(
            data={"device_id": ["dev-loaded"], "path": "/system/awayMode/temperature", "value": 12.0}
        )
        await registered["send_custom_put_float"](call)
    finally:
        services.dr = original_dr

    client.set_resource.assert_awaited_once_with("/system/awayMode/temperature", 12.0)


# ---------------------------------------------------------------------------
# Review round 2 – F1: invalid zone modes never become "heat"
# ---------------------------------------------------------------------------

USER_MODE = "/zones/zn1/userMode"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_mode", [False, True, 0, 1, "turbo", "", 2.5])
async def test_invalid_user_mode_keeps_confirmed_mode(bad_mode):
    """Last confirmed mode 'off' + invalid follow-up value: still 'off', path not refreshed."""
    state = {"mode": "off", "temp": 19.0}

    def answer(path):
        if path == USER_MODE:
            return {"id": path, "value": state["mode"]}
        if path == ZONE_TEMP:
            return {"id": path, "value": state["temp"]}
        return None

    wrapper, _, clock = await _initialized_wrapper(answer)
    await wrapper.update()
    zone = wrapper.zones[0]
    climate = RestBoschThermostat(_coordinator(), MagicMock(), "uuid-1", zone, wrapper)
    climate.async_write_ha_state = MagicMock()
    assert zone.hvac_mode == "off"
    mode_received = wrapper._last_valid[USER_MODE]

    state["mode"] = bad_mode
    state["temp"] = 19.5
    clock.advance(60)
    await wrapper.update()
    climate._handle_coordinator_update()

    assert zone.hvac_mode == "off"
    assert climate.hvac_mode == "off"
    assert wrapper._last_valid[USER_MODE] == mode_received
    assert wrapper.get_cached_resource(USER_MODE)["value"] == "off"
    # Climate availability still follows the (fresh) temperature main path.
    assert climate.available is True
    assert climate._current() == 19.5


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("manual", "heat"), ("Automatic", "auto"), ("off", "off"), ("turbo", None), (False, None), (None, None)],
)
def test_zone_mode_mapping_has_no_heat_fallback(raw, expected):
    zone = RestZone(client=MagicMock(), zone_id="zn1", device_id="1")
    assert zone._map_mode_to_ha(raw) == expected


# ---------------------------------------------------------------------------
# Review round 2 – F2: a defective group must not discard its neighbours
# ---------------------------------------------------------------------------


def _group_answer_wrapper(zone_group_answer):
    """Zone-core group answers `zone_group_answer(paths)`; HC group delivers 31 °C."""
    wrapper, client, _, clock = _make_wrapper()
    state = {"hc": 29.0, "zone_broken": False}

    async def _post_bulk(paths):
        if ZONE_TEMP in paths:
            if state["zone_broken"]:
                return zone_group_answer(paths)
            return [{"gatewayId": "123456789", "resourcePaths": [_status_entry(ZONE_TEMP, {"id": ZONE_TEMP, "value": 19.0})]}]
        if HC_SUPPLY in paths:
            return [{"gatewayId": "123456789", "resourcePaths": [_status_entry(HC_SUPPLY, {"id": HC_SUPPLY, "value": state["hc"]})]}]
        return [{"gatewayId": "123456789", "resourcePaths": []}]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    return wrapper, client, clock, state


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "broken_group",
    [
        lambda paths: [{"gatewayId": "123456789", "resourcePaths": None}],
        lambda paths: [{"gatewayId": "123456789", "resourcePaths": {"oops": 1}}],
        lambda paths: [{"gatewayId": "123456789", "resourcePaths": [None, 5, "x"]}],
        lambda paths: [None, "x", 3],
        lambda paths: [{"gatewayId": "123456789", "resourcePaths": [_status_entry(ZONE_TEMP, {"id": ZONE_TEMP, "value": 10**400})]}],
    ],
    ids=["resourcePaths-null", "resourcePaths-dict", "junk-entries", "junk-gateways", "int-overflow"],
)
async def test_defective_group_keeps_neighbour_groups(broken_group):
    """A defective zone group: HC still delivers 31 °C; zone keeps its old receive time."""
    wrapper, _, clock, state = _group_answer_wrapper(broken_group)
    await wrapper.update()
    zone_received = wrapper._last_valid[ZONE_TEMP]

    state["zone_broken"] = True
    state["hc"] = 31.0
    clock.advance(60)
    await wrapper.update()

    assert wrapper.get_cached_resource(HC_SUPPLY)["value"] == 31.0
    assert wrapper._last_valid[HC_SUPPLY] == clock.now
    assert wrapper._last_valid[ZONE_TEMP] == zone_received
    assert wrapper.get_cached_resource(ZONE_TEMP)["value"] == 19.0


@pytest.mark.asyncio
async def test_all_groups_defective_still_fails():
    """No valid hit at all (only defective groups) remains a failed poll."""
    wrapper, client, _, _ = _make_wrapper()
    client.post_bulk_resources = AsyncMock(
        return_value=[{"gatewayId": "123456789", "resourcePaths": None}]
    )

    with pytest.raises(UpdateFailed):
        await wrapper.update()


def test_overflowing_integer_is_unusable_not_an_exception():
    assert RestGatewayWrapper._is_usable_payload(ZONE_TEMP, {"value": 10**400}) is False
    assert RestGatewayWrapper._is_usable_payload(ZONE_TEMP, {"value": 10**5}) is True


class _NewHaDevice:
    """HA 2026.11 device: single config entry; the old set is deprecated."""

    def __init__(self, entry_id, composite_entries=None):
        self.config_entry_id = entry_id
        self._composite = composite_entries

    @property
    def is_composite_device(self):
        return self._composite is not None

    @property
    def config_entries(self):
        if self._composite is None:
            raise AssertionError("deprecated config_entries read for a regular device")
        return set(self._composite)


def test_device_config_entries_across_ha_versions():
    assert services._device_config_entry_ids(_NewHaDevice("entry-1")) == {"entry-1"}
    composite = _NewHaDevice("entry-1", composite_entries={"entry-1", "entry-2"})
    assert services._device_config_entry_ids(composite) == {"entry-1", "entry-2"}
    old_ha = SimpleNamespace(config_entries={"entry-1", "entry-3"})
    assert services._device_config_entry_ids(old_ha) == {"entry-1", "entry-3"}


@pytest.mark.parametrize(
    ("device", "resolves"),
    [
        (_NewHaDevice("entry-loaded"), True),
        (_NewHaDevice("entry-other"), False),
        (_NewHaDevice("entry-other", composite_entries={"entry-other", "entry-loaded"}), True),
    ],
)
def test_strict_target_resolution_with_new_ha_devices(device, resolves):
    entries = {
        "entry-loaded": SimpleNamespace(entry_id="entry-loaded", domain="bosch"),
        "entry-other": SimpleNamespace(entry_id="entry-other", domain="other"),
    }
    context = {"entry_id": "entry-loaded"}
    hass = SimpleNamespace(
        data={"bosch": {"uuid-1": context}},
        config_entries=SimpleNamespace(async_get_entry=entries.get),
    )
    original_dr = services.dr
    services.dr = SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_get={"dev": device}.get))
    try:
        if resolves:
            assert services._resolve_entry_contexts(hass, ["dev"], strict=True) == [context]
        else:
            with pytest.raises(ServiceValidationError):
                services._resolve_entry_contexts(hass, ["dev"], strict=True)
    finally:
        services.dr = original_dr


def test_redact_id_keeps_only_the_last_characters():
    from custom_components.bosch.const import redact_id

    assert redact_id("123456789") == "…789"
    assert redact_id("12") == "…"
    assert redact_id(None) == "…"


@pytest.mark.asyncio
async def test_bulk_failure_log_does_not_contain_the_gateway_id(caplog):
    """Logs are often shared for support; the full gateway ID stays out."""
    wrapper, client, _, _ = _make_wrapper({OUTDOOR})
    client.post_bulk_resources = AsyncMock(side_effect=aiohttp.ClientError("boom"))
    with pytest.raises(UpdateFailed):
        await wrapper.update()
    assert "Bulk fetch failed" in caplog.text
    assert "123456789" not in caplog.text


def test_logs_never_contain_registered_ids_or_gateway_urls(caplog):
    """Messages, exception texts and tracebacks of the integration are redacted."""
    import logging

    from multidict import CIMultiDict, CIMultiDictProxy
    from yarl import URL

    from custom_components.bosch import pointt_rest_client
    from custom_components.bosch import __init__ as integration_init  # noqa: F401
    from custom_components.bosch.const import get_logger, register_redaction

    register_redaction("987654321", "uuid-secret-1")
    url = URL("https://pointt-api.example/pointt-api/api/v1/gateways/555666777/resource/zones")
    err = aiohttp.ClientResponseError(
        aiohttp.RequestInfo(url, "GET", CIMultiDictProxy(CIMultiDict()), url),
        (),
        status=500,
        message="Server Error",
    )
    caplog.set_level(logging.DEBUG)
    pointt_rest_client._LOGGER.error("API error getting resource %s: %s", "/zones", err)
    logger = get_logger("custom_components.bosch.test_redaction")
    logger.warning("Bulk fetch failed for %s (%s)", "987654321", "uuid-secret-1")
    try:
        raise RuntimeError("gateway 987654321 failed")
    except RuntimeError:
        logger.exception("Unexpected error")

    text = caplog.text + "".join(r.exc_text or "" for r in caplog.records)
    for secret in ("555666777", "987654321", "uuid-secret-1"):
        assert secret not in text
    assert "…777" in text and "…321" in text
