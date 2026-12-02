"""Bosch CT200 integration setup."""
from __future__ import annotations


from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    redact_id,
    register_redaction,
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
from .devices import provided_identifiers, root_device_info
from .energy_history import async_setup_energy_import
from .scope import excluded_paths, is_unique_id_excluded
from .exceptions import PointTTransientError
from .pointt_rest_client import PointTRestClient
from .rest_gateway_wrapper import RestGatewayWrapper
from .services import async_register_services, async_remove_services

from .const import get_logger  # noqa: E402

_LOGGER = get_logger(__name__)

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
        redact_id(device_id),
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
    # Logs never show the full gateway ID or UUID (see const.get_logger).
    register_redaction(device_id, uuid)

    _LOGGER.info("Setting up Bosch CT200 OAuth2 device %s", redact_id(device_id))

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
        name=f"bosch_ct200_{redact_id(device_id)}",
        update_method=_async_update_data,
        update_interval=SCAN_INTERVAL,
    )
    # Do not poll paths that only unselected feature groups use. This options
    # snapshot is what the setup applies (see the check after the listener).
    applied_options = dict(entry.options)
    gateway.scope_options = applied_options  # entity filter of the platforms
    gateway.exclude_paths(excluded_paths(applied_options, gateway))
    await coordinator.async_config_entry_first_refresh()

    domain_data[uuid] = {
        ENTRY_ID: entry.entry_id,
        GATEWAY: gateway,
        COORDINATOR: coordinator,
    }

    device_registry = dr.async_get(hass)
    root_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, **root_device_info(uuid, gateway)
    )
    # Sub-devices link to the root by its registry ID (see devices.py).
    gateway.root_device_id = root_device.id

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Entity scope (options): drop entities of unselected feature groups and
    # reload when the options change.
    # Options changed meanwhile: leave the registry to the reload below.
    if dict(entry.options) == applied_options:
        _async_remove_out_of_scope_entities(hass, entry, applied_options)
    domain_data[uuid][OPTIONS_APPLIED] = applied_options
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    # Options saved while this setup ran reached no listener yet: reload once
    # so that polling and entities follow them.
    if dict(entry.options) != applied_options:
        hass.config_entries.async_schedule_reload(entry.entry_id)
    async_register_services(hass, entry)
    # Energy history -> HA long-term statistics: background task now and
    # every 6 h; never part of (or blocking) the coordinator poll.
    domain_data[uuid][ENERGY] = async_setup_energy_import(hass, entry, client, uuid)
    return True


OPTIONS_APPLIED = "options_applied"


# Home Assistant restores entity ID and settings of re-created entities from
# its deleted entries only since 2025.7; older versions would lose them.
RESTORE_MIN_VERSION = (2025, 7)


def _async_remove_out_of_scope_entities(
    hass: HomeAssistant, entry: ConfigEntry, options: dict | None = None
) -> None:
    """Remove registry entries of feature groups that are not selected.

    Home Assistant keeps them as deleted entries and restores entity ID and
    settings when the group is selected again (HA 2025.7+; on older versions
    the entries are kept, the entities are just not created).
    """
    if (MAJOR_VERSION, MINOR_VERSION) < RESTORE_MIN_VERSION:
        _LOGGER.warning(
            "Home Assistant older than %s.%s: registry entries of unselected "
            "feature groups are kept",
            *RESTORE_MIN_VERSION,
        )
        return
    uuid = entry.data[UUID]
    if options is None:
        options = dict(entry.options)
    registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if is_unique_id_excluded(uuid, registry_entry.unique_id, options):
            _LOGGER.info("Removing %s (feature group not selected)", registry_entry.entity_id)
            registry.async_remove(registry_entry.entity_id)


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when the options changed (token updates also fire this)."""
    data = hass.data.get(DOMAIN, {}).get(entry.data[UUID])
    if data is not None and data.get(OPTIONS_APPLIED) == dict(entry.options):
        return
    await hass.config_entries.async_reload(entry.entry_id)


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


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing devices this integration no longer provides."""
    data = hass.data.get(DOMAIN, {}).get(entry.data.get(UUID))
    if not data:
        return False
    provided = provided_identifiers(entry.data[UUID], data[GATEWAY])
    if any(identifier in provided for identifier in device_entry.identifiers):
        return False
    # Only empty devices: no entity of this entry may still belong to it.
    registry = er.async_get(hass)
    return not any(
        registry_entry.device_id == device_entry.id
        for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id)
    )
