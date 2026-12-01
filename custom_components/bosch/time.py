"""Bosch CT200 time entities."""

from __future__ import annotations

from datetime import time as dt_time
import logging

from homeassistant.components.time import TimeEntity
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .bosch_entity import BoschCoordinatorEntity, BoschEntity, resolve_source_path
from .const import COORDINATOR, DOMAIN, GATEWAY, NUMBER, TIME, UUID

_LOGGER = logging.getLogger(__name__)

MINUTES_PER_DAY = 24 * 60


def minutes_to_time(value) -> dt_time | None:
    """Convert minutes after midnight (0-1439) to a time of day."""
    if value is None:
        return None
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return None
    if not minutes.is_integer() or not (0 <= minutes < MINUTES_PER_DAY):
        return None
    minutes = int(minutes)
    return dt_time(hour=minutes // 60, minute=minutes % 60)


def time_to_minutes(value: dt_time) -> int:
    """Convert a time of day to minutes after midnight; seconds must be zero."""
    if value.second or value.microsecond:
        raise ServiceValidationError(
            f"{value.isoformat()} has seconds; the CT200 only stores hours and minutes"
        )
    return value.hour * 60 + value.minute


def _migrate_number_entity(registry, config_entry, unique_id: str) -> None:
    """Replace the pre-v0.3.2 number entity with a time entity registry entry.

    The user's settings of the old entry (enabled/visible state, name, icon,
    area, labels, aliases, categories) are carried over, and its object ID is
    suggested for the new entity (HA appends a suffix if it is taken). An
    existing time entry is kept as is. The old entry is removed only after the
    new one exists.
    """
    old_entity_id = registry.async_get_entity_id(NUMBER, DOMAIN, unique_id)
    if old_entity_id is None:
        return
    old = registry.async_get(old_entity_id)
    if registry.async_get_entity_id(TIME, DOMAIN, unique_id) is None and old is not None:
        new = registry.async_get_or_create(
            TIME,
            DOMAIN,
            unique_id,
            config_entry=config_entry,
            suggested_object_id=old_entity_id.split(".", 1)[1],
            disabled_by=old.disabled_by,
            hidden_by=old.hidden_by,
        )
        registry.async_update_entity(
            new.entity_id,
            # HA may apply "disable new entities" on creation; keep the old state.
            disabled_by=old.disabled_by,
            hidden_by=old.hidden_by,
            name=old.name,
            icon=old.icon,
            area_id=old.area_id,
            labels=old.labels.copy(),
            # Copy keeps the container type (ordered on newer HA versions).
            aliases=old.aliases.copy(),
            categories=old.categories.copy(),
        )
        _LOGGER.warning(
            "%s is now the time entity %s (set it with time.set_value); update "
            "automations and dashboards that used the old entity",
            old_entity_id,
            new.entity_id,
        )
    registry.async_remove(old_entity_id)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up Bosch REST time entities from a config entry."""
    uuid = config_entry.data[UUID]
    data = hass.data[DOMAIN][uuid]
    coordinator = data[COORDINATOR]
    gateway = data[GATEWAY]

    registry = er.async_get(hass)
    entities = []
    for dhw in gateway.dhw_circuits:
        entity = RestDhwThermalDisinfectTime(
            coordinator=coordinator, hass=hass, uuid=uuid, dhw=dhw, gateway=gateway
        )
        _migrate_number_entity(registry, config_entry, entity.unique_id)
        entities.append(entity)

    data[TIME] = entities
    async_add_entities(entities)
    return True


class RestDhwThermalDisinfectTime(BoschCoordinatorEntity, BoschEntity, TimeEntity):
    """Start time of the DHW thermal disinfection (thermalDisinfect/time)."""

    _attr_icon = "mdi:timer-cog-outline"
    PATH = "/dhwCircuits/{dhw_id}/thermalDisinfect/time"
    ATTRIBUTE = "thermal_disinfect_time"

    def __init__(self, coordinator, hass, uuid, dhw, gateway) -> None:
        """Initialize the entity."""
        CoordinatorEntity.__init__(self, coordinator)
        self._dhw = dhw
        # Same unique ID as the former number entity (different domain).
        self._attr_unique_id = f"{uuid}{dhw.id}_{self.ATTRIBUTE}"
        self._source_path = resolve_source_path(dhw, self.ATTRIBUTE)
        BoschEntity.__init__(self, hass=hass, uuid=uuid, bosch_object=dhw, gateway=gateway)
        self._name = "Thermal Disinfect Time"

    @property
    def device_name(self):
        """Return device name."""
        return self._dhw.name

    @property
    def _domain_identifier(self):
        """Return unique device identifier for this DHW circuit."""
        return {(DOMAIN, self._dhw.id, self._uuid)}

    @property
    def native_value(self) -> dt_time | None:
        """Return the configured start time."""
        if not self._dhw or not self._dhw.update_initialized:
            return None
        return minutes_to_time(getattr(self._dhw, self.ATTRIBUTE, None))

    async def async_set_value(self, value: dt_time) -> None:
        """Write the start time; failures raise HomeAssistantError."""
        minutes = time_to_minutes(value)
        path = self.PATH.format(dhw_id=self._dhw.dhw_id)
        await self._gateway.set_resource_value(path, minutes)
        setattr(self._dhw, f"_{self.ATTRIBUTE}", float(minutes))
        _LOGGER.info("Set %s for %s to %s", self.ATTRIBUTE, self._dhw.dhw_id, value)
        await self.coordinator.async_request_refresh()
