"""Mode-dependent relevance of entities (runtime, never hides or reloads).

Some values only mean something in a certain operating mode, e.g. the next
switch point only in the zone's automatic mode or the remaining boost time
only while boost runs. This module answers, per entity key, whether the value
currently applies, based on the freshly polled mode:

- `applies` True/False, or None when the mode is unknown or stale (then the
  entity behaves as before).
- Derived/live values that are meaningless outside their mode (SUPPRESS)
  report "unknown" instead of placeholders such as 0 °C or 0 min.
- Settings (presets) keep their value; their entities only get the
  `applies` / `inactive_reason` attributes.
"""
from __future__ import annotations

from dataclasses import dataclass

WINDOW_ENABLED_PATH = "/system/openWindowDetection/enabled"


@dataclass(frozen=True)
class Rule:
    """`key` applies for parent values in `active`, not for those in `inactive`.

    Any other (unknown, empty) parent value leaves the relevance open.
    """

    parent: str  # attribute of the backing object, or "system:<path>"
    reason: str
    active: frozenset[str]
    inactive: frozenset[str]
    suppress: bool = False  # report None while not applicable

    def applies(self, value: str) -> bool | None:
        if value in self.active:
            return True
        if value in self.inactive:
            return False
        return None


def _rule(parent, active, inactive, reason, suppress=False):
    return Rule(parent, reason, frozenset(active), frozenset(inactive), suppress)


_AUTO = ({"auto"}, {"heat", "off"})
_ON_OFF = ({"on", "true"}, {"off", "false"})
NOT_AUTO = "zone is not in automatic mode"

# Confirmed live values (2026-12): boostMode, nightSwitchMode and
# openWindowDetection/enabled read "off", suWiSwitchMode reads "automatic".
# Further values are assumptions, unknown ones leave the relevance open.
ZONE_RULES = {
    "next_setpoint_temp": _rule("hvac_mode", *_AUTO, NOT_AUTO, True),
    "time_to_next_setpoint": _rule("hvac_mode", *_AUTO, NOT_AUTO, True),
    "optimum_start_active": _rule("hvac_mode", *_AUTO, NOT_AUTO, True),
    "optimum_start_heatup_rate": _rule("hvac_mode", *_AUTO, NOT_AUTO),
    "clock_program": _rule("hvac_mode", *_AUTO, NOT_AUTO),
    "clock_override_temp": _rule("hvac_mode", *_AUTO, NOT_AUTO, True),
    "manual_temp_heating": _rule(
        "hvac_mode", {"heat"}, {"auto", "off"}, "zone is not in manual mode"
    ),
}
HEATING_CIRCUIT_RULES = {
    "boost_remaining_time": _rule("boost_mode", *_ON_OFF, "boost is off", True),
    "night_threshold": _rule(
        "night_switch_mode", {"automatic"}, {"off"}, "night switch is off"
    ),
    "suwi_threshold": _rule(
        "suwi_switch_mode", {"automatic"}, {"off"}, "summer/winter switch is off"
    ),
}
SYSTEM_RULES = {
    "window_detection_duration": _rule(
        f"system:{WINDOW_ENABLED_PATH}", *_ON_OFF, "window detection is off"
    ),
    "window_detection_temperature": _rule(
        f"system:{WINDOW_ENABLED_PATH}", *_ON_OFF, "window detection is off"
    ),
}

RULES = {"zone": ZONE_RULES, "heating_circuit": HEATING_CIRCUIT_RULES, "system": SYSTEM_RULES}


def _parent_value(rule: Rule, obj, gateway) -> str | None:
    """Return the fresh parent value as lower-case string, else None."""
    is_fresh = getattr(gateway, "is_path_fresh", None)
    if rule.parent.startswith("system:"):
        path = rule.parent.split(":", 1)[1]
        if callable(is_fresh) and not is_fresh(path):
            return None
        data = (getattr(gateway, "system_cache", None) or {}).get(path)
        value = data.get("value") if isinstance(data, dict) else None
    else:
        source_path = getattr(obj, "source_path", None)
        path = source_path(rule.parent) if callable(source_path) else None
        if path is not None and callable(is_fresh) and not is_fresh(path):
            return None
        value = getattr(obj, rule.parent, None)
    if value is None:
        return None
    return str(value).lower()


def relevance(kind: str, key: str, obj, gateway) -> tuple[bool | None, Rule | None]:
    """Return (applies, rule); applies None when unknown or no rule."""
    rule = RULES.get(kind, {}).get(key)
    if rule is None:
        return None, None
    value = _parent_value(rule, obj, gateway)
    if value is None:
        return None, rule
    return rule.applies(value.strip()), rule


def is_suppressed(kind: str, key: str, obj, gateway) -> bool:
    """True if the value must be reported as unknown in the current mode."""
    applies, rule = relevance(kind, key, obj, gateway)
    return applies is False and rule is not None and rule.suppress


def relevance_attributes(kind: str, key: str, obj, gateway) -> dict | None:
    """State attributes describing whether the value applies right now."""
    applies, rule = relevance(kind, key, obj, gateway)
    if rule is None or applies is None:
        return None
    attributes = {"applies": applies}
    if not applies:
        attributes["inactive_reason"] = rule.reason
    return attributes


def decode_on_off(value) -> bool | None:
    """PointT on/off leaves: 'on'/'true' -> True, 'off'/'false' -> False."""
    text = str(value).strip().lower() if value is not None else ""
    if text in _ON_OFF[0]:
        return True
    if text in _ON_OFF[1]:
        return False
    return None
