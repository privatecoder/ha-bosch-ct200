"""Renaming an entity ID re-adds the entity (HA 2026.11 regression).

Home Assistant re-adds an entity after its entity ID changed. On HA 2026.11
the device info is validated again in that step, from a core frame where
deprecated device registry parameters (``via_device``) raise. The test runs
the real registries and entity platform and fails on any deprecation report.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from types import MappingProxyType, SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import frame
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components.bosch.climate import RestBoschThermostat
from custom_components.bosch.const import DOMAIN
from custom_components.bosch.devices import root_device_info
from custom_components.bosch.rest_zone import RestZone

U = "uuid-1"


@pytest.mark.asyncio
async def test_renamed_zone_climate_is_added_again(tmp_path, monkeypatch):
    reports = []

    def _record(*args, **_kwargs):
        reports.append(args)

    # Any deprecation report (frame.report_usage, also where imported by name).
    import sys

    original_report_usage = frame.report_usage
    for module in list(sys.modules.values()):
        name = getattr(module, "__name__", "") or ""
        if name.startswith("homeassistant") and getattr(module, "report_usage", None) is original_report_usage:
            monkeypatch.setattr(module, "report_usage", _record)

    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    for module in (dr, er):
        if hasattr(module, "async_setup"):  # device registry, HA 2026.11+
            module.async_setup(hass)
    if hasattr(hass.config_entries, "async_wait_initialized"):
        monkeypatch.setattr(hass.config_entries, "async_wait_initialized", _noop)
    for module in (dr, er):
        await module.async_load(hass)

    entry = ConfigEntry(
        data={"uuid": U}, discovery_keys=MappingProxyType({}), domain=DOMAIN,
        entry_id="entry-1", minor_version=1, options={}, source="user",
        subentries_data=None, title="Bosch CT200", unique_id=U, version=1,
    )
    hass.config_entries._entries[entry.entry_id] = entry

    gateway = SimpleNamespace(device_type="CT200", firmware="x", is_path_fresh=lambda p: True)
    root = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **root_device_info(U, gateway)
    )
    gateway.root_device_id = root.id

    zone = RestZone(client=MagicMock(), zone_id="zn1", device_id="123456789")
    zone._current_temp = 19.5
    climate = RestBoschThermostat(
        coordinator=MagicMock(), hass=hass, uuid=U, bosch_object=zone, gateway=gateway
    )
    platform = EntityPlatform(
        hass=hass, logger=logging.getLogger(__name__), domain="climate",
        platform_name=DOMAIN, platform=None, scan_interval=timedelta(seconds=60),
        entity_namespace=None,
    )
    platform.config_entry = entry
    await platform.async_add_entities([climate])
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    old_id = registry.async_get_entity_id("climate", DOMAIN, f"{U}zn1")
    assert hass.states.get(old_id) is not None

    registry.async_update_entity(old_id, new_entity_id="climate.renamed_thermostat")
    await hass.async_block_till_done()

    assert hass.states.get(old_id) is None
    state = hass.states.get("climate.renamed_thermostat")
    assert state is not None
    assert state.attributes["current_temperature"] == 19.5  # public HA attribute
    zone_device = dr.async_get(hass).async_get(
        registry.async_get("climate.renamed_thermostat").device_id
    )
    assert zone_device.identifiers == {(DOMAIN, f"{U}_zn1")}
    assert zone_device.via_device_id == root.id
    assert reports == []

    await hass.async_stop(force=True)


async def _noop(*_args, **_kwargs):
    return None
