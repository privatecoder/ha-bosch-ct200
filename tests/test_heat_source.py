"""Heat-source (boiler) data, binary sensors and per-group poll intervals."""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import re

import pytest

from custom_components.bosch import devices
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfTemperature, UnitOfTime
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch import binary_sensor as binary_sensor_platform
from custom_components.bosch import sensor as sensor_platform
from custom_components.bosch.binary_sensor import BoschHeatSourceBinarySensor
from custom_components.bosch.const import (
    COORDINATOR,
    DOMAIN,
    GATEWAY,
    SCAN_INTERVAL,
    SLOW_SCAN_INTERVAL,
    STALE_AFTER,
)
from custom_components.bosch.rest_gateway_wrapper import RestGatewayWrapper
from custom_components.bosch.rest_heat_source import STATUS_CODE_DESCRIPTIONS, RestHeatSource
from custom_components.bosch.sensor.heat_source_sensor import BoschHeatSourceSensor

UUID = "uuid-1"
SUPPLY = "/heatSources/actualSupplyTemperature"
RETURN = "/heatSources/returnTemperature"
MODULATION = "/heatSources/actualModulation"
PUMP = "/heatSources/CHpumpModulation"
FLAME = "/heatSources/flameIndication"
STARTS = "/heatSources/numberOfStarts"
CAUSE = "/system/appliance/causeCode"
DISPLAY = "/system/appliance/displayCode"
BLOCKING = "/system/appliance/blockingError"
LOCKING = "/system/appliance/lockingError"
MAINTENANCE = "/system/appliance/maintenanceRequest"
NOTIFICATIONS = "/notifications"
ANTI_CYCLE = "/heatSources/antiFastCycleTime"
POWER_REQUEST = "/heatingCircuits/hc1/powerSetpoint"
ZONE_TEMP = "/zones/zn1/temperatureActual"
HC_CURVE_MAX = "/heatingCircuits/hc1/heatCurveMax"

LIVE_VALUES = {
    SUPPLY: 24.2,
    RETURN: 23.7,
    MODULATION: 0.0,
    PUMP: 68.0,
    FLAME: "off",
    STARTS: 55300.0,
    CAUSE: 204.0,
    DISPLAY: "",
    BLOCKING: "false",
    LOCKING: "false",
    MAINTENANCE: "false",
    NOTIFICATIONS: [],
    ANTI_CYCLE: 15.0,
    POWER_REQUEST: 100.0,
    ZONE_TEMP: 19.5,
    HC_CURVE_MAX: 42.0,
}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _entry(path, value):
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": {"id": path, "value": value}},
    }


async def _wrapper(values: dict | None = None):
    """Initialized wrapper with real models; bulk answers from `state['values']`."""
    state = {"values": dict(LIVE_VALUES if values is None else values), "requests": []}
    client = MagicMock()
    client.device_id = "123456789"
    client.get_device_info = AsyncMock(return_value={"uuid": UUID, "firmware": "05.04", "product_id": "x"})

    async def _post_bulk(paths):
        state["requests"].append(list(paths))
        return [
            {
                "gatewayId": "123456789",
                "resourcePaths": [
                    _entry(p, state["values"][p]) for p in paths if p in state["values"]
                ],
            }
        ]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    client.set_resource = AsyncMock(return_value=True)
    entry = MagicMock()
    entry.data = {"device_id": "123456789", "uuid": UUID}
    wrapper = RestGatewayWrapper(client=client, entry=entry, hass=MagicMock())
    clock = FakeClock()
    wrapper._clock = clock
    assert await wrapper.initialize() is True
    state["requests"].clear()
    return wrapper, state, clock


def _requested(state) -> set[str]:
    return {path for request in state["requests"] for path in request}


def _coordinator(success=True):
    coordinator = MagicMock()
    coordinator.last_update_success = success
    return coordinator


# ---------------------------------------------------------------------------
# Poll intervals per bulk group
# ---------------------------------------------------------------------------


