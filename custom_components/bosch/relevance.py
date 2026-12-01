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
    """`key` applies iff the parent value is in `active` (or not in `inactive`)."""

    parent: str  # attribute of the backing object, or "system:<path>"
    reason: str
    active: frozenset[str] | None = None
    inactive: frozenset[str] | None = None
    suppress: bool = False  # report None while not applicable

    def applies(self, value: str) -> bool:
        if self.active is not None:
            return value in self.active
        return value not in (self.inactive or frozenset())


def _rule(parent, active, reason, suppress=False):
    return Rule(parent, reason, active=frozenset(active), suppress=suppress)


def _unless(parent, inactive, reason, suppress=False):
    return Rule(parent, reason, inactive=frozenset(inactive), suppress=suppress)


ZONE_RULES = {
    "next_setpoint_temp": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode", True),
    "time_to_next_setpoint": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode", True),
    "optimum_start_active": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode", True),
    "optimum_start_heatup_rate": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode"),
    "clock_program": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode"),
    "clock_override_temp": _rule("hvac_mode", {"auto"}, "zone is not in automatic mode", True),
    "manual_temp_heating": _rule("hvac_mode", {"heat"}, "zone is not in manual mode"),
}
HEATING_CIRCUIT_RULES = {
    "boost_remaining_time": _unless("boost_mode", {"off"}, "boost is off", True),
    "night_threshold": _unless("night_switch_mode", {"off"}, "night switch is off"),
    "suwi_threshold": _rule("suwi_switch_mode", {"automatic"}, "summer/winter switch is not automatic"),
}
SYSTEM_RULES = {
    "window_detection_duration": _unless(
        f"system:{WINDOW_ENABLED_PATH}", {"off", "false"}, "window detection is off"
    ),
    "window_detection_temperature": _unless(
        f"system:{WINDOW_ENABLED_PATH}", {"off", "false"}, "window detection is off"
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
    return rule.applies(value), rule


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
