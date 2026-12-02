"""Device layout: one CT200 root device, translated sub-devices, legacy migration."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.bosch.climate import RestBoschThermostat
from custom_components.bosch.const import DOMAIN
from custom_components.bosch.number import RestHeatingCircuitNumber, RestSystemNumber
from custom_components.bosch.rest_dhw_circuit import RestDhwCircuit
from custom_components.bosch.rest_heating_circuit import RestHeatingCircuit
from custom_components.bosch.rest_zone import RestZone
from custom_components.bosch.sensor.dhw_sensor import RestDhwSensor
from custom_components.bosch.sensor.zone_sensor import RestZoneSensor
from custom_components.bosch.switch import RestSystemSwitch

U = "gateway-uuid"


def _make_gateway():
    return SimpleNamespace(
        device_model="Bosch",
        device_type="CT200 (EasyControl)",
        firmware="05.04.00",
        system_cache={},
        root_device_id="root-device-id",
    )


def _assert_via_root(info):
    """Linked to the root: registry ID on HA 2026.11+, identifier before."""
    from custom_components.bosch import devices

    if devices.SUPPORTS_VIA_DEVICE_ID:
        assert info["via_device_id"] == "root-device-id"
        assert "via_device" not in info
    else:
        assert info["via_device"] == (DOMAIN, f"{U}_ct200")


def _zone():
    zone = RestZone(client=MagicMock(), zone_id="zn1", device_id="123456789")
    zone._name = "Living Room"
    return zone


def test_system_entities_belong_to_root_device_without_self_reference():
    gateway = _make_gateway()
    number = RestSystemNumber(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, gateway=gateway,
        number_type="temperature_offset", name_suffix="Temperature Offset",
        icon="mdi:thermometer", min_value=-5.0, max_value=5.0, step=0.5, unit="C",
    )
    switch = RestSystemSwitch(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, gateway=gateway,
        switch_type="away_mode", name_suffix="Away Mode", icon="mdi:home-export-outline",
    )

    for entity in (number, switch):
        info = entity.device_info
        assert info["identifiers"] == {(DOMAIN, f"{U}_ct200")}
        assert info["translation_key"] == "ct200"
        assert "via_device" not in info
        assert "name" not in info
        assert entity.has_entity_name is True
    assert number.name == "Temperature Offset"


def test_zone_hc_dhw_devices_use_pairs_and_translations():
    gateway = _make_gateway()
    zone = _zone()
    hc = RestHeatingCircuit(client=MagicMock(), hc_id="hc1", device_id="123456789")
    dhw = RestDhwCircuit(client=MagicMock(), dhw_id="dhw1", device_id="123456789")

    zone_sensor = RestZoneSensor(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, zone=zone, gateway=gateway,
        sensor_type="valve_position", name_suffix="Valve Position", icon="mdi:valve",
    )
    dhw_sensor = RestDhwSensor(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, dhw=dhw, gateway=gateway,
        sensor_type="actual_temp", name_suffix="Actual Temperature", icon="mdi:x",
    )
    hc_number = RestHeatingCircuitNumber(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, hc=hc, gateway=gateway,
        number_type="heat_curve_min", name_suffix="Heating Curve Min", icon="mdi:x",
        min_value=20.0, max_value=60.0, step=1.0, unit="°C",
    )

    assert zone_sensor.device_info["identifiers"] == {(DOMAIN, f"{U}_zn1")}
    assert zone_sensor.device_info["translation_key"] == "zone"
    assert zone_sensor.device_info["translation_placeholders"] == {"name": "Living Room"}
    _assert_via_root(zone_sensor.device_info)
    assert dhw_sensor.device_info["identifiers"] == {(DOMAIN, f"{U}_dhw1")}
    assert dhw_sensor.device_info["translation_placeholders"] == {"number": "1"}
    assert hc_number.device_info["identifiers"] == {(DOMAIN, f"{U}_hc1")}
    assert hc_number.device_info["translation_key"] == "heating_circuit"
    # Short entity names; the device name is prefixed by HA.
    assert hc_number.name == "Heating Curve Min"
    assert zone_sensor.name == "Valve Position"


def test_climate_has_short_translated_name():
    zone = _zone()
    entity = RestBoschThermostat(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, bosch_object=zone,
        gateway=_make_gateway(),
    )

    # "<zone device> Thermostat"; the device name is prefixed by HA.
    assert entity.translation_key == "zone"
    assert entity.unique_id == f"{U}zn1"
    assert entity.device_info["identifiers"] == {(DOMAIN, f"{U}_zn1")}


# ---------------------------------------------------------------------------
# Removing devices that are no longer provided
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_only_stale_empty_devices_can_be_removed(monkeypatch):
    import custom_components.bosch as integration

    registry_entries = [SimpleNamespace(device_id="still-used")]
    monkeypatch.setattr(
        integration,
        "er",
        SimpleNamespace(
            async_get=lambda hass: None,
            async_entries_for_config_entry=lambda registry, entry_id: registry_entries,
        ),
    )

    gateway = SimpleNamespace(
        zones=[SimpleNamespace(id="zn1")],
        rest_heating_circuits=[SimpleNamespace(id="hc1")],
        dhw_circuits=[SimpleNamespace(id="dhw1")],
        heat_sources=[SimpleNamespace(id="hs1")],
    )
    hass = SimpleNamespace(data={DOMAIN: {U: {"gateway": gateway}}})
    entry = SimpleNamespace(data={"uuid": U}, entry_id="entry-1")

    def device(*identifiers, device_id="old"):
        return SimpleNamespace(identifiers=set(identifiers), id=device_id)

    for current in [(DOMAIN, f"{U}_ct200"), (DOMAIN, f"{U}_zn1"), (DOMAIN, f"{U}_hs1")]:
        assert not await integration.async_remove_config_entry_device(hass, entry, device(current))
    # Devices of older versions.
    assert await integration.async_remove_config_entry_device(hass, entry, device((DOMAIN, U)))
    assert await integration.async_remove_config_entry_device(
        hass, entry, device((DOMAIN, "zn1", U))
    )
    # An old device that still holds an entity of this entry stays.
    assert not await integration.async_remove_config_entry_device(
        hass, entry, device((DOMAIN, U), device_id="still-used")
    )
    # Not loaded: refuse.
    assert not await integration.async_remove_config_entry_device(
        SimpleNamespace(data={}), entry, device((DOMAIN, U))
    )


def test_climate_name_is_translated_in_every_language():
    import json
    from pathlib import Path

    base = Path(__file__).parents[1] / "custom_components" / "bosch"
    translations = sorted((base / "translations").glob("*.json"))
    assert {"de", "en", "fr", "it", "nl", "pl", "sk"} <= {p.stem for p in translations}
    files = [base / "strings.json", *translations]
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["entity"]["climate"]["zone"]["name"], path.name


@pytest.mark.parametrize("supported", [False, True])
def test_sub_devices_link_to_the_root_by_registry_id_where_supported(monkeypatch, supported):
    """HA 2026.11 deprecates via_device (identifier) for via_device_id."""
    from custom_components.bosch import devices

    monkeypatch.setattr(devices, "SUPPORTS_VIA_DEVICE_ID", supported)
    gateway = _make_gateway()
    gateway.root_device_id = "root-device-id"
    infos = [
        devices.zone_device_info(U, gateway, _zone()),
        devices.heat_source_device_info(U, "hs1", gateway),
    ]
    for info in infos:
        if supported:
            assert info["via_device_id"] == "root-device-id"
            assert "via_device" not in info
        else:
            assert info["via_device"] == devices.root_identifier(U)
            assert "via_device_id" not in info

    gateway.root_device_id = None  # no setup: no deprecated identifier on new HA
    info = devices.zone_device_info(U, gateway, _zone())
    if supported:
        assert "via_device" not in info and "via_device_id" not in info
    else:
        assert info["via_device"] == devices.root_identifier(U)


def test_via_device_id_support_matches_the_installed_ha():
    from homeassistant.helpers.device_registry import DeviceInfo

    from custom_components.bosch import devices

    assert devices.SUPPORTS_VIA_DEVICE_ID is (
        "via_device_id" in getattr(DeviceInfo, "__optional_keys__", ())
    )
