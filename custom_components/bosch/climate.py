"""Support for Bosch Thermostat Climate."""
from __future__ import annotations


from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    HVACAction,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo

from .bosch_entity import BoschCoordinatorEntity, resolve_source_path

# Climate temperatures are native_* properties since Home Assistant 2026.11.
NATIVE_TEMPERATURES = hasattr(ClimateEntity, "native_current_temperature")
from .devices import device_info_for
from .const import (
    CLIMATE,
    COORDINATOR,
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    DOMAIN,
    GATEWAY,
    UUID,
)

from .const import get_logger  # noqa: E402

_LOGGER = get_logger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up the Bosch thermostat from a config entry."""
    uuid = config_entry.data[UUID]
    data = hass.data[DOMAIN][uuid]
    coordinator = data[COORDINATOR]
    gateway = data[GATEWAY]
    data[CLIMATE] = [
        RestBoschThermostat(
            coordinator=coordinator,
            hass=hass,
            uuid=uuid,
            bosch_object=heating_circuit,
            gateway=gateway,
        )
        for heating_circuit in gateway.heating_circuits
    ]
    async_add_entities(data[CLIMATE])
    return True


class RestBoschThermostat(BoschCoordinatorEntity, ClimateEntity):
    """Representation of a Bosch thermostat for the OAuth2 (REST) path."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, hass, uuid, bosch_object, gateway) -> None:
        """Initialize the thermostat."""
        super().__init__(coordinator)
        self.hass = hass
        self._uuid = uuid
        self._bosch_object = bosch_object
        self._gateway = gateway
        self._name_prefix = (
            "Zone " if "/zones" in bosch_object.attr_id else "Heating circuit "
        )
        self._attr_unique_id = f"{uuid}{bosch_object.id}"
        # Main path: the climate entity is available while the measured room
        # temperature is fresh (other zone paths may lag behind).
        self._source_path = resolve_source_path(bosch_object, "current_temp")
        self._target_source_path = resolve_source_path(bosch_object, "target_temperature")
        # Short translated name ("Thermostat"); the device name prefixes it.
        self._attr_translation_key = "zone"
        # Initialise state from the bosch_object so the entity is ready before
        # the first coordinator refresh.
        self._temperature_unit = UnitOfTemperature.CELSIUS
        self._current_temperature = bosch_object.current_temp
        self._target_temperature = bosch_object.target_temperature
        self._hvac_modes = bosch_object.ha_modes
        self._hvac_mode = bosch_object.ha_mode
        self._state = bosch_object.state

    # ------------------------------------------------------------------
    # Device information
    # ------------------------------------------------------------------

    @property
    def device_info(self) -> DeviceInfo:
        """Get attributes about the device."""
        return device_info_for(self._uuid, self._gateway, self._bosch_object)

    # ------------------------------------------------------------------
    # Temperature / unit properties
    # ------------------------------------------------------------------

    def _unit(self):
        """Return the unit of measurement."""
        return self._temperature_unit

    def _current(self):
        """Return the current temperature."""
        return self._current_temperature

    def _target(self):
        """Return the temperature we try to reach.

        Unknown while the effective setpoint path is stale, so an old value is
        never mistaken for the confirmation of a new command.
        """
        if self._target_source_path is not None:
            is_path_fresh = getattr(self._gateway, "is_path_fresh", None)
            if callable(is_path_fresh) and not is_path_fresh(self._target_source_path):
                return None
        return self._target_temperature

    # Home Assistant 2026.11 renamed these to native_* (old names stop working
    # in 2027.11); older versions only know the old names.
    if NATIVE_TEMPERATURES:
        native_temperature_unit = property(_unit)
        native_current_temperature = property(_current)
        native_target_temperature = property(_target)
    else:
        temperature_unit = property(_unit)
        current_temperature = property(_current)
        target_temperature = property(_target)

    @property
    def precision(self) -> float:
        """Tenths: every 0.5 °C device step is exact in °C and °F (0.9 °F)."""
        return PRECISION_TENTHS

    @property
    def target_temperature_step(self) -> float:
        """Device step (0.5 °C) in the unit HA shows to the user."""
        step = getattr(self._bosch_object, "SETPOINT_STEP", 0.5)
        hass = getattr(self, "hass", None)
        try:
            unit = hass.config.units.temperature_unit
        except AttributeError:
            unit = UnitOfTemperature.CELSIUS
        if unit == UnitOfTemperature.FAHRENHEIT:
            return round(step * 1.8, 2)
        return step

    @property
    def min_temp(self):
        """Return the minimum temperature."""
        return (
            self._bosch_object.min_temp
            if self._bosch_object.min_temp
            else DEFAULT_MIN_TEMP
        )

    @property
    def max_temp(self):
        """Return the maximum temperature."""
        return (
            self._bosch_object.max_temp
            if self._bosch_object.max_temp
            else DEFAULT_MAX_TEMP
        )

    # ------------------------------------------------------------------
    # HVAC / preset properties
    # ------------------------------------------------------------------

    @property
    def supported_features(self):
        """Return the list of supported features."""
        return ClimateEntityFeature.TARGET_TEMPERATURE | (
            ClimateEntityFeature.PRESET_MODE
            if self._bosch_object.support_presets
            else 0
        )

    @property
    def hvac_mode(self):
        """Return current operation mode."""
        return self._hvac_mode

    @property
    def hvac_action(self):
        """Return current HVAC action."""
        hvac_action = self._bosch_object.hvac_action
        if hvac_action == HVACAction.HEATING:
            return HVACAction.HEATING
        if hvac_action in {HVACAction.IDLE, HVACMode.OFF}:
            return HVACAction.IDLE

    @property
    def hvac_modes(self) -> list:
        """List of available operation modes."""
        return self._hvac_modes

    @property
    def preset_modes(self):
        """Return available preset modes."""
        return self._bosch_object.preset_modes

    @property
    def preset_mode(self):
        """Return current preset mode."""
        return self._bosch_object.preset_mode

    # ------------------------------------------------------------------
    # Write methods
    # ------------------------------------------------------------------

    async def async_set_hvac_mode(self, hvac_mode):
        """Set operation mode.

        Write failures raise HomeAssistantError (invalid modes
        ServiceValidationError) so the action fails visibly.
        """
        _LOGGER.debug("Setting operation mode %s.", hvac_mode)
        await self._bosch_object.set_ha_mode(hvac_mode)
        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature.

        Write failures raise HomeAssistantError (out-of-range values
        ServiceValidationError); the confirmed setpoint stays unchanged.
        """
        temperature = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        _LOGGER.debug("Setting target temperature %s (mode %s).", temperature, hvac_mode)
        if hvac_mode is None:
            await self._bosch_object.set_temperature(temperature)
        else:
            try:
                await self._bosch_object.set_temperature(temperature, hvac_mode=hvac_mode)
            except HomeAssistantError:
                # The mode may already have been changed: read the state back.
                await self.coordinator.async_request_refresh()
                raise
        await self.coordinator.async_request_refresh()

    async def async_set_preset_mode(self, preset_mode):
        """Set new target preset mode."""
        await self._bosch_object.set_preset_mode(preset_mode)
        await self.coordinator.async_request_refresh()

    # ------------------------------------------------------------------
    # Coordinator update handler
    # ------------------------------------------------------------------

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._temperature_unit = UnitOfTemperature.CELSIUS
        self._current_temperature = self._bosch_object.current_temp
        self._target_temperature = self._bosch_object.target_temperature
        self._hvac_modes = self._bosch_object.ha_modes
        self._hvac_mode = self._bosch_object.ha_mode
        self._state = self._bosch_object.state
        self.async_write_ha_state()