def test_group_layout_and_intervals():
    groups = RestGatewayWrapper.BULK_REQUEST_GROUPS
    assert groups["heat_source"] == [
        SUPPLY, RETURN, MODULATION, PUMP, FLAME, STARTS, POWER_REQUEST, CAUSE, DISPLAY,
        BLOCKING, LOCKING, MAINTENANCE, NOTIFICATIONS,
    ]
    assert groups["heat_source_config"] == [ANTI_CYCLE]
    assert ANTI_CYCLE not in groups["heat_source"]

    wrapper = RestGatewayWrapper(client=MagicMock(), entry=MagicMock(data={"device_id": "1", "uuid": "u"}))
    for name in ("zone_core", "system_sensors", "heating_circuit_core", "dhw_core", "system_controls", "heat_source"):
        assert wrapper.group_interval(name) == SCAN_INTERVAL, name
    for name in ("zone_supplemental", "heating_circuit_supplemental", "dhw_supplemental", "heat_source_config"):
        assert wrapper.group_interval(name) == SLOW_SCAN_INTERVAL == timedelta(minutes=15), name


@pytest.mark.asyncio
async def test_slow_groups_are_requested_only_after_their_interval():
    wrapper, state, clock = await _wrapper()

    await wrapper.update()  # first poll: everything
    assert {ANTI_CYCLE, HC_CURVE_MAX, SUPPLY, ZONE_TEMP} <= _requested(state)

    for _ in range(14):  # 14 further minutes
        state["requests"].clear()
        clock.advance(60)
        await wrapper.update()
        requested = _requested(state)
        assert SUPPLY in requested and ZONE_TEMP in requested
        assert ANTI_CYCLE not in requested and HC_CURVE_MAX not in requested

    state["requests"].clear()
    clock.advance(60)  # 15 min after the first poll
    await wrapper.update()
    assert {ANTI_CYCLE, HC_CURVE_MAX} <= _requested(state)


@pytest.mark.asyncio
async def test_early_refresh_still_polls_core_groups_and_succeeds():
    """A refresh requested 10 s after a poll (e.g. after a write) must not fail."""
    wrapper, state, clock = await _wrapper()
    await wrapper.update()
    state["requests"].clear()

    clock.advance(10)
    await wrapper.update()

    assert SUPPLY in _requested(state)
    assert ANTI_CYCLE not in _requested(state)


@pytest.mark.asyncio
async def test_failed_slow_group_is_retried_next_cycle():
    wrapper, state, clock = await _wrapper()
    del state["values"][ANTI_CYCLE]
    await wrapper.update()

    state["values"][ANTI_CYCLE] = 15.0
    state["requests"].clear()
    clock.advance(60)
    await wrapper.update()

    assert ANTI_CYCLE in _requested(state)
    assert wrapper.is_path_fresh(ANTI_CYCLE)


@pytest.mark.asyncio
async def test_slow_paths_go_stale_after_twice_their_interval():
    wrapper, state, clock = await _wrapper()
    await wrapper.update()
    assert wrapper.stale_after_for(ANTI_CYCLE) == 2 * SLOW_SCAN_INTERVAL.total_seconds()
    assert wrapper.stale_after_for(SUPPLY) == STALE_AFTER.total_seconds()

    # Slow group stops answering; fast group keeps answering.
    del state["values"][ANTI_CYCLE]
    del state["values"][HC_CURVE_MAX]
    clock.advance(STALE_AFTER.total_seconds() + 1)
    await wrapper.update()
    assert wrapper.is_path_fresh(ANTI_CYCLE), "10 min is not stale for a 15-min group"
    assert wrapper.is_path_fresh(SUPPLY)

    clock.advance(2 * SLOW_SCAN_INTERVAL.total_seconds())
    await wrapper.update()
    assert not wrapper.is_path_fresh(ANTI_CYCLE)
    assert not wrapper.is_path_fresh(HC_CURVE_MAX)
    assert wrapper.is_path_fresh(SUPPLY)


@pytest.mark.asyncio
async def test_write_to_slow_path_forces_reread_on_next_poll():
    wrapper, state, clock = await _wrapper()
    await wrapper.update()

    await wrapper.set_resource_value(HC_CURVE_MAX, 45.0)
    state["requests"].clear()
    clock.advance(10)
    await wrapper.update()

    assert HC_CURVE_MAX in _requested(state)


@pytest.mark.asyncio
async def test_poll_without_any_valid_value_still_fails():
    wrapper, state, clock = await _wrapper()
    await wrapper.update()
    state["values"] = {}
    clock.advance(60)

    with pytest.raises(UpdateFailed):
        await wrapper.update()


