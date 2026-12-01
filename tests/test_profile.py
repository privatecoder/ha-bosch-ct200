"""System profile: rules, registry hide/show and the options flow."""
from __future__ import annotations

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

from custom_components.bosch.config_flow import BoschOptionsFlow
from custom_components.bosch.const import DOMAIN, GATEWAY
from custom_components.bosch.profile import (
    DEFAULT_OPTIONS,
    NEW_ENTRY_OPTIONS,
    REASON_EXTERNAL_VALVES,
    REASON_INSTANT_DHW,
    REASON_NO_WINDOW_DETECTION,
    apply_profile,
    build_rules,
    profile_hidden_entities,
    resolve_dhw_system,
    resolve_window_support,
    rules_for_gateway,
)

U = "uuid-1"
STORAGE_KEYS = [
    "extra_dhw",
    "extra_dhw_duration",
    "temp_high",
    "thermal_disinfect_state",
    "thermal_disinfect_weekday",
    "thermal_disinfect_time",
    "thermal_disinfect_last_result",
]
WINDOW_IDS = [
    f"{U}zn1_window_detection",
    f"{U}zn1_window_detection_enabled",
    f"{U}zn1_window_open",
    f"{U}_system_window_detection",
    f"{U}_system_window_detection_duration",
    f"{U}_system_window_detection_temperature",
]
# Core entities that no profile may hide.
CORE_IDS = [
    f"{U}zn1",  # zone climate
    f"{U}dhw1_operation_mode",
    f"{U}dhw1_actual_temp",
    f"{U}dhw1_hot_water_system",
    f"{U}hc1_heat_curve_min",
    f"{U}hc1_supply_temp_setpoint",
    f"{U}hc1_boost_mode",
    f"{U}_system_outdoor_temperature",
    f"{U}_hs1_actual_supply_temperature",
    f"{U}zn1_manual_temp_heating",
]


def _rules(options, detected="instant"):
    return build_rules(U, options, zone_ids=["zn1"], dhw_circuits=[("dhw1", detected)])


def _hidden(rules, unique_id):
    return rules.decide(unique_id)[0]


@pytest.mark.parametrize(
    ("option", "detected", "expected"),
    [
        ("auto", "instant", "instant"),
        ("auto", "storage", None),  # never inferred
        ("auto", None, None),
        ("storage", "instant", "storage"),  # manual choice wins
        ("instant", None, "instant"),
        ("none", "instant", "none"),
    ],
)
def test_resolve_dhw_system(option, detected, expected):
    assert resolve_dhw_system(option, detected) == expected


@pytest.mark.parametrize(
    ("option", "valves", "expected"),
    [
        ("from_profile", "external", False),
        ("from_profile", "bosch", True),
        ("from_profile", "mixed", True),
        ("from_profile", "unknown", None),
        ("supported", "external", True),
        ("unsupported", "bosch", False),
    ],
)
def test_resolve_window_support(option, valves, expected):
    assert resolve_window_support(option, valves) is expected


def test_this_installation_profile():
    """Combi boiler + Homematic room valves: storage, valve and window entities hidden."""
    rules = _rules({"room_valves": "external"})

    for key in STORAGE_KEYS:
        assert rules.decide(f"{U}dhw1_{key}") == (True, REASON_INSTANT_DHW)
    assert rules.decide(f"{U}zn1_valve_position") == (True, REASON_EXTERNAL_VALVES)
    for unique_id in WINDOW_IDS:
        assert rules.decide(unique_id) == (True, REASON_NO_WINDOW_DETECTION)
    for unique_id in CORE_IDS:
        assert _hidden(rules, unique_id) is False


def test_defaults_hide_only_confirmed_instant_dhw():
    rules = _rules({})

    for key in STORAGE_KEYS:
        assert _hidden(rules, f"{U}dhw1_{key}") is True
    for unique_id in [f"{U}zn1_valve_position", *WINDOW_IDS, *CORE_IDS]:
        assert _hidden(rules, unique_id) is False


def test_storage_keeps_dhw_entities():
    rules = _rules({"dhw_system": "storage"})
    for key in STORAGE_KEYS:
        assert _hidden(rules, f"{U}dhw1_{key}") is False


def test_no_dhw_hides_every_dhw_entity():
    rules = _rules({"dhw_system": "none"})
    for unique_id in [f"{U}dhw1_{k}" for k in [*STORAGE_KEYS, "operation_mode", "actual_temp"]]:
        assert _hidden(rules, unique_id) is True
    assert _hidden(rules, f"{U}zn1") is False


def test_auto_dhw_without_detection_leaves_entries_unchanged():
    """A missing hotWaterSystem read must not flip visibility."""
    rules = _rules({}, detected=None)
    for key in STORAGE_KEYS:
        assert _hidden(rules, f"{U}dhw1_{key}") is None


