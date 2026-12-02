"""Entity scope: which optional feature groups the integration creates.

The options pick a preset (or a custom set) of feature groups. Entities of a
group that is not selected are not created, their registry entries are
removed (Home Assistant restores entity ID and settings if the group is
selected again) and their PointT paths are not polled. Core entities (zone
climate and temperatures, heating curve and supply, DHW mode and temperature,
boiler data, outdoor/indoor temperature) are always created.
"""
from __future__ import annotations

from collections.abc import Iterable
import re

OPT_PRESET = "preset"
OPT_GROUPS = "groups"

GROUP_DHW_STORAGE = "dhw_storage"
GROUP_BOSCH_VALVES = "bosch_valves"
GROUP_WINDOW_DETECTION = "window_detection"
GROUP_CLOCK_PROGRAM = "clock_program"
GROUP_BOOST = "boost"
GROUP_NIGHT_SUWI = "night_summer_winter"
GROUP_AWAY = "away"
GROUP_CONTROL_UNIT = "control_unit"
GROUP_DIAGNOSTICS = "diagnostics"

ALL_GROUPS = [
    GROUP_DHW_STORAGE,
    GROUP_BOSCH_VALVES,
    GROUP_WINDOW_DETECTION,
    GROUP_CLOCK_PROGRAM,
    GROUP_BOOST,
    GROUP_NIGHT_SUWI,
    GROUP_AWAY,
    GROUP_CONTROL_UNIT,
    GROUP_DIAGNOSTICS,
]

# Members per group: (kind, key). kind is zone / heating_circuit / dhw /
# system; key is the entity key used in the unique ID.
GROUP_MEMBERS: dict[str, tuple[tuple[str, str], ...]] = {
    GROUP_DHW_STORAGE: (
        ("dhw", "extra_dhw"),
        ("dhw", "extra_dhw_duration"),
        ("dhw", "temp_high"),
        ("dhw", "thermal_disinfect_state"),
        ("dhw", "thermal_disinfect_weekday"),
        ("dhw", "thermal_disinfect_time"),
        ("dhw", "thermal_disinfect_last_result"),
    ),
    GROUP_BOSCH_VALVES: (("zone", "valve_position"),),
    GROUP_WINDOW_DETECTION: (
        ("zone", "window_detection"),
        ("zone", "window_detection_enabled"),
        ("zone", "window_open"),
        ("system", "window_detection"),
        ("system", "window_detection_duration"),
        ("system", "window_detection_temperature"),
    ),
    GROUP_CLOCK_PROGRAM: (
        ("zone", "clock_program"),
        ("zone", "clock_override_temp"),
        ("zone", "next_setpoint_temp"),
        ("zone", "time_to_next_setpoint"),
        ("zone", "optimum_start_active"),
        ("zone", "optimum_start_heatup_rate"),
        ("heating_circuit", "setpoint_optimization"),
    ),
    GROUP_BOOST: (
        ("heating_circuit", "boost_mode"),
        ("heating_circuit", "boost_remaining_time"),
        ("heating_circuit", "boost_duration"),
        ("heating_circuit", "boost_temperature"),
    ),
    GROUP_NIGHT_SUWI: (
        ("heating_circuit", "night_switch_mode"),
        ("heating_circuit", "night_threshold"),
        ("heating_circuit", "suwi_switch_mode"),
        ("heating_circuit", "suwi_threshold"),
        ("heating_circuit", "operating_season"),
    ),
    GROUP_AWAY: (
        ("system", "away_mode"),
        ("system", "auto_away"),
        ("system", "away_temperature"),
    ),
    GROUP_CONTROL_UNIT: (
        ("system", "child_lock"),
        ("system", "notification_light"),
        ("system", "pir_sensitivity"),
        ("system", "splash_screen"),
        ("system", "temperature_offset"),
    ),
    GROUP_DIAGNOSTICS: (
        ("system", "indoor_chip_temperature"),
        ("system", "indoor_pcb_temperature"),
    ),
}

GROUP_OF: dict[tuple[str, str], str] = {
    member: group for group, members in GROUP_MEMBERS.items() for member in members
}

# PointT paths of system entities (zone/HC/DHW paths come from the wrappers).
SYSTEM_PATHS: dict[str, str] = {
    "window_detection": "/system/openWindowDetection/enabled",
    "window_detection_duration": "/system/openWindowDetection/duration",
    "window_detection_temperature": "/system/openWindowDetection/temperature",
    "away_mode": "/system/awayMode/enabled",
    "auto_away": "/system/autoAway/enabled",
    "away_temperature": "/system/awayMode/temperature",
    "child_lock": "/devices/device1/thermostat/childLock/enabled",
    "notification_light": "/gateway/notificationLight/enabled",
    "pir_sensitivity": "/gateway/pirSensitivity",
    "splash_screen": "/gateway/ui/splashScreen",
    "temperature_offset": "/system/sensors/temperatures/offset",
    "indoor_chip_temperature": "/system/sensors/temperatures/indoorChip",
    "indoor_pcb_temperature": "/system/sensors/temperatures/indoorPCB",
}

