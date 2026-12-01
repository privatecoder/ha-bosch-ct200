"""DHW number ranges, placeholder handling and the disinfection time entity."""
from __future__ import annotations

from datetime import time as dt_time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr

from custom_components.bosch import number as number_platform
from custom_components.bosch import time as time_platform
from custom_components.bosch.const import COORDINATOR, DOMAIN, GATEWAY, NUMBER, TIME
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
        client=wrapper.client, dhw_id="dhw1", device_id="101426422", gateway_wrapper=wrapper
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


UID = "uuid-1dhw1_thermal_disinfect_time"


@pytest_asyncio.fixture
async def registry_hass(tmp_path):
    """A real HomeAssistant core with in-memory registries (no integration setup)."""
    hass = HomeAssistant(str(tmp_path))
    for module in (fr, ar, lr, cr, dr, er):
        await module.async_load(hass)
    yield hass
    await hass.async_stop(force=True)


def _old_number(registry, object_id="thermal_disinfect_time", **settings):
    entry = registry.async_get_or_create(
        NUMBER, DOMAIN, UID, suggested_object_id=object_id
    )
    if settings:
        entry = registry.async_update_entity(entry.entity_id, **settings)
    return entry


@pytest.mark.asyncio
async def test_migration_keeps_user_settings(registry_hass):
    registry = er.async_get(registry_hass)
    area = ar.async_get(registry_hass).async_create("Keller")
    old = _old_number(
        registry,
        object_id="legionellen_start",
        name="Legionellen-Start",
        icon="mdi:bacteria",
        area_id=area.id,
        aliases={"Desinfektion"},
        disabled_by=er.RegistryEntryDisabler.USER,
        hidden_by=er.RegistryEntryHider.USER,
    )

    time_platform._migrate_number_entity(registry, None, UID)

    assert registry.async_get(old.entity_id) is None
    new = registry.async_get("time.legionellen_start")
    assert new is not None and new.unique_id == UID
    assert new.name == "Legionellen-Start"
    assert new.icon == "mdi:bacteria"
    assert new.area_id == area.id
    assert new.aliases == {"Desinfektion"}
    assert new.disabled_by is er.RegistryEntryDisabler.USER
    assert new.hidden_by is er.RegistryEntryHider.USER


@pytest.mark.asyncio
async def test_migration_with_taken_entity_id_gets_suffix(registry_hass):
    registry = er.async_get(registry_hass)
    other = registry.async_get_or_create(
        TIME, "other", "x", suggested_object_id="thermal_disinfect_time"
    )
    _old_number(registry)

    time_platform._migrate_number_entity(registry, None, UID)

    assert registry.async_get(other.entity_id).platform == "other"
    assert registry.async_get_entity_id(TIME, DOMAIN, UID) == "time.thermal_disinfect_time_2"
    assert registry.async_get_entity_id(NUMBER, DOMAIN, UID) is None


@pytest.mark.asyncio
async def test_migration_keeps_existing_time_entry(registry_hass):
    registry = er.async_get(registry_hass)
    existing = registry.async_get_or_create(TIME, DOMAIN, UID)
    registry.async_update_entity(existing.entity_id, name="Mein Name")
    _old_number(registry, name="Alter Name")

    time_platform._migrate_number_entity(registry, None, UID)

    assert registry.async_get(existing.entity_id).name == "Mein Name"
    assert registry.async_get_entity_id(NUMBER, DOMAIN, UID) is None


@pytest.mark.asyncio
async def test_time_setup_migrates_once(registry_hass):
    """Full platform setup twice (reload): one time entity, no number left."""
    wrapper, _, _, _ = _make_wrapper()
    _, entry, _ = _setup_hass(wrapper)
    hass_data_source, _, _ = _setup_hass(wrapper)
    registry_hass.data[DOMAIN] = hass_data_source.data[DOMAIN]
    entry.entry_id = "entry-1"
    registry_hass.config_entries = MagicMock()  # the entry exists
    registry = er.async_get(registry_hass)
    _old_number(registry)

    for _ in range(2):
        added = []
        await time_platform.async_setup_entry(registry_hass, entry, added.extend)
        assert len(added) == 1

    entries = [e for e in registry.entities.values() if e.unique_id == UID]
    assert [(e.domain, e.entity_id) for e in entries] == [(TIME, "time.thermal_disinfect_time")]
    assert entries[0].config_entry_id == "entry-1"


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
async def test_migration_keeps_enabled_state_despite_disable_new_entities(registry_hass):
    """HA's 'disable new entities' preference must not disable an enabled entity."""
    registry = er.async_get(registry_hass)
    registry_hass.config_entries = MagicMock()
    entry = MagicMock()
    entry.entry_id = "entry-1"
    entry.pref_disable_new_entities = True
    old = _old_number(registry)
    assert old.disabled_by is None

    time_platform._migrate_number_entity(registry, entry, UID)

    new = registry.async_get(registry.async_get_entity_id(TIME, DOMAIN, UID))
    assert new.disabled_by is None


@pytest.mark.asyncio
async def test_migration_keeps_aliases_container(registry_hass):
    registry = er.async_get(registry_hass)
    old = _old_number(registry, aliases={"Legionellen", "Desinfektion"})

    time_platform._migrate_number_entity(registry, None, UID)

    new = registry.async_get(registry.async_get_entity_id(TIME, DOMAIN, UID))
    assert type(new.aliases) is type(old.aliases)
    assert new.aliases == old.aliases
