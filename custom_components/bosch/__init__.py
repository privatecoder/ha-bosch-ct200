"""Bosch CT200 integration setup."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ACCESS_TOKEN,
    BINARY_SENSOR,
    CLIMATE,
    COORDINATOR,
    DEVICE_ID,
    DOMAIN,
    ENERGY,
    ENTRY_ID,
    GATEWAY,
    NUMBER,
    REFRESH_TOKEN,
    SCAN_INTERVAL,
    SELECT,
    SENSOR,
    SWITCH,
    TIME,
    UUID,
)
from .devices import async_migrate_devices, root_device_info
from .energy_history import async_setup_energy_import
from .profile import apply_profile, rules_for_gateway, update_confirmed_dhw
from .exceptions import PointTTransientError
from .pointt_rest_client import PointTRestClient
from .rest_gateway_wrapper import RestGatewayWrapper
from .services import async_register_services, async_remove_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [CLIMATE, SENSOR, BINARY_SENSOR, NUMBER, SELECT, SWITCH, TIME]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Initialize the Bosch integration domain."""
    hass.data.setdefault(DOMAIN, {})
    return True


def _update_failed(message: str, retry_after: float | None = None) -> UpdateFailed:
    """Build UpdateFailed, attaching retry_after where HA supports it."""
    err = UpdateFailed(message)
    # Set as attribute (not kwarg) so older HA versions without the
    # retry_after parameter keep working; newer ones honour it.
    err.retry_after = retry_after
    return err


async def async_update_gateway(gateway: RestGatewayWrapper) -> None:
    """Refresh the gateway for the coordinator, mapping errors for HA.

    - ConfigEntryAuthFailed (confirmed credential rejection) -> reauth
    - UpdateFailed (e.g. no valid resource in this cycle) passes through
    - PointTTransientError (auth server 429/5xx/network) -> UpdateFailed, no reauth
    - anything else -> UpdateFailed
    """
    try:
        await gateway.update()
    except (ConfigEntryAuthFailed, UpdateFailed):
        raise
    except PointTTransientError as err:
        raise _update_failed(
            f"Bosch cloud temporarily unavailable: {err}", err.retry_after
        ) from err
    except Exception as err:
        raise _update_failed(f"Error updating gateway: {err}") from err


def _async_repair_missing_uuid(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Repair entries created without a gateway UUID.

    Older flows could store uuid=None when /gateway/uuid was missing. Such
    entries could never load. Use the stable PointT gateway ID instead, which
    is also what the config flow now uses for new entries.
    """
    if entry.data.get(UUID):
        return
    device_id = entry.data[DEVICE_ID]
    _LOGGER.warning(
        "Config entry for CT200 %s has no gateway UUID; using the gateway ID instead",
        device_id,
    )
    updates: dict = {"data": {**entry.data, UUID: device_id}}
    if not entry.unique_id:
        updates["unique_id"] = device_id
    hass.config_entries.async_update_entry(entry, **updates)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a Bosch CT200 config entry."""
    _async_repair_missing_uuid(hass, entry)
    uuid = entry.data[UUID]
    device_id = entry.data[DEVICE_ID]
    domain_data = hass.data.setdefault(DOMAIN, {})

    _LOGGER.info("Setting up Bosch CT200 OAuth2 device %s", device_id)

    async def update_tokens(access_token: str, refresh_token: str) -> None:
        """Persist refreshed OAuth2 tokens."""
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                ACCESS_TOKEN: access_token,
                REFRESH_TOKEN: refresh_token,
            },
        )

    client = PointTRestClient(
        session=async_get_clientsession(hass),
        device_id=device_id,
        access_token=entry.data[ACCESS_TOKEN],
        refresh_token=entry.data[REFRESH_TOKEN],
        token_update_callback=update_tokens,
    )
    gateway = RestGatewayWrapper(client=client, entry=entry, hass=hass)

    try:
        if not await gateway.initialize():
            raise ConfigEntryNotReady("Failed to initialize Bosch OAuth2 gateway")
    except (ConfigEntryAuthFailed, ConfigEntryNotReady):
        # ConfigEntryAuthFailed must reach HA so the reauth flow is triggered;
        # ConfigEntryNotReady tells HA to retry setup later.
        raise
    except Exception as err:
        _LOGGER.error("Error initializing Bosch OAuth2 gateway: %s", err)
        raise ConfigEntryNotReady("Failed to initialize Bosch OAuth2 gateway") from err

    async def _async_update_data() -> None:
        """Refresh the REST gateway state."""
        await async_update_gateway(gateway)

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"bosch_ct200_{device_id}",
        update_method=_async_update_data,
        update_interval=SCAN_INTERVAL,
    )
    await coordinator.async_config_entry_first_refresh()

    domain_data[uuid] = {
        ENTRY_ID: entry.entry_id,
        GATEWAY: gateway,
        COORDINATOR: coordinator,
    }

    device_registry = dr.async_get(hass)
    # Legacy device identifiers / root self reference -> current layout.
    async_migrate_devices(device_registry, entry.entry_id, uuid)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, **root_device_info(uuid, gateway)
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # System profile: only registry visibility, re-applied without a reload.
    _async_setup_profile(hass, entry, coordinator)
    async_register_services(hass, entry)
    # Energy history -> HA long-term statistics: background task now and
    # every 6 h; never part of (or blocking) the coordinator poll.
    domain_data[uuid][ENERGY] = async_setup_energy_import(hass, entry, client, uuid)
    return True


PROFILE_STATE = "profile_state"


def _async_apply_profile(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Hide or show entities according to the system profile options."""
    uuid = entry.data[UUID]
    data = hass.data.get(DOMAIN, {}).get(uuid)
    if not data:
        return
    state = data.setdefault(PROFILE_STATE, {"confirmed_dhw": {}, "options": None})
    update_confirmed_dhw(state["confirmed_dhw"], data[GATEWAY])
    options = dict(entry.options)
    state["options"] = options
    rules = rules_for_gateway(uuid, options, data[GATEWAY], state["confirmed_dhw"])
    apply_profile(er.async_get(hass), entry.entry_id, rules)


def _async_setup_profile(hass: HomeAssistant, entry: ConfigEntry, coordinator) -> None:
    """Apply the profile now, after newly confirmed DHW types and option changes."""
    _async_apply_profile(hass, entry)
    uuid = entry.data[UUID]

    def _coordinator_updated() -> None:
        # Re-apply only when a DHW type is newly confirmed (e.g. missing at
        # startup); a missing value never clears the last confirmed one.
        data = hass.data.get(DOMAIN, {}).get(uuid)
        if not data:
            return
        state = data.setdefault(PROFILE_STATE, {"confirmed_dhw": {}, "options": None})
        if update_confirmed_dhw(state["confirmed_dhw"], data[GATEWAY]):
            _async_apply_profile(hass, entry)

    entry.async_on_unload(coordinator.async_add_listener(_coordinator_updated))
    # Token updates also fire the entry listener; act only on option changes.
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Re-apply the system profile when the options changed."""
    data = hass.data.get(DOMAIN, {}).get(entry.data[UUID])
    if not data:
        return
    if data.get(PROFILE_STATE, {}).get("options") == dict(entry.options):
        return
    _async_apply_profile(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Bosch CT200 config entry."""
    uuid = entry.data[UUID]
    domain_data = hass.data.get(DOMAIN, {})
    data = domain_data.get(uuid, {})

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    gateway = data.get(GATEWAY)
    if gateway is not None and hasattr(gateway, "close"):
        await gateway.close()

    domain_data.pop(uuid, None)
    async_remove_services(hass, entry)
    return unload_ok