@pytest.mark.parametrize("valves", ["bosch", "mixed", "unknown"])
def test_bosch_or_unknown_valves_keep_valve_and_window_entities(valves):
    rules = _rules({"room_valves": valves})
    for unique_id in [f"{U}zn1_valve_position", *WINDOW_IDS]:
        assert _hidden(rules, unique_id) is False


def test_window_override_supported_with_external_valves():
    rules = _rules({"room_valves": "external", "window_detection": "supported"})
    assert _hidden(rules, f"{U}zn1_valve_position") is True
    for unique_id in WINDOW_IDS:
        assert _hidden(rules, unique_id) is False


def test_defaults():
    assert DEFAULT_OPTIONS["view"] == "full"
    assert NEW_ENTRY_OPTIONS["view"] == "profile"


def _gateway(detected="instant", fresh=True):
    dhw = SimpleNamespace(
        id="dhw1",
        hot_water_system=detected,
        source_path=lambda attr: "/dhwCircuits/dhw1/hotWaterSystem",
    )
    return SimpleNamespace(
        zones=[SimpleNamespace(id="zn1")],
        dhw_circuits=[dhw],
        is_path_fresh=lambda path: fresh,
    )


def test_rules_for_gateway_full_view_is_none():
    assert rules_for_gateway(U, {"view": "full"}, _gateway()) is None
    assert rules_for_gateway(U, {}, _gateway()) is None


def test_rules_for_gateway_ignores_stale_detection():
    rules = rules_for_gateway(U, {"view": "profile"}, _gateway(fresh=False))
    assert _hidden(rules, f"{U}dhw1_temp_high") is None
    rules = rules_for_gateway(U, {"view": "profile"}, _gateway(fresh=True))
    assert _hidden(rules, f"{U}dhw1_temp_high") is True


# ---------------------------------------------------------------------------
# Registry application (real in-memory entity registry)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def registry_hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    for module in (fr, ar, lr, cr, dr, er):
        await module.async_load(hass)
    hass.config_entries = MagicMock()  # entries "exist"
    yield hass
    await hass.async_stop(force=True)


def _register(registry, domain, unique_id, entry_id="entry-1"):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.pref_disable_new_entities = False
    return registry.async_get_or_create(domain, DOMAIN, unique_id, config_entry=entry)


def _hidden_by(registry, entity_id):
    return registry.async_get(entity_id).hidden_by


