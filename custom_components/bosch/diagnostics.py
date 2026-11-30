"""Diagnostics download for the Bosch CT200 integration.

Contains poll/freshness state only: no tokens, no gateway UUID / serial or
device ID in clear text, no raw resource payloads.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import (
    ACCESS_TOKEN,
    COORDINATOR,
    DEVICE_ID,
    DOMAIN,
    ENERGY,
    GATEWAY,
    REFRESH_TOKEN,
    UUID,
)

TO_REDACT = {ACCESS_TOKEN, REFRESH_TOKEN, UUID, DEVICE_ID, "title", "unique_id"}


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def _structured_error(info: dict[str, Any] | None) -> dict[str, Any] | None:
    """Keep only the known, export-safe fields of an import error."""
    if not info:
        return None
    status = info.get("http_status")
    return {
        "phase": str(info.get("phase")),
        "type": str(info.get("type")),
        "http_status": status if isinstance(status, int) else None,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    uuid = entry.data.get(UUID)
    runtime = hass.data.get(DOMAIN, {}).get(uuid, {})
    gateway = runtime.get(GATEWAY)
    coordinator = runtime.get(COORDINATOR)
    importer = runtime.get(ENERGY)

    energy = None
    if importer is not None:
        energy = {
            "recorder_available": getattr(importer, "recorder_available", None),
            "last_run": _iso(importer.last_run),
            "last_success": _iso(importer.last_success),
            # Structured category only (phase, exception type, HTTP status);
            # the free-text message may carry tokens or identifiers.
            "last_error": _structured_error(getattr(importer, "last_error_info", None)),
            "last_imported_day": _iso(importer.last_imported_day),
        }

    interval = getattr(coordinator, "update_interval", None)
    return {
        "entry": async_redact_data(
            {"title": entry.title, "unique_id": entry.unique_id, "data": dict(entry.data)},
            TO_REDACT,
        ),
        "firmware": getattr(gateway, "firmware", None),
        "coordinator": None
        if coordinator is None
        else {
            "last_update_success": coordinator.last_update_success,
            "update_interval_s": None if interval is None else interval.total_seconds(),
        },
        "polling": gateway.diagnostics_snapshot() if gateway is not None else None,
        "energy_import": energy,
        "entity_count": len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)),
    }