# ---------------------------------------------------------------------------
# Validation of the new leaves
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "usable"),
    [
        (BLOCKING, "false", True),
        (BLOCKING, "TRUE", True),
        (BLOCKING, True, True),
        (BLOCKING, "maybe", False),
        (BLOCKING, 1, False),
        (NOTIFICATIONS, [], True),
        (NOTIFICATIONS, [{"dcd": "EA", "ccd": 227}], True),
        (NOTIFICATIONS, "none", False),
        (NOTIFICATIONS, None, False),
        (SUPPLY, 0, True),
        (SUPPLY, "nan", False),
        (STARTS, 55300.0, True),
        (CAUSE, "abc", False),
        (FLAME, "ch", True),
        (DISPLAY, "", True),
    ],
)
def test_new_leaves_are_validated(path, value, usable):
    assert RestGatewayWrapper._is_usable_payload(path, {"value": value}) is usable


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_heat_source_model_parses_live_values():
    wrapper, _, _ = await _wrapper()
    await wrapper.update()
    hs = wrapper.heat_sources[0]

    assert isinstance(hs, RestHeatSource)
    assert hs.supply_temperature == 24.2
    assert hs.return_temperature == 23.7
    assert hs.temperature_spread == pytest.approx(0.5)
    assert hs.burner_modulation == 0.0
    assert hs.pump_modulation == 68.0
    assert hs.flame is False
    assert hs.burner_mode == "off"
    assert hs.burner_starts == 55300 and isinstance(hs.burner_starts, int)
    assert hs.status_code == 204 and isinstance(hs.status_code, int)
    assert hs.status_description == "Standby, boiler temperature above setpoint"
    assert hs.display_code == "none"  # A15: "" = display cleared
    assert hs.blocking_error is False and hs.locking_error is False and hs.maintenance_request is False
    assert hs.active_notifications == 0 and hs.notifications == []
    assert hs.anti_cycle_time == 15.0
    assert hs.power_request == 100.0


@pytest.mark.asyncio
async def test_heat_source_model_states_and_unknown_mode_logged_once(caplog):
    values = dict(LIVE_VALUES)
    values.update({FLAME: "ch", CAUSE: 200.0, DISPLAY: "EA", BLOCKING: "true",
                   NOTIFICATIONS: [{"n": i} for i in range(12)]})
    wrapper, state, clock = await _wrapper(values)
    await wrapper.update()
    hs = wrapper.heat_sources[0]
    assert hs.flame is True and hs.burner_mode == "ch"
    assert hs.status_description == "Heating active"
    assert hs.display_code == "EA"
    assert hs.blocking_error is True
    assert hs.active_notifications == 12
    assert len(hs.notifications) == 10

    caplog.set_level(logging.WARNING)
    state["values"][FLAME] = "boost"
    for _ in range(3):
        clock.advance(60)
        await wrapper.update()
    assert hs.burner_mode == "unknown"
    assert hs.flame is True  # on <=> value != "off"
    assert sum("boost" in r.getMessage() for r in caplog.records) == 1

    state["values"][CAUSE] = 999.0
    clock.advance(60)
    await wrapper.update()
    assert hs.status_code == 999 and hs.status_description is None


# Cause codes of the Condens 6000 W manual (6 721 836 887, troubleshooting section).
MANUAL_CODES = [200, 201, 202, 203, 204, 205, 207, 208, 210, 211, 212, 213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223, 224, 225, 227, 228, 229, 230, 231, 232, 233, 234, 237, 238, 239, 240, 241, 242, 243, 244, 245, 246, 247, 248, 249, 250, 251, 252, 253, 254, 255, 256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 267, 268, 269, 270, 271, 272, 273, 274, 276, 277, 278, 279, 280, 281, 282, 283, 284, 285, 286, 287, 288, 289, 290, 305, 306, 307, 308, 309, 310, 311, 312, 313, 314, 315, 316, 317, 318, 321, 322, 323, 324, 325, 326, 327, 328, 329, 332, 333, 338, 341, 342, 343, 344, 345, 346, 347, 348, 349, 350, 351, 353, 354, 357, 358, 359, 362, 364, 365, 372, 373, 374, 375, 376, 380, 800, 808, 810, 828]


