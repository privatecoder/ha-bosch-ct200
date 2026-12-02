"""Device registry layout: one CT200 root device and its logical sub-devices.

Devices (names are translated, see the "device" section of strings.json):

- CT200 control unit (root): identifier (DOMAIN, "<uuid>_ct200")
- Zone <name>:               identifier (DOMAIN, "<uuid>_<zone_id>")
- Heating circuit <n>:       identifier (DOMAIN, "<uuid>_<hc_id>")
- Hot water <n>:             identifier (DOMAIN, "<uuid>_<dhw_id>")
- Heat source:               identifier (DOMAIN, "<uuid>_hs1")

Devices that are no longer provided (e.g. from older versions) can be removed
in the UI (see async_remove_config_entry_device in __init__.py).
"""
from __future__ import annotations

import re

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

KIND_ROOT = "ct200"
KIND_ZONE = "zone"
KIND_HEATING_CIRCUIT = "heating_circuit"
KIND_DHW = "dhw"
KIND_HEAT_SOURCE = "heat_source"


def root_identifier(uuid: str) -> tuple[str, str]:
    """Identifier of the CT200 root device."""
    return (DOMAIN, f"{uuid}_ct200")


def child_identifier(uuid: str, object_id: str) -> tuple[str, str]:
    """Identifier of a zone/heating circuit/DHW/heat source device."""
    return (DOMAIN, f"{uuid}_{object_id}")


def _number(object_id: str) -> str:
    """'hc1' -> '1', 'dhw2' -> '2'; the ID itself if it has no number."""
    match = re.search(r"(\d+)$", object_id)
    return match.group(1) if match else object_id


def root_device_info(uuid: str, gateway) -> DeviceInfo:
    """Device info of the CT200 root device (no via_device)."""
    return DeviceInfo(
        identifiers={root_identifier(uuid)},
        manufacturer="Bosch",
        model=getattr(gateway, "device_type", None) or "CT200",
        translation_key=KIND_ROOT,
        sw_version=getattr(gateway, "firmware", None),
    )


# Home Assistant 2026.11 deprecates `via_device` (identifier) in favour of
# `via_device_id` (device registry ID); older versions only know `via_device`.
SUPPORTS_VIA_DEVICE_ID = "via_device_id" in getattr(DeviceInfo, "__optional_keys__", ())


def _via_root(uuid: str, gateway) -> dict:
    """Link to the root device, by registry ID where Home Assistant supports it.

    The setup registers the root device and stores its ID before the
    platforms start; without it (no setup) the optional link is left out
    rather than using the deprecated identifier.
    """
    if not SUPPORTS_VIA_DEVICE_ID:
        return {"via_device": root_identifier(uuid)}
    root_device_id = getattr(gateway, "root_device_id", None)
    if isinstance(root_device_id, str):
        return {"via_device_id": root_device_id}
    return {}


def _child(uuid: str, gateway, object_id: str, kind: str, placeholders: dict) -> DeviceInfo:
    return DeviceInfo(
        identifiers={child_identifier(uuid, object_id)},
        manufacturer="Bosch",
        model=getattr(gateway, "device_type", None) or "CT200",
        translation_key=kind,
        translation_placeholders=placeholders,
        **_via_root(uuid, gateway),
    )


def zone_device_info(uuid: str, gateway, zone) -> DeviceInfo:
    name = getattr(zone, "name", None) or zone.id
    return _child(uuid, gateway, zone.id, KIND_ZONE, {"name": str(name)})


def heating_circuit_device_info(uuid: str, gateway, hc) -> DeviceInfo:
    return _child(uuid, gateway, hc.id, KIND_HEATING_CIRCUIT, {"number": _number(hc.id)})


def dhw_device_info(uuid: str, gateway, dhw) -> DeviceInfo:
    return _child(uuid, gateway, dhw.id, KIND_DHW, {"number": _number(dhw.id)})


def heat_source_device_info(uuid: str, heat_source_id: str, gateway=None) -> DeviceInfo:
    return DeviceInfo(
        identifiers={child_identifier(uuid, heat_source_id)},
        manufacturer="Bosch",
        model="Heat source",
        translation_key=KIND_HEAT_SOURCE,
        **_via_root(uuid, gateway),
    )


def device_info_for(uuid: str, gateway, bosch_object) -> DeviceInfo:
    """Device info for an entity, by the `device_kind` of its backing object."""
    kind = getattr(bosch_object, "device_kind", None)
    if kind == KIND_ZONE:
        return zone_device_info(uuid, gateway, bosch_object)
    if kind == KIND_HEATING_CIRCUIT:
        return heating_circuit_device_info(uuid, gateway, bosch_object)
    if kind == KIND_DHW:
        return dhw_device_info(uuid, gateway, bosch_object)
    return root_device_info(uuid, gateway)


def provided_identifiers(uuid: str, gateway) -> set[tuple[str, str]]:
    """All device identifiers the integration currently provides."""
    identifiers = {root_identifier(uuid)}
    for obj in [
        *gateway.zones,
        *gateway.rest_heating_circuits,
        *gateway.dhw_circuits,
        *getattr(gateway, "heat_sources", []),
    ]:
        identifiers.add(child_identifier(uuid, obj.id))
    return identifiers