PRESET_ALL = "all"
PRESET_COMBI_EXTERNAL = "combi_external_rooms"
PRESET_STORAGE_BOSCH = "storage_bosch_valves"
PRESET_CUSTOM = "custom"
PRESETS: dict[str, list[str]] = {
    PRESET_ALL: list(ALL_GROUPS),
    # Combi boiler (instantaneous DHW), room valves driven by another system.
    PRESET_COMBI_EXTERNAL: [
        GROUP_CLOCK_PROGRAM,
        GROUP_BOOST,
        GROUP_NIGHT_SUWI,
        GROUP_AWAY,
        GROUP_CONTROL_UNIT,
    ],
    # DHW storage tank, Bosch thermostatic valves.
    PRESET_STORAGE_BOSCH: [g for g in ALL_GROUPS if g != GROUP_DIAGNOSTICS],
}
PRESET_OPTIONS = [PRESET_COMBI_EXTERNAL, PRESET_STORAGE_BOSCH, PRESET_ALL, PRESET_CUSTOM]
DEFAULT_PRESET = PRESET_ALL


def enabled_groups(options: dict | None) -> set[str]:
    """Return the selected feature groups (all groups without options)."""
    options = options or {}
    groups = options.get(OPT_GROUPS)
    if groups is None:
        groups = PRESETS.get(options.get(OPT_PRESET, DEFAULT_PRESET), ALL_GROUPS)
    return {group for group in groups if group in GROUP_MEMBERS}


def is_enabled(options: dict | None, kind: str, key: str) -> bool:
    """True if the entity (kind, key) is created with these options."""
    group = GROUP_OF.get((kind, key))
    return group is None or group in enabled_groups(options)


def _members(groups: Iterable[str]) -> list[tuple[str, str]]:
    return [member for group in groups for member in GROUP_MEMBERS[group]]


def excluded_unique_ids(uuid: str, options: dict | None, gateway) -> set[str]:
    """Unique IDs of all entities of the groups that are not selected."""
    disabled = set(ALL_GROUPS) - enabled_groups(options)
    result: set[str] = set()
    for kind, key in _members(disabled):
        if kind == "system":
            result.add(f"{uuid}_system_{key}")
            continue
        objects = {
            "zone": gateway.zones,
            "heating_circuit": gateway.rest_heating_circuits,
            "dhw": gateway.dhw_circuits,
        }[kind]
        result.update(f"{uuid}{obj.id}_{key}" for obj in objects)
    return result


def _paths(members: Iterable[tuple[str, str]], gateway) -> set[str]:
    paths: set[str] = set()
    for kind, key in members:
        if kind == "system":
            if key in SYSTEM_PATHS:
                paths.add(SYSTEM_PATHS[key])
            continue
        objects = {
            "zone": gateway.zones,
            "heating_circuit": gateway.rest_heating_circuits,
            "dhw": gateway.dhw_circuits,
        }[kind]
        for obj in objects:
            path = obj.source_path(key)
            if path:
                paths.add(path)
    return paths


def excluded_paths(options: dict | None, gateway) -> set[str]:
    """PointT paths only used by entities of groups that are not selected."""
    enabled = enabled_groups(options)
    disabled = set(ALL_GROUPS) - enabled
    if not disabled:
        return set()
    still_used = _paths(_members(enabled), gateway)
    return _paths(_members(disabled), gateway) - still_used


def in_scope(config_entry, gateway, entities: list) -> list:
    """Drop entities of feature groups that are not selected.

    Uses the options the running setup applied (also for polling), so all
    platforms of one setup agree even if the options change meanwhile.
    """
    options = getattr(gateway, "scope_options", None)
    if not isinstance(options, dict):
        options = dict(config_entry.options)
    excluded = excluded_unique_ids(config_entry.data["uuid"], options, gateway)
    return [entity for entity in entities if entity.unique_id not in excluded]


def member_of_unique_id(uuid: str, unique_id: str) -> tuple[str, str] | None:
    """Return (kind, key) of a group member unique ID of this gateway, else None.

    Works on registry data alone (no loaded gateway needed).
    """
    if not unique_id.startswith(uuid):
        return None
    rest = unique_id[len(uuid):]
    if rest.startswith("_system_"):
        member = ("system", rest[len("_system_"):])
        return member if member in GROUP_OF else None
    match = re.fullmatch(r"(zn|hc|dhw)\d+_(.+)", rest)
    if not match:
        return None
    kind = {"zn": "zone", "hc": "heating_circuit", "dhw": "dhw"}[match.group(1)]
    member = (kind, match.group(2))
    return member if member in GROUP_OF else None


def is_unique_id_excluded(uuid: str, unique_id: str, options: dict | None) -> bool:
    """True if the entity belongs to a feature group that is not selected."""
    member = member_of_unique_id(uuid, unique_id)
    return member is not None and GROUP_OF[member] not in enabled_groups(options)
