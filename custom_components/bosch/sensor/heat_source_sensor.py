"""Heat source (boiler) sensors."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime

from ..bosch_entity import BoschHeatSourceEntity
from ..rest_heat_source import BURNER_MODES


@dataclass(frozen=True, kw_only=True)
class HeatSourceSensorDescription(SensorEntityDescription):
    """Description of a heat source sensor.

    `key` is the RestHeatSource property and translation key; `source` the
    property whose resource path drives availability (`extra_sources` must be
    fresh as well).
    """

    source: str
    extra_sources: tuple[str, ...] = ()


HEAT_SOURCE_SENSORS: tuple[HeatSourceSensorDescription, ...] = (
    HeatSourceSensorDescription(
        key="supply_temperature",
        source="supply_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HeatSourceSensorDescription(
        key="return_temperature",
        source="return_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HeatSourceSensorDescription(
        key="temperature_spread",
        source="supply_temperature",
        extra_sources=("return_temperature",),
        native_unit_of_measurement="K",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:thermometer-lines",
    ),
    HeatSourceSensorDescription(
        key="burner_modulation",
        source="burner_modulation",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fire",
    ),
    HeatSourceSensorDescription(
        key="power_request",
        source="power_request",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fire-alert",
    ),
    HeatSourceSensorDescription(
        key="pump_modulation",
        source="pump_modulation",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:pump",
    ),
    HeatSourceSensorDescription(
        key="burner_mode",
        source="burner_mode",
        device_class=SensorDeviceClass.ENUM,
        options=BURNER_MODES,
        icon="mdi:fire-circle",
    ),
    HeatSourceSensorDescription(
        key="burner_starts",
        source="burner_starts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
    ),
    HeatSourceSensorDescription(
        key="status_code",
        source="status_code",
        icon="mdi:information-outline",
    ),
    HeatSourceSensorDescription(
        key="display_code",
        source="display_code",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:alert-circle-outline",
    ),
    HeatSourceSensorDescription(
        key="active_notifications",
        source="active_notifications",
        icon="mdi:bell-alert-outline",
    ),
    HeatSourceSensorDescription(
        key="anti_cycle_time",
        source="anti_cycle_time",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class BoschHeatSourceSensor(BoschHeatSourceEntity, SensorEntity):
    """Sensor reading one RestHeatSource property."""

    entity_description: HeatSourceSensorDescription

    @property
    def native_value(self) -> Any:
        """Return the current value."""
        return getattr(self._heat_source, self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the status description / notification list."""
        key = self.entity_description.key
        if key == "status_code":
            language = getattr(getattr(self.hass, "config", None), "language", None)
            return self._heat_source.status_attributes(language)
        if key == "active_notifications":
            return {"notifications": self._heat_source.notifications or []}
        return None