def test_every_manual_status_code_is_described():
    from custom_components.bosch.status_codes import STATUS_CODES, describe

    assert sorted(STATUS_CODES) == MANUAL_CODES
    for code, entry in STATUS_CODES.items():
        assert entry.category in {"operation", "blocking", "locking", "warning"}, code
        assert entry.en and entry.de, code
        assert entry.display is None or re.fullmatch(r"[0-9A-Z]{2}", entry.display), code
        assert describe(code, "de") == entry.de and describe(code, "en") == entry.en
    assert STATUS_CODE_DESCRIPTIONS == {c: e.en for c, e in STATUS_CODES.items()}


def test_status_code_examples():
    from custom_components.bosch.status_codes import STATUS_CODES

    assert STATUS_CODES[204].category == "operation"
    assert STATUS_CODES[202].de == "Taktsperre aktiv"
    assert STATUS_CODES[305].de == "Taktsperre aktiv (Warmwasser)"
    assert STATUS_CODES[308].en == "Pump running with air"  # was "Pump running" before v0.5.5
    assert STATUS_CODES[207].display == "CE"
    assert STATUS_CODES[227].category == "locking" and STATUS_CODES[227].display == "EA"
    assert STATUS_CODES[349].category == "blocking" and STATUS_CODES[349].display == "EF"


@pytest.mark.parametrize(
    ("code", "display", "category"),
    [
        (213, None, "blocking"),  # ambiguous in the manual
        (237, None, "locking"),  # C4 in the overview, F0 in the lock-out table
        (224, "E9", "locking"),  # in both fault tables
        (227, "EA", "locking"),
        (240, "D1", "locking"),
        (241, "D1", "locking"),
        (328, "F7", "locking"),
        (351, "E2", "warning"),
        (362, "9A", "locking"),
        (353, None, "warning"),  # printed placeholder "--"
        (308, None, "warning"),
        (314, None, "warning"),
    ],
)
def test_status_code_exceptions(code, display, category):
    from custom_components.bosch.status_codes import STATUS_CODES

    assert (STATUS_CODES[code].display, STATUS_CODES[code].category) == (display, category)


def test_unknown_status_code_has_empty_attributes():
    from custom_components.bosch.rest_heat_source import RestHeatSource

    hs = RestHeatSource.__new__(RestHeatSource)
    hs._status_code = 999
    assert hs.status_attributes("de") == {"description": None, "display_code": None, "category": None}
    hs._status_code = None
    assert hs.status_attributes("en") == {"description": None, "display_code": None, "category": None}


@pytest.mark.asyncio
async def test_spread_needs_both_temperatures():
    values = dict(LIVE_VALUES)
    del values[RETURN]
    wrapper, _, _ = await _wrapper(values)
    await wrapper.update()
    assert wrapper.heat_sources[0].temperature_spread is None


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------

SENSOR_SPECS = {
    # key: (source path, unit, device_class, state_class, entity_category)
    "supply_temperature": (SUPPLY, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT, None),
    "return_temperature": (RETURN, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT, None),
    "temperature_spread": (SUPPLY, "K", None, SensorStateClass.MEASUREMENT, None),
    "burner_modulation": (MODULATION, PERCENTAGE, None, SensorStateClass.MEASUREMENT, None),
    "pump_modulation": (PUMP, PERCENTAGE, None, SensorStateClass.MEASUREMENT, None),
    "power_request": (POWER_REQUEST, PERCENTAGE, None, SensorStateClass.MEASUREMENT, None),
    "burner_mode": (FLAME, None, SensorDeviceClass.ENUM, None, None),
    "burner_starts": (STARTS, None, None, SensorStateClass.TOTAL_INCREASING, None),
    "status_code": (CAUSE, None, None, None, None),
    "display_code": (DISPLAY, None, None, None, EntityCategory.DIAGNOSTIC),
    "active_notifications": (NOTIFICATIONS, None, None, None, None),
    "anti_cycle_time": (ANTI_CYCLE, UnitOfTime.MINUTES, SensorDeviceClass.DURATION, None, EntityCategory.DIAGNOSTIC),
}
BINARY_SPECS = {
    "flame": (FLAME, None),
    "blocking_error": (BLOCKING, BinarySensorDeviceClass.PROBLEM),
    "locking_error": (LOCKING, BinarySensorDeviceClass.PROBLEM),
    "maintenance_request": (MAINTENANCE, BinarySensorDeviceClass.PROBLEM),
}


