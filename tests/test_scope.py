"""Entity scope: presets, feature groups, polling exclusion and registry cleanup."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr

import custom_components.bosch as integration
from custom_components.bosch import number as number_platform
from custom_components.bosch import select as select_platform
from custom_components.bosch import sensor as sensor_platform
from custom_components.bosch import switch as switch_platform
from custom_components.bosch import time as time_platform
from custom_components.bosch.config_flow import BoschOptionsFlow
from custom_components.bosch.const import COORDINATOR, DOMAIN, GATEWAY
from custom_components.bosch.rest_dhw_circuit import RestDhwCircuit
from custom_components.bosch.rest_heating_circuit import RestHeatingCircuit
from custom_components.bosch.rest_zone import RestZone
from custom_components.bosch.scope import (
    ALL_GROUPS,
    GROUP_MEMBERS,
    PRESETS,
    enabled_groups,
    excluded_paths,
    excluded_unique_ids,
    is_enabled,
)

U = "uuid-1"


def _gateway():
    client = MagicMock()
    gateway = SimpleNamespace(
        zones=[RestZone(client=client, zone_id="zn1", device_id="123456789")],
        rest_heating_circuits=[RestHeatingCircuit(client=client, hc_id="hc1", device_id="123456789")],
        dhw_circuits=[RestDhwCircuit(client=client, dhw_id="dhw1", device_id="123456789")],
        heat_sources=[],
        heating_circuits=[],
        device_model="Bosch",
        device_type="CT200",
        firmware="x",
        system_cache={},
        is_path_fresh=lambda path: True,
        set_resource_value=AsyncMock(return_value=True),
    )
    return gateway


async def _all_entities(options, scope_options=None):
    """Unique IDs created by the platforms that depend on the scope."""
    gateway = _gateway()
    gateway.scope_options = scope_options
    hass = MagicMock()
    hass.data = {DOMAIN: {U: {COORDINATOR: MagicMock(), GATEWAY: gateway}}}
    entry = SimpleNamespace(data={"uuid": U}, options=options, entry_id="entry-1")
    added = []
    for platform in (number_platform, select_platform, sensor_platform, switch_platform, time_platform):
        await platform.async_setup_entry(hass, entry, added.extend)
    return {entity.unique_id for entity in added}, gateway


def test_defaults_and_presets():
    assert enabled_groups(None) == set(ALL_GROUPS)
    assert enabled_groups({}) == set(ALL_GROUPS)
    assert enabled_groups({"preset": "combi_external_rooms"}) == set(PRESETS["combi_external_rooms"])
    # Explicit groups win over the preset.
    assert enabled_groups({"preset": "all", "groups": ["boost"]}) == {"boost"}
    assert enabled_groups({"groups": ["boost", "nonsense"]}) == {"boost"}
    assert is_enabled({"groups": []}, "zone", "manual_temp_heating")  # core
    assert not is_enabled({"groups": []}, "dhw", "temp_high")


@pytest.mark.asyncio
async def test_every_group_member_is_a_real_entity():
    """The group table matches the entities the platforms create."""
    created, gateway = await _all_entities({})
    all_members = excluded_unique_ids(U, {"groups": []}, gateway)
    assert all_members <= created
    assert len(all_members) == sum(
        len(members) for members in GROUP_MEMBERS.values()
    )  # one zone/HC/DHW circuit


@pytest.mark.asyncio
async def test_combi_external_preset_for_this_installation():
    created_all, _ = await _all_entities({})
    created, gateway = await _all_entities({"preset": "combi_external_rooms"})

    missing = created_all - created
    assert missing == excluded_unique_ids(U, {"preset": "combi_external_rooms"}, gateway)
    assert f"{U}dhw1_temp_high" in missing
    assert f"{U}dhw1_thermal_disinfect_time" in missing
    assert f"{U}zn1_valve_position" in missing
    assert f"{U}_system_window_detection" in missing
    assert f"{U}_system_indoor_chip_temperature" in missing
    # Core and selected groups stay.
    for unique_id in (
        f"{U}zn1_manual_temp_heating",
        f"{U}hc1_heat_curve_min",
        f"{U}dhw1_operation_mode",
        f"{U}dhw1_actual_temp",
        f"{U}_system_outdoor_temperature",
        f"{U}hc1_boost_mode",
        f"{U}_system_child_lock",
    ):
        assert unique_id in created


def test_excluded_paths_spare_shared_and_core_paths():
    gateway = _gateway()
    paths = excluded_paths({"groups": []}, gateway)
    assert "/dhwCircuits/dhw1/temperatureLevels/high" in paths
    assert "/zones/zn1/actualValvePosition" in paths
    assert "/system/openWindowDetection/enabled" in paths
    # Core paths are never excluded.
    for core in (
        "/zones/zn1/userMode",
        "/zones/zn1/temperatureActual",
        "/zones/zn1/manualTemperatureHeating",
        "/dhwCircuits/dhw1/hotWaterSystem",
        "/dhwCircuits/dhw1/operationMode",
        "/heatingCircuits/hc1/heatCurveMin",
        "/system/sensors/temperatures/outdoor_t1",
    ):
        assert core not in paths
    assert excluded_paths({}, gateway) == set()


# ---------------------------------------------------------------------------
# Registry cleanup and reload
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def registry_hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = MagicMock()
    # HA 2026.11+: the entity registry waits for the config entries.
    hass.config_entries.async_wait_initialized = AsyncMock()
    for module in (fr, ar, lr, cr, dr, er):
        if hasattr(module, "async_setup"):  # device registry, HA 2026.11+
            module.async_setup(hass)
        await module.async_load(hass)
    yield hass
    await hass.async_stop(force=True)


def _register(registry, domain, unique_id, entry_id="entry-1"):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.pref_disable_new_entities = False
    return registry.async_get_or_create(domain, DOMAIN, unique_id, config_entry=entry)


@pytest.mark.asyncio
async def test_unselected_entities_are_removed_and_restored(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    registry.async_update_entity(temp_high.entity_id, new_entity_id="number.my_storage_temp")
    mode = _register(registry, "sensor", f"{U}dhw1_operation_mode")
    other = _register(registry, "number", f"{U}dhw1_extra_dhw_duration", entry_id="other")
    registry_hass.data[DOMAIN] = {U: {GATEWAY: _gateway()}}
    entry = SimpleNamespace(
        entry_id="entry-1", data={"uuid": U}, options={"preset": "combi_external_rooms"}
    )

    integration._async_remove_out_of_scope_entities(registry_hass, entry)

    assert registry.async_get("number.my_storage_temp") is None
    assert registry.async_get(mode.entity_id) is not None
    assert registry.async_get(other.entity_id) is not None
    # Selecting the group again: HA restores the user's entity ID.
    restored = _register(registry, "number", f"{U}dhw1_temp_high")
    assert restored.entity_id == "number.my_storage_temp"


@pytest.mark.asyncio
async def test_entry_listener_reloads_only_on_option_change():
    hass = SimpleNamespace(
        data={DOMAIN: {U: {integration.OPTIONS_APPLIED: {"preset": "all"}}}},
        config_entries=SimpleNamespace(async_reload=AsyncMock()),
    )
    entry = SimpleNamespace(entry_id="entry-1", data={"uuid": U}, options={"preset": "all"})

    await integration._async_entry_updated(hass, entry)  # e.g. token update
    hass.config_entries.async_reload.assert_not_awaited()

    entry.options = {"preset": "custom", "groups": ["boost"]}
    await integration._async_entry_updated(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with("entry-1")


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_platforms_follow_the_options_the_setup_applied():
    """Options saved during a setup do not split one setup's entity scope.

    The setup's snapshot (also used for polling) wins over newer entry
    options; the newer ones arrive with the follow-up reload.
    """
    chip = f"{U}_system_indoor_chip_temperature"
    all_groups = {"preset": "all"}
    no_diagnostics = {"preset": "custom", "groups": [g for g in ALL_GROUPS if g != "diagnostics"]}

    created, _ = await _all_entities(no_diagnostics, scope_options=all_groups)
    assert chip in created
    created, _ = await _all_entities(all_groups, scope_options=no_diagnostics)
    assert chip not in created
    created, _ = await _all_entities(no_diagnostics)  # no snapshot: entry options
    assert chip not in created


def _flow(hass, options):
    entry = SimpleNamespace(options=options, data={"uuid": U}, entry_id="entry-1")

    class _Flow(BoschOptionsFlow):
        config_entry = entry

    flow = _Flow()
    flow.hass = hass
    return flow


@pytest.mark.asyncio
async def test_options_flow_preset_groups_confirm(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    gateway = _gateway()
    gateway.dhw_circuits[0]._hot_water_system = "instant"
    registry_hass.data[DOMAIN] = {U: {GATEWAY: gateway}}
    flow = _flow(registry_hass, {})

    result = await flow.async_step_init()
    assert result["step_id"] == "init"
    assert result["description_placeholders"] == {"detected_dhw": "instant"}

    result = await flow.async_step_init({"preset": "combi_external_rooms"})
    assert result["step_id"] == "groups"
    defaults = {str(key): key.default() for key in result["data_schema"].schema}
    assert sorted(defaults["groups"]) == sorted(PRESETS["combi_external_rooms"])

    result = await flow.async_step_groups({"groups": PRESETS["combi_external_rooms"]})
    assert result["step_id"] == "confirm"
    assert temp_high.entity_id in result["description_placeholders"]["removed"]
    assert registry.async_get(temp_high.entity_id) is not None  # preview only

    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    assert result["data"] == {
        "preset": "combi_external_rooms",
        "groups": [g for g in ALL_GROUPS if g in PRESETS["combi_external_rooms"]],
    }


@pytest.mark.asyncio
async def test_options_flow_changed_groups_become_custom(registry_hass):
    registry_hass.data[DOMAIN] = {U: {GATEWAY: _gateway()}}
    flow = _flow(registry_hass, {"preset": "all"})
    await flow.async_step_init({"preset": "all"})
    result = await flow.async_step_groups({"groups": ["boost", "away"]})
    assert result["description_placeholders"]["added"] == "–"
    result = await flow.async_step_confirm({})
    assert result["data"] == {"preset": "custom", "groups": ["boost", "away"]}


@pytest.mark.parametrize(
    ("unique_id", "member"),
    [
        (f"{U}dhw1_temp_high", ("dhw", "temp_high")),
        (f"{U}zn1_valve_position", ("zone", "valve_position")),
        (f"{U}hc1_boost_mode", ("heating_circuit", "boost_mode")),
        (f"{U}_system_child_lock", ("system", "child_lock")),
        (f"{U}_system_outdoor_temperature", None),  # core
        (f"{U}zn1", None),  # climate
        (f"{U}_hs1_flame", None),
        (f"other{U}dhw1_temp_high", None),
    ],
)
def test_member_of_unique_id(unique_id, member):
    from custom_components.bosch.scope import member_of_unique_id

    assert member_of_unique_id(U, unique_id) == member


@pytest.mark.asyncio
async def test_preview_without_loaded_gateway(registry_hass):
    """Removals are announced from the registry even if the integration is not loaded."""
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    registry.async_update_entity(temp_high.entity_id, new_entity_id="number.my_storage")
    registry_hass.data[DOMAIN] = {}
    flow = _flow(registry_hass, {"preset": "all"})
    await flow.async_step_init({"preset": "combi_external_rooms"})
    result = await flow.async_step_groups({"groups": PRESETS["combi_external_rooms"]})
    assert "number.my_storage" in result["description_placeholders"]["removed"]
    first = await flow.async_step_init()
    assert first["description_placeholders"] == {"detected_dhw": "–"}


@pytest.mark.asyncio
async def test_stale_dhw_type_not_shown_as_current(registry_hass):
    gateway = _gateway()
    gateway.dhw_circuits[0]._hot_water_system = "instant"
    gateway.is_path_fresh = lambda path: False
    registry_hass.data[DOMAIN] = {U: {GATEWAY: gateway}}
    result = await _flow(registry_hass, {}).async_step_init()
    assert result["description_placeholders"] == {"detected_dhw": "–"}


@pytest.mark.asyncio
async def test_old_home_assistant_keeps_registry_entries(registry_hass, monkeypatch):
    """Without HA's restore (before 2025.7) nothing is removed from the registry."""
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    monkeypatch.setattr(integration, "MAJOR_VERSION", 2025)
    monkeypatch.setattr(integration, "MINOR_VERSION", 6)
    entry = SimpleNamespace(
        entry_id="entry-1", data={"uuid": U}, options={"preset": "combi_external_rooms"}
    )

    integration._async_remove_out_of_scope_entities(registry_hass, entry)

    assert registry.async_get(temp_high.entity_id) is not None


@pytest.mark.asyncio
async def test_preview_for_entry_without_uuid_uses_gateway_id(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", "123456789dhw1_temp_high")
    registry_hass.data[DOMAIN] = {}
    entry = SimpleNamespace(
        options={"preset": "all"}, data={"uuid": None, "device_id": "123456789"}, entry_id="entry-1"
    )

    class _Flow(BoschOptionsFlow):
        config_entry = entry

    flow = _Flow()
    flow.hass = registry_hass
    await flow.async_step_init({"preset": "combi_external_rooms"})
    result = await flow.async_step_groups({"groups": PRESETS["combi_external_rooms"]})
    assert temp_high.entity_id in result["description_placeholders"]["removed"]
