"""Device registry layout: one CT200 root device and its logical sub-devices.

Devices (names are translated, see the "device" section of strings.json):

- CT200 control unit (root): identifier (DOMAIN, uuid)
- Zone <name>:               identifier (DOMAIN, "<uuid>_<zone_id>")
- Heating circuit <n>:       identifier (DOMAIN, "<uuid>_<hc_id>")
- Hot water <n>:             identifier (DOMAIN, "<uuid>_<dhw_id>")
- Heat source:               identifier (DOMAIN, "<uuid>_hs1")

Up to v0.4.0 zone/heating-circuit/DHW devices used the legacy three-part
identifier (DOMAIN, <object_id>, uuid) and the root device referenced itself
as `via_device`; `async_migrate_devices` converts existing registry entries in
place (device ID, area and user name are kept).
"""
from __future__ import annotations

import logging
import re

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

KIND_ROOT = "ct200"
KIND_ZONE = "zone"
KIND_HEATING_CIRCUIT = "heating_circuit"
KIND_DHW = "dhw"
KIND_HEAT_SOURCE = "heat_source"


def root_identifier(uuid: str) -> tuple[str, str]:
    """Identifier of the CT200 root device."""
    return (DOMAIN, uuid)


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


def _child(uuid: str, gateway, object_id: str, kind: str, placeholders: dict) -> DeviceInfo:
    return DeviceInfo(
        identifiers={child_identifier(uuid, object_id)},
        manufacturer="Bosch",
        model=getattr(gateway, "device_type", None) or "CT200",
        translation_key=kind,
        translation_placeholders=placeholders,
        via_device=root_identifier(uuid),
    )


def zone_device_info(uuid: str, gateway, zone) -> DeviceInfo:
    name = getattr(zone, "name", None) or zone.id
    return _child(uuid, gateway, zone.id, KIND_ZONE, {"name": str(name)})


def heating_circuit_device_info(uuid: str, gateway, hc) -> DeviceInfo:
    return _child(uuid, gateway, hc.id, KIND_HEATING_CIRCUIT, {"number": _number(hc.id)})


def dhw_device_info(uuid: str, gateway, dhw) -> DeviceInfo:
    return _child(uuid, gateway, dhw.id, KIND_DHW, {"number": _number(dhw.id)})


def heat_source_device_info(uuid: str, heat_source_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={child_identifier(uuid, heat_source_id)},
        manufacturer="Bosch",
        model="Heat source",
        translation_key=KIND_HEAT_SOURCE,
        via_device=root_identifier(uuid),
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


def async_migrate_devices(registry: dr.DeviceRegistry, config_entry_id: str, uuid: str) -> int:
    """Convert legacy identifiers and drop the root's self reference.

    Returns the number of updated devices. A device whose new identifier is
    already taken by another device is left unchanged (logged).
    """
    updated = 0
    root = registry.async_get_device(identifiers={root_identifier(uuid)})
    if root is not None and root.via_device_id == root.id:
        registry.async_update_device(root.id, via_device_id=None)
        updated += 1

    for device in dr.async_entries_for_config_entry(registry, config_entry_id):
        new_identifiers = set()
        changed = False
        for identifier in device.identifiers:
            if len(identifier) == 3 and identifier[0] == DOMAIN and identifier[2] == uuid:
                new_identifiers.add(child_identifier(uuid, identifier[1]))
                changed = True
            else:
                new_identifiers.add(identifier)
        if not changed:
            continue
        clash = [
            other
            for identifier in new_identifiers
            if (other := registry.async_get_device(identifiers={identifier})) is not None
            and other.id != device.id
        ]
        if clash:
            _LOGGER.warning(
                "Not migrating device %s: identifier already used by %s",
                device.id,
                clash[0].id,
            )
            continue
        registry.async_update_device(device.id, new_identifiers=new_identifiers)
        updated += 1
    return updated