async def _setup_platform(module, wrapper, coordinator):
    hass = MagicMock()
    hass.data = {DOMAIN: {UUID: {GATEWAY: wrapper, COORDINATOR: coordinator}}}
    entry = MagicMock()
    entry.data = {"uuid": UUID}
    added = []
    await module.async_setup_entry(hass, entry, lambda entities: added.extend(entities))
    return added


@pytest.mark.asyncio
async def test_sensor_platform_adds_heat_source_sensors_with_metadata():
    wrapper, _, _ = await _wrapper()
    wrapper.root_device_id = "root-device-id"
    await wrapper.update()
    added = await _setup_platform(sensor_platform, wrapper, _coordinator())
    sensors = {e.entity_description.key: e for e in added if isinstance(e, BoschHeatSourceSensor)}

    assert set(sensors) == set(SENSOR_SPECS)
    for key, (path, unit, device_class, state_class, category) in SENSOR_SPECS.items():
        sensor = sensors[key]
        assert sensor.unique_id == f"{UUID}_hs1_{key}"
        assert sensor.has_entity_name is True
        assert sensor.translation_key == key
        assert sensor._source_path == path, key
        assert sensor.native_unit_of_measurement == unit, key
        assert sensor.device_class == device_class, key
        assert sensor.state_class == state_class, key
        assert sensor.entity_category == category, key
        info = sensor.device_info
        assert info["identifiers"] == {(DOMAIN, f"{UUID}_hs1")}
        if devices.SUPPORTS_VIA_DEVICE_ID:  # HA 2026.11+: registry ID
            assert info["via_device_id"] == "root-device-id"
        else:
            assert info["via_device"] == (DOMAIN, f"{UUID}_ct200")

    assert sensors["burner_modulation"].icon == "mdi:fire"
    assert sensors["burner_starts"].icon == "mdi:counter"
    assert sensors["burner_mode"].options == ["off", "ch", "dhw", "unknown"]
    assert sensors["supply_temperature"].native_value == 24.2
    assert sensors["temperature_spread"].native_value == pytest.approx(0.5)
    assert sensors["burner_starts"].native_value == 55300
    assert sensors["status_code"].native_value == 204
    assert sensors["status_code"].extra_state_attributes == {
        "description": "Standby, boiler temperature above setpoint",
        "display_code": None,
        "category": "operation",
    }
    sensors["status_code"].hass = MagicMock()
    sensors["status_code"].hass.config.language = "de"
    assert sensors["status_code"].extra_state_attributes["description"] == (
        "Bereitschaft, Kesseltemperatur über Sollwert"
    )
    assert sensors["display_code"].native_value == "none"  # A15
    assert sensors["active_notifications"].native_value == 0
    assert sensors["active_notifications"].extra_state_attributes == {"notifications": []}
    assert sensors["burner_mode"].native_value == "off"


@pytest.mark.asyncio
async def test_binary_sensor_platform():
    wrapper, _, _ = await _wrapper()
    await wrapper.update()
    added = await _setup_platform(binary_sensor_platform, wrapper, _coordinator())
    sensors = {e.entity_description.key: e for e in added}

    assert set(sensors) == set(BINARY_SPECS)
    for key, (path, device_class) in BINARY_SPECS.items():
        sensor = sensors[key]
        assert isinstance(sensor, BoschHeatSourceBinarySensor)
        assert sensor.unique_id == f"{UUID}_hs1_{key}"
        assert sensor.has_entity_name is True and sensor.translation_key == key
        assert sensor._source_path == path
        assert sensor.device_class == device_class
        assert sensor.is_on is False
        assert sensor.device_info["identifiers"] == {(DOMAIN, f"{UUID}_hs1")}
    assert sensors["flame"].icon == "mdi:fire"


