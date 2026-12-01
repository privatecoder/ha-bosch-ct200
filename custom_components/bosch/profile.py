"""System profile: which entities are irrelevant for the installed equipment.

The profile describes hardware facts the CT200 cannot report reliably (who
drives the room valves) or reports per DHW circuit (instantaneous vs. storage).
Runtime modes (manual/automatic, boost, night switch, ...) are NOT part of the
profile; they change at any time and must not hide entities.

The profile view only hides entities in the entity registry
(hidden_by=INTEGRATION). Hidden entities keep their state, history and
statistics. The profile only reverts what it hid itself and respects later
user changes (see apply_profile).
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import logging

from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

OPT_DHW_SYSTEM = "dhw_system"
OPT_ROOM_VALVES = "room_valves"
OPT_WINDOW_DETECTION = "window_detection"
OPT_VIEW = "view"

DHW_AUTO = "auto"
DHW_INSTANT = "instant"
DHW_STORAGE = "storage"
DHW_NONE = "none"
DHW_SYSTEM_OPTIONS = [DHW_AUTO, DHW_INSTANT, DHW_STORAGE, DHW_NONE]

VALVES_UNKNOWN = "unknown"
VALVES_EXTERNAL = "external"
VALVES_BOSCH = "bosch"
VALVES_MIXED = "mixed"
ROOM_VALVES_OPTIONS = [VALVES_UNKNOWN, VALVES_EXTERNAL, VALVES_BOSCH, VALVES_MIXED]

WINDOW_FROM_PROFILE = "from_profile"
WINDOW_SUPPORTED = "supported"
WINDOW_UNSUPPORTED = "unsupported"
WINDOW_DETECTION_OPTIONS = [WINDOW_FROM_PROFILE, WINDOW_SUPPORTED, WINDOW_UNSUPPORTED]

VIEW_FULL = "full"
VIEW_PROFILE = "profile"
VIEW_OPTIONS = [VIEW_FULL, VIEW_PROFILE]

DEFAULT_OPTIONS = {
    OPT_DHW_SYSTEM: DHW_AUTO,
    OPT_ROOM_VALVES: VALVES_UNKNOWN,
    OPT_WINDOW_DETECTION: WINDOW_FROM_PROFILE,
    # Existing installations keep the full view until the user opts in.
    OPT_VIEW: VIEW_FULL,
}
# New config entries start with the profile view.
NEW_ENTRY_OPTIONS = {**DEFAULT_OPTIONS, OPT_VIEW: VIEW_PROFILE}

# DHW entities (key suffixes) that only apply to a DHW storage tank:
# extra charge, its duration, the storage temperature level, thermal
# disinfection (CT200 metadata: used/available=false on instantaneous DHW).
STORAGE_ONLY_DHW_KEYS = (
    "extra_dhw",
    "extra_dhw_duration",
    "temp_high",
    "thermal_disinfect_state",
    "thermal_disinfect_weekday",
    "thermal_disinfect_time",
    "thermal_disinfect_last_result",
)
# Zone entities that report Bosch valve feedback.
BOSCH_VALVE_ZONE_KEYS = ("valve_position",)
# Zone and system entities of the Bosch open window detection (works with
# Bosch thermostatic valves only; a third-party window contact does not count).
WINDOW_ZONE_KEYS = ("window_detection", "window_detection_enabled", "window_open")
WINDOW_SYSTEM_KEYS = (
    "window_detection",
    "window_detection_duration",
    "window_detection_temperature",
)

REASON_INSTANT_DHW = "instantaneous DHW (combi boiler): no storage tank"
REASON_NO_DHW = "no DHW production"
REASON_EXTERNAL_VALVES = "room valves are driven by an external controller"
REASON_NO_WINDOW_DETECTION = "Bosch open window detection not supported"


def profile_options(options: dict | None) -> dict:
    """Return the options with defaults filled in."""
    return {**DEFAULT_OPTIONS, **(options or {})}


def resolve_dhw_system(option: str, detected: str | None) -> str | None:
    """Return instant/storage/none, or None when unknown.

    A manual choice wins. Automatic only recognizes the confirmed CT200 value
    `instant`; storage is never inferred from a missing or other value.
    """
    if option in (DHW_INSTANT, DHW_STORAGE, DHW_NONE):
        return option
    if detected == "instant":
        return DHW_INSTANT
    return None


def resolve_window_support(option: str, room_valves: str) -> bool | None:
    """Return whether Bosch window detection is supported (None = unknown)."""
    if option == WINDOW_SUPPORTED:
        return True
    if option == WINDOW_UNSUPPORTED:
        return False
    if room_valves == VALVES_EXTERNAL:
        return False
    if room_valves in (VALVES_BOSCH, VALVES_MIXED):
        return True
    return None


@dataclass(frozen=True)
class ProfileRules:
    """Unique IDs to hide (with reason) and unique IDs whose state is undecided."""

    hide: dict[str, str]
    undecided: frozenset[str]
    dhw_prefixes_hide: dict[str, str]
    dhw_prefixes_undecided: frozenset[str]

    def decide(self, unique_id: str) -> tuple[bool | None, str | None]:
        """Return (hide?, reason); hide=None means leave the entry unchanged."""
        if unique_id in self.hide:
            return True, self.hide[unique_id]
        for prefix, reason in self.dhw_prefixes_hide.items():
            if unique_id.startswith(prefix):
                return True, reason
        if unique_id in self.undecided or any(
            unique_id.startswith(prefix) for prefix in self.dhw_prefixes_undecided
        ):
            return None, None
        return False, None


def build_rules(
    uuid: str,
    options: dict | None,
    zone_ids: Iterable[str],
    dhw_circuits: Iterable[tuple[str, str | None]],
) -> ProfileRules:
    """Build the hide rules for one gateway.

    `dhw_circuits` yields (dhw_id, detected hotWaterSystem or None).
    """
    opts = profile_options(options)
    hide: dict[str, str] = {}
    undecided: set[str] = set()
    prefixes_hide: dict[str, str] = {}
    prefixes_undecided: set[str] = set()

    for dhw_id, detected in dhw_circuits:
        system = resolve_dhw_system(opts[OPT_DHW_SYSTEM], detected)
        if system == DHW_NONE:
            prefixes_hide[f"{uuid}{dhw_id}_"] = REASON_NO_DHW
        elif system == DHW_INSTANT:
            for key in STORAGE_ONLY_DHW_KEYS:
                hide[f"{uuid}{dhw_id}_{key}"] = REASON_INSTANT_DHW
        elif system is None and opts[OPT_DHW_SYSTEM] == DHW_AUTO:
            # Detection unavailable right now (e.g. cloud hiccup): keep the
            # last decision instead of flapping.
            for key in STORAGE_ONLY_DHW_KEYS:
                undecided.add(f"{uuid}{dhw_id}_{key}")

    zone_ids = list(zone_ids)
    if opts[OPT_ROOM_VALVES] == VALVES_EXTERNAL:
        for zone_id in zone_ids:
            for key in BOSCH_VALVE_ZONE_KEYS:
                hide[f"{uuid}{zone_id}_{key}"] = REASON_EXTERNAL_VALVES

    if resolve_window_support(opts[OPT_WINDOW_DETECTION], opts[OPT_ROOM_VALVES]) is False:
        for zone_id in zone_ids:
            for key in WINDOW_ZONE_KEYS:
                hide[f"{uuid}{zone_id}_{key}"] = REASON_NO_WINDOW_DETECTION
        for key in WINDOW_SYSTEM_KEYS:
            hide[f"{uuid}_system_{key}"] = REASON_NO_WINDOW_DETECTION

    return ProfileRules(
        hide=hide,
        undecided=frozenset(undecided),
        dhw_prefixes_hide=prefixes_hide,
        dhw_prefixes_undecided=frozenset(prefixes_undecided),
    )


# Per-entity bookkeeping in the entity registry (entity options), so the
# profile only ever reverts what it hid itself and respects later user changes.
PROFILE_OPTIONS_KEY = "bosch_profile"
DECISION_HIDE = "hide"
DECISION_SHOW = "show"


def apply_profile(
    registry: er.EntityRegistry,
    config_entry_id: str,
    rules: ProfileRules | None,
    *,
    dry_run: bool = False,
) -> dict:
    """Apply the profile decisions to this entry's entities.

    `rules=None` is the full view (every entity: show). Per entity the last
    applied decision and whether the profile itself set `hidden_by` are
    stored. Only a *changed* decision acts:

    - hide: hide if currently visible (and remember that the profile did it);
      an entity already hidden by someone else stays as is, not owned.
    - show: un-hide only if the profile hid it and it is still hidden by the
      integration.

    An unchanged decision does nothing, so a user who un-hides a profile
    entity keeps it visible; a first start in the full view is a no-op.
    Returns {"hidden": [...], "shown": [...]} entity IDs changed by this call
    and "reasons" {entity_id: reason} for the hidden ones. With `dry_run`
    nothing is written (preview).
    """
    changed = {"hidden": [], "shown": [], "reasons": {}}
    for entry in er.async_entries_for_config_entry(registry, config_entry_id):
        if rules is None:
            hide, reason = False, None
        else:
            hide, reason = rules.decide(entry.unique_id)
        if hide is None:
            continue
        decision = DECISION_HIDE if hide else DECISION_SHOW
        state = dict(entry.options.get(PROFILE_OPTIONS_KEY, {}))
        previous = state.get("decision", DECISION_SHOW)
        owned = bool(state.get("owned", False))
        if decision == previous:
            continue

        if decision == DECISION_HIDE:
            if entry.hidden_by is None:
                if not dry_run:
                    registry.async_update_entity(
                        entry.entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION
                    )
                    _LOGGER.info("Profile view: hiding %s (%s)", entry.entity_id, reason)
                owned = True
                changed["hidden"].append(entry.entity_id)
                changed["reasons"][entry.entity_id] = reason
            else:
                owned = False
        else:
            if owned and entry.hidden_by is er.RegistryEntryHider.INTEGRATION:
                if not dry_run:
                    registry.async_update_entity(entry.entity_id, hidden_by=None)
                    _LOGGER.info("Profile view: showing %s", entry.entity_id)
                changed["shown"].append(entry.entity_id)
            owned = False

        if dry_run:
            continue
        registry.async_update_entity_options(
            entry.entity_id,
            PROFILE_OPTIONS_KEY,
            {"decision": decision, "owned": owned},
        )
    return changed


def profile_hidden_entities(registry: er.EntityRegistry, config_entry_id: str) -> list[str]:
    """Entity IDs currently hidden by the profile (for the options dialog)."""
    return sorted(
        entry.entity_id
        for entry in er.async_entries_for_config_entry(registry, config_entry_id)
        if entry.options.get(PROFILE_OPTIONS_KEY, {}).get("owned")
        and entry.hidden_by is er.RegistryEntryHider.INTEGRATION
    )


def fresh_dhw_systems(gateway) -> dict[str, str | None]:
    """Return {dhw_id: hotWaterSystem} with None where the value is not fresh."""
    result: dict[str, str | None] = {}
    for dhw in gateway.dhw_circuits:
        source = dhw.source_path("hot_water_system")
        fresh = source is not None and gateway.is_path_fresh(source)
        value = dhw.hot_water_system if fresh else None
        result[dhw.id] = str(value) if value else None
    return result


def update_confirmed_dhw(confirmed: dict[str, str], gateway) -> bool:
    """Merge fresh DHW classifications into `confirmed`; True if any changed.

    A missing/stale value never removes a confirmed classification.
    """
    changed = False
    for dhw_id, value in fresh_dhw_systems(gateway).items():
        if value is not None and confirmed.get(dhw_id) != value:
            confirmed[dhw_id] = value
            changed = True
    return changed


def rules_for_gateway(
    uuid: str, options: dict | None, gateway, confirmed_dhw: dict[str, str] | None = None
) -> ProfileRules | None:
    """Rules for the gateway's zones/DHW circuits, or None in the full view.

    `confirmed_dhw` holds the last confirmed hotWaterSystem per DHW circuit;
    without it only fresh values are used.
    """
    if profile_options(options)[OPT_VIEW] != VIEW_PROFILE:
        return None
    confirmed = dict(confirmed_dhw or {})
    update_confirmed_dhw(confirmed, gateway)
    return build_rules(
        uuid,
        options,
        zone_ids=[zone.id for zone in gateway.zones],
        dhw_circuits=[(dhw.id, confirmed.get(dhw.id)) for dhw in gateway.dhw_circuits],
    )
