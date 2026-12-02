"""OAuth2 service handlers for the Bosch CT200 integration."""
from __future__ import annotations


import homeassistant.helpers.config_validation as cv
import homeassistant.helpers.device_registry as dr
import voluptuous as vol
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError

from .const import (
    COORDINATOR,
    DOMAIN,
    ENTRY_ID,
    GATEWAY,
    SERVICE_GET,
    SERVICE_PUT_FLOAT,
    SERVICE_PUT_STRING,
    SERVICE_UPDATE,
    VALUE,
)

from .const import get_logger  # noqa: E402

_LOGGER = get_logger(__name__)

SERVICE_INTEGRATION_SCHEMA = vol.Schema({vol.Required(ATTR_DEVICE_ID): cv.ensure_list})
SERVICE_GET_SCHEMA = SERVICE_INTEGRATION_SCHEMA.extend({vol.Required("path"): str})
SERVICE_PUT_STRING_SCHEMA = SERVICE_GET_SCHEMA.extend({vol.Required(VALUE): str})
SERVICE_PUT_FLOAT_SCHEMA = SERVICE_GET_SCHEMA.extend(
    {vol.Required(VALUE): vol.Or(int, float)}
)


def _device_config_entry_ids(device) -> set[str]:
    """Config entries of a device across Home Assistant versions.

    HA 2026.11 gives each device a single `config_entry_id` (the
    `config_entries` set is deprecated, removed in 2027.10). Composite device
    IDs from before that migration, and older HA versions, still use the set.
    """
    entry_id = getattr(device, "config_entry_id", None)
    if isinstance(entry_id, str) and not getattr(device, "is_composite_device", False):
        return {entry_id}
    return set(device.config_entries)


def _resolve_entry_contexts(
    hass: HomeAssistant, device_ids: list[str], *, strict: bool = False
) -> list[dict]:
    """Resolve Bosch runtime contexts for the targeted Home Assistant devices.

    With ``strict=True`` every explicit target must resolve to a loaded Bosch
    CT200 entry; otherwise ServiceValidationError is raised before anything
    is done, so a write is never applied to only part of the targets.
    """
    registry = dr.async_get(hass)
    runtime_entries = hass.data.get(DOMAIN, {})
    resolved: list[dict] = []
    seen_entry_ids: set[str] = set()
    invalid: list[str] = []

    for target in device_ids:
        device = registry.async_get(target)
        if device is None:
            _LOGGER.warning("Device '%s' not found in device registry", target)
            invalid.append(target)
            continue

        target_resolved = False
        for config_entry_id in sorted(_device_config_entry_ids(device)):
            config_entry = hass.config_entries.async_get_entry(config_entry_id)
            if config_entry is None or config_entry.domain != DOMAIN:
                continue
            if config_entry.entry_id in seen_entry_ids:
                target_resolved = True
                continue

            for context in runtime_entries.values():
                if context.get(ENTRY_ID) == config_entry.entry_id:
                    resolved.append(context)
                    seen_entry_ids.add(config_entry.entry_id)
                    target_resolved = True
                    break

        if not target_resolved:
            invalid.append(target)

    if strict and invalid:
        raise ServiceValidationError(
            "Not a loaded Bosch CT200 device: " + ", ".join(invalid)
        )
    return resolved


def async_register_services(hass: HomeAssistant, entry) -> None:
    """Register CT200 OAuth2 services once for the domain."""

    del entry

    async def async_handle_refresh(service_call: ServiceCall) -> None:
        """Trigger a coordinator refresh for the selected integration devices."""
        contexts = _resolve_entry_contexts(hass, service_call.data[ATTR_DEVICE_ID])
        for context in contexts:
            await context[COORDINATOR].async_request_refresh()

    async def async_handle_get(service_call: ServiceCall) -> ServiceResponse:
        """Fetch an arbitrary PointT resource path."""
        contexts = _resolve_entry_contexts(hass, service_call.data[ATTR_DEVICE_ID])
        path = service_call.data["path"]
        data = []
        for context in contexts:
            payload = await context[GATEWAY].client.get_resource(path)
            data.append(payload)
        return {"data": data}

    async def async_handle_put(service_call: ServiceCall) -> None:
        """Write an arbitrary PointT resource path and refresh the model cache."""
        # Resolve all targets first: an unknown/unloaded target fails the
        # whole call before the first PUT (no partial writes).
        contexts = _resolve_entry_contexts(
            hass, service_call.data[ATTR_DEVICE_ID], strict=True
        )
        path = service_call.data["path"]
        value = service_call.data[VALUE]

        if not contexts:
            raise ServiceValidationError(
                "None of the targeted devices belongs to a loaded Bosch CT200 entry"
            )

        for context in contexts:
            gateway = context[GATEWAY]
            # Raises HomeAssistantError (path + reason) if the write fails.
            await gateway.set_resource_value(path, value)
            await context[COORDINATOR].async_request_refresh()

    if not hass.services.has_service(DOMAIN, SERVICE_UPDATE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_UPDATE,
            async_handle_refresh,
            SERVICE_INTEGRATION_SCHEMA,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_GET):
        hass.services.async_register(
            DOMAIN,
            SERVICE_GET,
            async_handle_get,
            schema=SERVICE_GET_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_PUT_STRING):
        hass.services.async_register(
            DOMAIN,
            SERVICE_PUT_STRING,
            async_handle_put,
            SERVICE_PUT_STRING_SCHEMA,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_PUT_FLOAT):
        hass.services.async_register(
            DOMAIN,
            SERVICE_PUT_FLOAT,
            async_handle_put,
            SERVICE_PUT_FLOAT_SCHEMA,
        )


def async_remove_services(hass: HomeAssistant, entry) -> None:
    """Remove CT200 services once the last entry unloads."""

    del entry

    if hass.data.get(DOMAIN):
        return

    for service_name in (
        SERVICE_UPDATE,
        SERVICE_GET,
        SERVICE_PUT_STRING,
        SERVICE_PUT_FLOAT,
    ):
        hass.services.async_remove(DOMAIN, service_name)
