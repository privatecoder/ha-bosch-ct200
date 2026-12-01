"""Mode-dependent relevance: unknown instead of placeholders, applies attributes."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.bosch.number import RestSystemNumber, RestZoneNumber
from custom_components.bosch.relevance import (
    WINDOW_ENABLED_PATH,
    is_suppressed,
    relevance,
    relevance_attributes,
)
from custom_components.bosch.rest_heating_circuit import RestHeatingCircuit
from custom_components.bosch.rest_zone import RestZone
from custom_components.bosch.sensor.heating_circuit_sensor import RestHeatingCircuitSensor
from custom_components.bosch.sensor.zone_sensor import RestZoneSensor


def _gateway(fresh=True, system=None):
    return SimpleNamespace(
        is_path_fresh=lambda path: fresh,
        system_cache=system or {},
        device_type="CT200",
        device_model="Bosch",
        firmware="x",
    )


def _zone(mode):
    zone = RestZone(client=MagicMock(), zone_id="zn1", device_id="123456789")
    zone._hvac_mode = mode
    zone._update_initialized = True
    zone._next_setpoint = 0.0
    zone._time_to_next_setpoint = 0.0
    zone._clock_override_temp = 0.0
    zone._manual_temp_heating = 21.5
    return zone


def _hc(**values):
    hc = RestHeatingCircuit(client=MagicMock(), hc_id="hc1", device_id="123456789")
    hc._update_initialized = True
    for key, value in values.items():
        setattr(hc, f"_{key}", value)
    return hc


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("heat", False), ("off", False), ("auto", True), (None, None)],
)
def test_zone_program_values_apply_only_in_auto(mode, expected):
    applies, _ = relevance("zone", "next_setpoint_temp", _zone(mode), _gateway())
    assert applies is expected


def test_stale_mode_is_unknown():
    applies, rule = relevance("zone", "next_setpoint_temp", _zone("heat"), _gateway(fresh=False))
    assert applies is None and rule is not None
    assert relevance_attributes("zone", "next_setpoint_temp", _zone("heat"), _gateway(False)) is None


def test_unrelated_key_has_no_rule():
    assert relevance("zone", "valve_position", _zone("heat"), _gateway()) == (None, None)
    assert relevance_attributes("zone", "valve_position", _zone("heat"), _gateway()) is None


def _zone_sensor(zone, key, gateway):
    return RestZoneSensor(
        MagicMock(), hass=MagicMock(), uuid="u", zone=zone, gateway=gateway,
        sensor_type=key, name_suffix=key, icon="mdi:x",
    )


def test_zone_sensor_reports_unknown_outside_auto():
    gateway = _gateway()
    sensor = _zone_sensor(_zone("heat"), "next_setpoint_temp", gateway)
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {
        "applies": False,
        "inactive_reason": "zone is not in automatic mode",
    }

    zone = _zone("auto")
    zone._next_setpoint = 19.0
    sensor = _zone_sensor(zone, "next_setpoint_temp", gateway)
    assert sensor.native_value == 19.0
    assert sensor.extra_state_attributes == {"applies": True}


def _zone_number(zone, key, gateway):
    return RestZoneNumber(
        coordinator=MagicMock(), hass=MagicMock(), uuid="u", zone=zone, gateway=gateway,
        number_type=key, name_suffix=key, icon="mdi:x", min_value=0.0, max_value=30.0,
        step=0.5, unit="°C",
    )


def test_override_number_placeholder_and_mode():
    gateway = _gateway()
    assert _zone_number(_zone("heat"), "clock_override_temp", gateway).native_value is None
    # Automatic, but 0 = no override active.
    assert _zone_number(_zone("auto"), "clock_override_temp", gateway).native_value is None
    zone = _zone("auto")
    zone._clock_override_temp = 22.0
    assert _zone_number(zone, "clock_override_temp", gateway).native_value == 22.0


def test_manual_setpoint_keeps_value_with_attribute():
    number = _zone_number(_zone("auto"), "manual_temp_heating", _gateway())
    assert number.native_value == 21.5
    assert number.extra_state_attributes == {
        "applies": False,
        "inactive_reason": "zone is not in manual mode",
    }


def _hc_sensor(hc, key):
    return RestHeatingCircuitSensor(
        MagicMock(), hass=MagicMock(), uuid="u", hc=hc, gateway=_gateway(),
        sensor_type=key, name_suffix=key, icon="mdi:x",
    )


def test_boost_remaining_unknown_while_boost_off():
    assert _hc_sensor(_hc(boost_mode="off", boost_remaining_time=0.0), "boost_remaining_time").native_value is None
    sensor = _hc_sensor(_hc(boost_mode="on", boost_remaining_time=42.0), "boost_remaining_time")
    assert sensor.native_value == 42.0


@pytest.mark.parametrize(
    ("key", "mode_attr", "mode", "applies"),
    [
        ("night_threshold", "night_switch_mode", "off", False),
        ("night_threshold", "night_switch_mode", "automatic", True),
        ("suwi_threshold", "suwi_switch_mode", "automatic", True),
        ("suwi_threshold", "suwi_switch_mode", "off", False),
        ("suwi_threshold", "suwi_switch_mode", "forced", None),
        ("night_threshold", "night_switch_mode", "", None),
        ("night_threshold", "night_switch_mode", "unknown", None),
    ],
)
def test_thresholds_keep_value_and_flag_applicability(key, mode_attr, mode, applies):
    sensor = _hc_sensor(_hc(**{mode_attr: mode, key: 15.0}), key)
    assert sensor.native_value == 15.0  # presets keep their value
    attributes = sensor.extra_state_attributes
    if applies is None:
        assert attributes is None  # unknown mode value: relevance left open
    else:
        assert attributes["applies"] is applies


@pytest.mark.parametrize(
    ("boost", "expected"),
    [("off", None), ("on", 42.0), ("", 42.0), ("weird", 42.0)],
)
def test_boost_remaining_only_suppressed_for_confirmed_off(boost, expected):
    sensor = _hc_sensor(_hc(boost_mode=boost, boost_remaining_time=42.0), "boost_remaining_time")
    assert sensor.native_value == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("on", True), ("true", True), ("off", False), ("false", False), ("", None), ("x", None), (None, None)],
)
def test_decode_on_off(value, expected):
    from custom_components.bosch.relevance import decode_on_off

    assert decode_on_off(value) is expected


@pytest.mark.parametrize(
    ("enabled", "applies"), [("off", False), ("on", True), ("false", False), ("true", True)]
)
def test_window_detection_settings(enabled, applies):
    gateway = _gateway(system={WINDOW_ENABLED_PATH: {"value": enabled}})
    gateway.set_resource_value = MagicMock()
    number = RestSystemNumber(
        coordinator=MagicMock(), hass=MagicMock(), uuid="u", gateway=gateway,
        number_type="window_detection_duration", name_suffix="Duration", icon="mdi:x",
        min_value=5.0, max_value=60.0, step=5.0, unit="min",
    )
    assert number.extra_state_attributes["applies"] is applies
    assert not is_suppressed("system", "window_detection_duration", None, gateway)