@pytest.mark.asyncio
async def test_heat_source_entity_availability_follows_freshness():
    wrapper, state, clock = await _wrapper()
    await wrapper.update()
    coordinator = _coordinator()
    sensors = {
        e.entity_description.key: e
        for e in await _setup_platform(sensor_platform, wrapper, coordinator)
        if isinstance(e, BoschHeatSourceSensor)
    }
    flame = {e.entity_description.key: e for e in await _setup_platform(binary_sensor_platform, wrapper, coordinator)}["flame"]
    assert all(s.available for s in sensors.values())
    assert flame.available

    # Return temperature stops arriving: return + spread unavailable, supply stays.
    del state["values"][RETURN]
    clock.advance(STALE_AFTER.total_seconds() + 1)
    await wrapper.update()
    assert sensors["supply_temperature"].available
    assert not sensors["return_temperature"].available
    assert not sensors["temperature_spread"].available
    assert sensors["anti_cycle_time"].available  # slow group: 2 x 15 min

    coordinator.last_update_success = False
    assert not sensors["supply_temperature"].available
    assert not flame.available


# ---------------------------------------------------------------------------
# Platform registration and translations
# ---------------------------------------------------------------------------


def test_binary_sensor_platform_is_registered():
    from custom_components.bosch import PLATFORMS

    assert "binary_sensor" in PLATFORMS


@pytest.mark.parametrize("filename", ["strings.json", "translations/en.json", "translations/de.json"])
def test_translation_keys_exist(filename):
    path = Path(__file__).parent.parent / "custom_components" / "bosch" / filename
    entity = json.loads(path.read_text())["entity"]
    for key in SENSOR_SPECS:
        assert entity["sensor"][key]["name"], (filename, key)
    for key in BINARY_SPECS:
        assert entity["binary_sensor"][key]["name"], (filename, key)
    states = entity["sensor"]["burner_mode"]["state"]
    assert set(states) == {"off", "ch", "dhw", "unknown"}


# ---------------------------------------------------------------------------
# Review round 1 – M3: flame/display typed before the generic scalar check
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "usable"),
    [
        (FLAME, "off", True),
        (FLAME, "boost", True),  # unknown mode: usable, mapped to "unknown"
        (FLAME, "", False),
        (FLAME, False, False),
        (FLAME, True, False),
        (FLAME, 0, False),
        (FLAME, 1.5, False),
        (DISPLAY, "", True),  # empty string = display cleared
        (DISPLAY, "EA", True),
        (DISPLAY, 0, False),
        (DISPLAY, False, False),
        (DISPLAY, 227, False),
    ],
)
def test_flame_and_display_are_typed(path, value, usable):
    assert RestGatewayWrapper._is_usable_payload(path, {"value": value}) is usable


@pytest.mark.asyncio
async def test_invalid_flame_and_display_never_refresh_or_change_state():
    """valid -> invalid -> stale -> valid: only a usable answer restores availability."""
    values = dict(LIVE_VALUES)
    values.update({FLAME: "ch", DISPLAY: "EA"})
    wrapper, state, clock = await _wrapper(values)
    await wrapper.update()
    coordinator = _coordinator()
    binaries = {e.entity_description.key: e for e in await _setup_platform(binary_sensor_platform, wrapper, coordinator)}
    sensors = {
        e.entity_description.key: e
        for e in await _setup_platform(sensor_platform, wrapper, coordinator)
        if isinstance(e, BoschHeatSourceSensor)
    }
    flame, display, mode = binaries["flame"], sensors["display_code"], sensors["burner_mode"]
    assert flame.available and flame.is_on is True
    assert display.available and display.native_value == "EA"

    # Invalid answers for 601 s: not fresh, state not changed by them.
    state["values"].update({FLAME: False, DISPLAY: 0})
    for _ in range(11):
        clock.advance(55)
        await wrapper.update()
    clock.advance(1)
    await wrapper.update()
    assert not flame.available and not mode.available and not display.available
    assert flame.is_on is True and display.native_value == "EA"  # last confirmed only

    # Still invalid (other wrong types): stays unavailable.
    state["values"].update({FLAME: 0, DISPLAY: False})
    clock.advance(60)
    await wrapper.update()
    assert not flame.available and not display.available

    # Usable answers restore availability; "" clears the display.
    state["values"].update({FLAME: "off", DISPLAY: ""})
    clock.advance(60)
    await wrapper.update()
    assert flame.available and flame.is_on is False
    assert mode.available and mode.native_value == "off"
    assert display.available and display.native_value == "none"  # A15


