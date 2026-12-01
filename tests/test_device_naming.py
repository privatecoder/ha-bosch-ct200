"""Device layout: one CT200 root device, translated sub-devices, legacy migration."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr

from custom_components.bosch.climate import RestBoschThermostat
from custom_components.bosch.const import DOMAIN
from custom_components.bosch.devices import async_migrate_devices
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
    )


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
        assert info["identifiers"] == {(DOMAIN, U)}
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
    assert zone_sensor.device_info["via_device"] == (DOMAIN, U)
    assert dhw_sensor.device_info["identifiers"] == {(DOMAIN, f"{U}_dhw1")}
    assert dhw_sensor.device_info["translation_placeholders"] == {"number": "1"}
    assert hc_number.device_info["identifiers"] == {(DOMAIN, f"{U}_hc1")}
    assert hc_number.device_info["translation_key"] == "heating_circuit"
    # Short entity names; the device name is prefixed by HA.
    assert hc_number.name == "Heating Curve Min"
    assert zone_sensor.name == "Valve Position"


def test_climate_is_named_after_its_zone_device():
    zone = _zone()
    entity = RestBoschThermostat(
        coordinator=MagicMock(), hass=MagicMock(), uuid=U, bosch_object=zone,
        gateway=_make_gateway(),
    )

    assert entity.name is None
    assert entity.unique_id == f"{U}zn1"
    assert entity.device_info["identifiers"] == {(DOMAIN, f"{U}_zn1")}


# ---------------------------------------------------------------------------
# Registry migration
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def registries(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    for module in (fr, ar, lr, cr, dr, er):
        await module.async_load(hass)
    hass.config_entries = MagicMock()
    yield hass
    await hass.async_stop(force=True)


def _entry():
    entry = MagicMock()
    entry.entry_id = "entry-1"
    return entry


@pytest.mark.asyncio
async def test_migration_converts_legacy_identifiers_and_keeps_device(registries):
    registry = dr.async_get(registries)
    area = ar.async_get(registries).async_create("Laundry")
    entry = _entry()
    root = registry.async_get_or_create(
        config_entry_id="entry-1", identifiers={(DOMAIN, U)}, name="Thermostat"
    )
    # Legacy: root referenced itself.
    registry.async_update_device(root.id, via_device_id=root.id)
    zone = registry.async_get_or_create(
        config_entry_id="entry-1",
        identifiers={(DOMAIN, "zn1", U)},
        name="Heating Zone: Living Room",
        via_device=(DOMAIN, U),
    )
    registry.async_update_device(zone.id, area_id=area.id, name_by_user="Waschküche")
    hc = registry.async_get_or_create(
        config_entry_id="entry-1", identifiers={(DOMAIN, "hc1", U)}, name="Heating Circuit (hc1)"
    )
    other = registry.async_get_or_create(
        config_entry_id="other-entry", identifiers={(DOMAIN, "zn1", "another-uuid")}, name="x"
    )

    assert async_migrate_devices(registry, entry.entry_id, U) == 3

    assert registry.async_get(root.id).via_device_id is None
    migrated = registry.async_get(zone.id)
    assert migrated.identifiers == {(DOMAIN, f"{U}_zn1")}
    assert migrated.area_id == area.id
    assert migrated.name_by_user == "Waschküche"
    assert registry.async_get(hc.id).identifiers == {(DOMAIN, f"{U}_hc1")}
    assert registry.async_get(other.id).identifiers == {(DOMAIN, "zn1", "another-uuid")}

    # Entities providing the new device info attach to the same device.
    again = registry.async_get_or_create(
        config_entry_id="entry-1",
        identifiers={(DOMAIN, f"{U}_zn1")},
        translation_key="zone",
        translation_placeholders={"name": "Living Room"},
        via_device=(DOMAIN, U),
    )
    assert again.id == zone.id
    assert len(dr.async_entries_for_config_entry(registry, "entry-1")) == 3

    # Idempotent (reload).
    assert async_migrate_devices(registry, entry.entry_id, U) == 0


@pytest.mark.asyncio
async def test_migration_skips_identifier_clash(registries):
    registry = dr.async_get(registries)
    legacy = registry.async_get_or_create(
        config_entry_id="entry-1", identifiers={(DOMAIN, "zn1", U)}, name="old"
    )
    new = registry.async_get_or_create(
        config_entry_id="entry-1", identifiers={(DOMAIN, f"{U}_zn1")}, name="new"
    )

    assert async_migrate_devices(registry, "entry-1", U) == 0
    assert registry.async_get(legacy.id).identifiers == {(DOMAIN, "zn1", U)}
    assert registry.async_get(new.id).identifiers == {(DOMAIN, f"{U}_zn1")}
