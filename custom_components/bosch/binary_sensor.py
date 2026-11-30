"""Heat source (boiler) binary sensors."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)

from .bosch_entity import BoschHeatSourceEntity
from .const import COORDINATOR, DOMAIN, GATEWAY, UUID


@dataclass(frozen=True, kw_only=True)
class HeatSourceBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a heat source binary sensor (`key` = model property)."""

    source: str
    extra_sources: tuple[str, ...] = ()


HEAT_SOURCE_BINARY_SENSORS: tuple[HeatSourceBinarySensorDescription, ...] = (
    HeatSourceBinarySensorDescription(key="flame", source="flame", icon="mdi:fire"),
    HeatSourceBinarySensorDescription(
        key="blocking_error",
        source="blocking_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    HeatSourceBinarySensorDescription(
        key="locking_error",
        source="locking_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    HeatSourceBinarySensorDescription(
        key="maintenance_request",
        source="maintenance_request",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up heat source binary sensors from a config entry."""
    uuid = config_entry.data[UUID]
    data = hass.data[DOMAIN][uuid]
    coordinator = data[COORDINATOR]
    gateway = data[GATEWAY]
    async_add_entities(
        [
            BoschHeatSourceBinarySensor(coordinator, gateway, heat_source, uuid, description)
            for heat_source in gateway.heat_sources
            for description in HEAT_SOURCE_BINARY_SENSORS
        ]
    )
    return True


class BoschHeatSourceBinarySensor(BoschHeatSourceEntity, BinarySensorEntity):
    """Binary sensor reading one boolean RestHeatSource property."""

    entity_description: HeatSourceBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return getattr(self._heat_source, self.entity_description.key)