# ---------------------------------------------------------------------------
# Review round 1 – S2: only slow groups requestable -> read them, no false outage
# ---------------------------------------------------------------------------


ZONE_NEXT_SETPOINT = "/zones/zn1/nextSetpoint"  # zone_supplemental
DHW_EXTRA_DURATION = "/dhwCircuits/dhw1/extraDhwDuration"  # dhw_supplemental
ALL_SLOW_ANSWER = {**LIVE_VALUES, ZONE_NEXT_SETPOINT: 20.0, DHW_EXTRA_DURATION: 30.0}


def _blacklist_fast_paths(wrapper):
    for name, paths in wrapper.BULK_REQUEST_GROUPS.items():
        if wrapper.group_interval(name) <= SCAN_INTERVAL:
            wrapper._bulk_blacklist.update(paths)


@pytest.mark.asyncio
async def test_slow_group_is_read_when_no_due_group_is_requestable():
    wrapper, state, clock = await _wrapper(ALL_SLOW_ANSWER)
    _blacklist_fast_paths(wrapper)
    await wrapper.update()  # minute 0: slow groups due anyway
    assert wrapper.is_path_fresh(ANTI_CYCLE)

    state["requests"].clear()
    clock.advance(60)  # minute 1: slow groups not due, fast groups all blacklisted
    await wrapper.update()  # no UpdateFailed

    # Round 2 / F2: the first slow group answering validly ends the fallback.
    assert ZONE_NEXT_SETPOINT in _requested(state)
    assert not (_requested(state) & {SUPPLY, ZONE_TEMP, ANTI_CYCLE})


@pytest.mark.asyncio
async def test_slow_fallback_without_any_answer_still_fails():
    wrapper, state, clock = await _wrapper()
    _blacklist_fast_paths(wrapper)
    await wrapper.update()
    state["values"] = {}
    clock.advance(60)

    with pytest.raises(UpdateFailed):
        await wrapper.update()


@pytest.mark.asyncio
async def test_everything_blacklisted_still_fails():
    wrapper, _, _ = await _wrapper()
    for paths in wrapper.BULK_REQUEST_GROUPS.values():
        wrapper._bulk_blacklist.update(paths)

    with pytest.raises(UpdateFailed):
        await wrapper.update()


# ---------------------------------------------------------------------------
# Review round 2 – F2: the fallback must not undo the 15-minute interval
# ---------------------------------------------------------------------------


def _slow_group_requests(wrapper, state) -> dict[str, int]:
    counts = {}
    for name, paths in wrapper.BULK_REQUEST_GROUPS.items():
        if wrapper.group_interval(name) > SCAN_INTERVAL:
            counts[name] = sum(1 for request in state["requests"] if set(request) & set(paths))
    return counts


@pytest.mark.asyncio
async def test_unusable_fast_answers_do_not_trigger_slow_fallback():
    """Fast paths requestable but delivering nothing: slow groups keep their 15-min rhythm."""
    values = {p: v for p, v in LIVE_VALUES.items() if p in (ANTI_CYCLE, HC_CURVE_MAX)}
    values.update({
        "/zones/zn1/nextSetpoint": 20.0,  # zone_supplemental
        "/dhwCircuits/dhw1/extraDhwDuration": 30.0,  # dhw_supplemental
    })
    wrapper, state, clock = await _wrapper(values)

    failures = 0
    for minute in range(16):
        try:
            await wrapper.update()
        except UpdateFailed:
            failures += 1
        clock.advance(60)

    # Minute 0 and minute 15 only (instead of 16 times each).
    assert _slow_group_requests(wrapper, state) == {
        "zone_supplemental": 2,
        "heating_circuit_supplemental": 2,
        "dhw_supplemental": 2,
        "heat_source_config": 2,
    }
    assert failures == 14  # unusable fast answers are a real outage