@pytest.mark.asyncio
async def test_apply_profile_hides_and_restores_only_its_own(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    mode = _register(registry, "sensor", f"{U}dhw1_operation_mode")
    user_hidden = _register(registry, "sensor", f"{U}dhw1_thermal_disinfect_state")
    registry.async_update_entity(user_hidden.entity_id, hidden_by=er.RegistryEntryHider.USER)
    other_entry = _register(registry, "number", f"{U}dhw1_extra_dhw_duration", entry_id="other")
    rules = _rules({})

    changed = apply_profile(registry, "entry-1", rules)

    assert changed["hidden"] == [temp_high.entity_id]
    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.INTEGRATION
    assert registry.async_get(temp_high.entity_id).disabled_by is None  # keeps recording
    assert _hidden_by(registry, mode.entity_id) is None
    assert _hidden_by(registry, user_hidden.entity_id) is er.RegistryEntryHider.USER
    assert _hidden_by(registry, other_entry.entity_id) is None
    assert profile_hidden_entities(registry, "entry-1") == [temp_high.entity_id]

    # Idempotent.
    assert apply_profile(registry, "entry-1", rules) == {"hidden": [], "shown": [], "reasons": {}}

    # Full view restores only what the profile hid.
    changed = apply_profile(registry, "entry-1", None)
    assert changed["shown"] == [temp_high.entity_id]
    assert _hidden_by(registry, temp_high.entity_id) is None
    assert _hidden_by(registry, user_hidden.entity_id) is er.RegistryEntryHider.USER


@pytest.mark.asyncio
async def test_full_view_start_does_not_touch_foreign_integration_hidden(registry_hass):
    """An entity hidden by the integration before the profile existed stays hidden."""
    registry = er.async_get(registry_hass)
    boiler = _register(registry, "sensor", f"{U}_hs1_actual_modulation")
    registry.async_update_entity(boiler.entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    registry.async_update_entity(temp_high.entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)

    assert apply_profile(registry, "entry-1", None) == {"hidden": [], "shown": [], "reasons": {}}
    # Profile view: both are not owned by the profile.
    apply_profile(registry, "entry-1", _rules({}))
    assert apply_profile(registry, "entry-1", None) == {"hidden": [], "shown": [], "reasons": {}}
    assert _hidden_by(registry, boiler.entity_id) is er.RegistryEntryHider.INTEGRATION
    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.INTEGRATION


@pytest.mark.asyncio
async def test_user_unhide_survives_reapply(registry_hass):
    """Un-hiding a profile entity sticks while the profile decision is unchanged."""
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    rules = _rules({})
    apply_profile(registry, "entry-1", rules)
    registry.async_update_entity(temp_high.entity_id, hidden_by=None)

    assert apply_profile(registry, "entry-1", rules) == {"hidden": [], "shown": [], "reasons": {}}
    assert _hidden_by(registry, temp_high.entity_id) is None


@pytest.mark.asyncio
async def test_user_rehidden_entity_not_unhidden_by_full_view(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    apply_profile(registry, "entry-1", _rules({}))
    registry.async_update_entity(temp_high.entity_id, hidden_by=er.RegistryEntryHider.USER)

    apply_profile(registry, "entry-1", None)

    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.USER


@pytest.mark.asyncio
async def test_apply_profile_undecided_keeps_state(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    apply_profile(registry, "entry-1", _rules({}))

    apply_profile(registry, "entry-1", _rules({}, detected=None))

    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.INTEGRATION


@pytest.mark.asyncio
async def test_switching_valves_to_unknown_reverts_profile_window_hides(registry_hass):
    """'Unknown' valves is a deliberate choice: profile-owned window hides are undone."""
    registry = er.async_get(registry_hass)
    window = _register(registry, "switch", f"{U}_system_window_detection")
    apply_profile(registry, "entry-1", _rules({"room_valves": "external"}))
    assert _hidden_by(registry, window.entity_id) is er.RegistryEntryHider.INTEGRATION

    apply_profile(registry, "entry-1", _rules({"room_valves": "unknown"}))

    assert _hidden_by(registry, window.entity_id) is None


# ---------------------------------------------------------------------------
# Late DHW detection and option changes through the setup hooks
# ---------------------------------------------------------------------------


def _hook_env(registry_hass, gateway, options):
    import custom_components.bosch as integration

    entry = SimpleNamespace(
        entry_id="entry-1",
        data={"uuid": U},
        options=options,
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value="unsub-entry"),
    )
    coordinator = MagicMock()
    coordinator.async_add_listener = MagicMock(return_value="unsub-coord")
    registry_hass.data[DOMAIN] = {U: {GATEWAY: gateway}}
    return integration, entry, coordinator


@pytest.mark.asyncio
async def test_late_dhw_detection_hides_once_without_reload(registry_hass):
    """missing -> fresh instant -> missing: hidden exactly once on the poll."""
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    gateway = _gateway(detected=None, fresh=False)
    integration, entry, coordinator = _hook_env(registry_hass, gateway, {"view": "profile"})

    integration._async_setup_profile(registry_hass, entry, coordinator)
    assert _hidden_by(registry, temp_high.entity_id) is None
    listener = coordinator.async_add_listener.call_args.args[0]
    entry.async_on_unload.assert_any_call("unsub-coord")

    gateway.dhw_circuits[0].hot_water_system = "instant"
    gateway.is_path_fresh = lambda path: True
    listener()
    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.INTEGRATION

    registry.async_update_entity(temp_high.entity_id, hidden_by=None)  # user un-hides
    gateway.is_path_fresh = lambda path: False
    listener()
    gateway.is_path_fresh = lambda path: True
    listener()  # same classification again: no re-apply
    assert _hidden_by(registry, temp_high.entity_id) is None


@pytest.mark.asyncio
async def test_entry_listener_only_acts_on_option_changes(registry_hass):
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    integration, entry, coordinator = _hook_env(registry_hass, _gateway(), {"view": "full"})
    integration._async_setup_profile(registry_hass, entry, coordinator)

    # Token update: options unchanged -> nothing happens.
    entry.data = {"uuid": U, "access_token": "new"}
    await integration._async_entry_updated(registry_hass, entry)
    assert _hidden_by(registry, temp_high.entity_id) is None

    entry.options = {"view": "profile"}
    await integration._async_entry_updated(registry_hass, entry)
    assert _hidden_by(registry, temp_high.entity_id) is er.RegistryEntryHider.INTEGRATION


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------


def _options_flow(options, hot_water_system="instant", fresh=True, confirmed=None):
    entry = SimpleNamespace(options=options, data={"uuid": U}, entry_id="entry-1")

    class _Flow(BoschOptionsFlow):
        # OptionsFlow.config_entry is resolved via the flow manager in HA.
        config_entry = entry

        def _hidden_by_profile(self):
            return "-"

        def _preview(self, options):
            return None

    flow = _Flow()
    gateway = _gateway(detected=hot_water_system, fresh=fresh)
    data = {GATEWAY: gateway}
    if confirmed is not None:
        data["profile_state"] = {"confirmed_dhw": confirmed}
    flow.hass = SimpleNamespace(data={DOMAIN: {U: data}})
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fresh", "confirmed", "expected"),
    [
        (True, None, ("instant", "—")),
        (False, None, ("—", "—")),
        (False, {"dhw1": "instant"}, ("—", "instant")),
    ],
)
async def test_options_flow_detection_text(fresh, confirmed, expected):
    flow = _options_flow({}, fresh=fresh, confirmed=confirmed)
    result = await flow.async_step_init()
    placeholders = result["description_placeholders"]
    assert (placeholders["detected_dhw"], placeholders["last_dhw"]) == expected


@pytest.mark.asyncio
async def test_options_flow_shows_defaults_and_detection():
    flow = _options_flow({})
    result = await flow.async_step_init()

    assert result["type"] == "form"
    assert result["description_placeholders"] == {
        "detected_dhw": "instant",
        "last_dhw": "—",
        "hidden": "-",
    }
    defaults = {str(key): key.default() for key in result["data_schema"].schema}
    assert defaults == {
        "view": "full",
        "dhw_system": "auto",
        "room_valves": "unknown",
        "window_detection": "from_profile",
    }


@pytest.mark.asyncio
async def test_options_flow_saves_merged_options():
    flow = _options_flow({"view": "full", "something_else": 1})
    result = await flow.async_step_init(
        {
            "view": "profile",
            "dhw_system": "auto",
            "room_valves": "external",
            "window_detection": "from_profile",
        }
    )

    assert result["type"] == "create_entry"
    assert result["data"] == {
        "view": "profile",
        "dhw_system": "auto",
        "room_valves": "external",
        "window_detection": "from_profile",
        "something_else": 1,
    }


@pytest.mark.asyncio
async def test_profile_reapplied_only_when_needed(registry_hass, monkeypatch):
    """Token update, stale or repeated DHW type: no call; new type / options: one call."""
    gateway = _gateway(detected=None, fresh=False)
    integration, entry, coordinator = _hook_env(registry_hass, gateway, {"view": "profile"})
    integration._async_setup_profile(registry_hass, entry, coordinator)
    listener = coordinator.async_add_listener.call_args.args[0]
    real_apply = integration._async_apply_profile
    spy = MagicMock(side_effect=real_apply)
    monkeypatch.setattr(integration, "_async_apply_profile", spy)

    entry.data = {"uuid": U, "access_token": "new"}  # token update
    await integration._async_entry_updated(registry_hass, entry)
    listener()  # still no fresh DHW type
    assert spy.call_count == 0

    gateway.dhw_circuits[0].hot_water_system = "instant"
    gateway.is_path_fresh = lambda path: True
    listener()  # first fresh type
    assert spy.call_count == 1

    listener()  # same type again
    gateway.is_path_fresh = lambda path: False
    listener()  # stale
    assert spy.call_count == 1

    entry.options = {"view": "profile", "room_valves": "external"}
    await integration._async_entry_updated(registry_hass, entry)
    assert spy.call_count == 2


@pytest.mark.asyncio
async def test_options_flow_previews_changes_before_saving(registry_hass):
    """A selection that changes visibility needs a confirmation; nothing is written before."""
    registry = er.async_get(registry_hass)
    temp_high = _register(registry, "number", f"{U}dhw1_temp_high")
    valve = _register(registry, "sensor", f"{U}zn1_valve_position")
    entry = SimpleNamespace(options={"view": "full"}, data={"uuid": U}, entry_id="entry-1")

    class _Flow(BoschOptionsFlow):
        config_entry = entry

    flow = _Flow()
    flow.hass = registry_hass
    registry_hass.data[DOMAIN] = {U: {GATEWAY: _gateway()}}

    result = await flow.async_step_init(
        {
            "view": "profile",
            "dhw_system": "auto",
            "room_valves": "external",
            "window_detection": "from_profile",
        }
    )

    assert result["type"] == "form"
    assert result["step_id"] == "confirm"
    hide = result["description_placeholders"]["hide"]
    assert temp_high.entity_id in hide and valve.entity_id in hide
    assert REASON_INSTANT_DHW in hide
    assert _hidden_by(registry, temp_high.entity_id) is None  # preview only

    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    assert result["data"]["view"] == "profile"


@pytest.mark.asyncio
async def test_options_flow_saves_directly_without_visibility_change(registry_hass):
    _register(er.async_get(registry_hass), "number", f"{U}dhw1_temp_high")
    entry = SimpleNamespace(options={"view": "full"}, data={"uuid": U}, entry_id="entry-1")

    class _Flow(BoschOptionsFlow):
        config_entry = entry

    flow = _Flow()
    flow.hass = registry_hass
    registry_hass.data[DOMAIN] = {U: {GATEWAY: _gateway()}}

    result = await flow.async_step_init(
        {"view": "full", "dhw_system": "auto", "room_valves": "external",
         "window_detection": "from_profile"}
    )
    assert result["type"] == "create_entry"