@pytest.mark.asyncio
async def test_fallback_after_fast_paths_blocked_stops_at_first_valid_answer():
    """All fast paths blocked: read slow groups one by one, stop at the first valid answer."""
    wrapper, state, clock = await _wrapper(ALL_SLOW_ANSWER)
    _blacklist_fast_paths(wrapper)
    await wrapper.update()  # minute 0: all slow groups due and answering

    del state["values"][ZONE_NEXT_SETPOINT]  # zone_supplemental now answers nothing
    state["requests"].clear()
    clock.advance(60)
    await wrapper.update()

    # zone_supplemental answers nothing, heating_circuit_supplemental delivers -> stop.
    # (An empty but well-formed answer is not retried: one request each.)
    assert _slow_group_requests(wrapper, state) == {
        "zone_supplemental": 1,
        "heating_circuit_supplemental": 1,
        "dhw_supplemental": 0,
        "heat_source_config": 0,
    }
    assert HC_CURVE_MAX in _requested(state)
    assert ANTI_CYCLE not in _requested(state)


@pytest.mark.asyncio
async def test_fallback_also_applies_to_403_blocks_arriving_in_the_same_cycle():
    """Fast paths answer 403 in this very cycle: blocked now, slow fallback reads once."""
    wrapper, state, clock = await _wrapper(ALL_SLOW_ANSWER)
    await wrapper.update()  # minute 0: everything fine

    fast_paths = {
        p for name, paths in wrapper.BULK_REQUEST_GROUPS.items()
        if wrapper.group_interval(name) <= SCAN_INTERVAL for p in paths
    }

    async def _post_bulk(paths):
        state["requests"].append(list(paths))
        return [{"gatewayId": "123456789", "resourcePaths": [
            {"resourcePath": p, "serverStatus": 403, "gatewayResponse": None} if p in fast_paths
            else _entry(p, state["values"][p])
            for p in paths if p in fast_paths or p in state["values"]
        ]}]

    wrapper.client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    state["requests"].clear()
    clock.advance(60)
    await wrapper.update()  # no UpdateFailed: a slow group answered validly

    assert fast_paths <= wrapper.bulk_blacklist
    assert ZONE_NEXT_SETPOINT in _requested(state)
    assert not (_requested(state) & {HC_CURVE_MAX, ANTI_CYCLE})  # stopped after the first valid answer


# ---------------------------------------------------------------------------
# A15: empty display code is shown as "none" (translated), not as unknown
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_display_code_states():
    """"" -> "none", real codes unchanged, never received -> None (unavailable)."""
    values = dict(LIVE_VALUES)
    del values[DISPLAY]
    wrapper, state, clock = await _wrapper(values)
    await wrapper.update()
    sensors = {
        e.entity_description.key: e
        for e in await _setup_platform(sensor_platform, wrapper, _coordinator())
        if isinstance(e, BoschHeatSourceSensor)
    }
    display = sensors["display_code"]
    hs = wrapper.heat_sources[0]

    # Never received: no value, unavailable (A8 freshness unchanged).
    assert hs.display_code is None
    assert display.native_value is None
    assert display.available is False

    state["values"][DISPLAY] = ""
    clock.advance(60)
    await wrapper.update()
    assert display.native_value == "none"
    assert display.available is True

    state["values"][DISPLAY] = "EA"
    clock.advance(60)
    await wrapper.update()
    assert display.native_value == "EA"

    state["values"][DISPLAY] = ""
    clock.advance(60)
    await wrapper.update()
    assert display.native_value == "none"

    # Invalid follow-up values neither change the state nor refresh it.
    state["values"][DISPLAY] = 0
    clock.advance(STALE_AFTER.total_seconds() + 1)
    await wrapper.update()
    assert display.available is False
    assert display.native_value == "none"


@pytest.mark.parametrize(
    ("filename", "text"),
    [("strings.json", "No code"), ("translations/en.json", "No code"), ("translations/de.json", "Kein Code")],
)
def test_display_code_none_state_translation(filename, text):
    path = Path(__file__).parent.parent / "custom_components" / "bosch" / filename
    entity = json.loads(path.read_text())["entity"]
    assert entity["sensor"]["display_code"]["state"]["none"] == text
    assert entity["sensor"]["display_code"]["name"]  # name unchanged/present


def test_display_code_entity_metadata_unchanged():
    from custom_components.bosch.sensor.heat_source_sensor import HEAT_SOURCE_SENSORS

    description = next(d for d in HEAT_SOURCE_SENSORS if d.key == "display_code")
    assert description.device_class is None
    assert description.state_class is None
    assert description.native_unit_of_measurement is None
    assert description.entity_category == EntityCategory.DIAGNOSTIC
