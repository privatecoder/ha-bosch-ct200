"""REST API Zone wrapper for OAuth2 authentication."""
from __future__ import annotations

import asyncio
import base64
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

if TYPE_CHECKING:
    from .pointt_rest_client import PointTRestClient

_LOGGER = logging.getLogger(__name__)


def _as_float(data: dict[str, Any] | None) -> float | None:
    """Return the payload value as float, or None if missing/unparseable.

    Parsing is per field so one defective leaf cannot skip the others; the
    previous (confirmed) value is kept in that case.
    """
    if not data or "value" not in data:
        return None
    try:
        return float(data["value"])
    except (TypeError, ValueError, OverflowError):
        return None


class RestZone:
    """Zone wrapper for modeled CT200 resources."""

    # Property name -> resource path suffix below /zones/{zone_id}. Used to
    # derive entity availability from the freshness of the source path.
    SOURCE_PATHS = {
        "current_temp": "temperatureActual",
        "current_temperature": "temperatureActual",
        "target_temperature": "temperatureHeatingSetpoint",
        "hvac_mode": "userMode",
        "ha_mode": "userMode",
        "hvac_action": "status",
        "valve_position": "actualValvePosition",
        "next_setpoint_temp": "nextSetpoint",
        "time_to_next_setpoint": "timeToNextSetpoint",
        "optimum_start_active": "optimumStartState",
        "optimum_start_heatup_rate": "optimumStartHeatupRate",
        "window_detection_enabled": "openWindowDetection/enabled",
        "window_open": "openWindowDetection/status",
        "manual_temp_heating": "manualTemperatureHeating",
        "clock_program": "clockProgram",
        "clock_override_temp": "clockOverride/temperatureHeating",
    }

    def __init__(
        self,
        client: PointTRestClient,
        zone_id: str,
        device_id: str,
        gateway_wrapper=None,
    ):
        """Initialize REST zone.

        Args:
            client: PointTRestClient instance
            zone_id: Zone identifier (e.g., "zn1")
            device_id: Device ID for logging
        """
        self.client = client
        self._gateway_wrapper = gateway_wrapper
        self.zone_id = zone_id
        self.device_id = device_id
        self.attr_id = f"/zones/{zone_id}"  # Used by climate platform for naming
        # Serializes local mode/setpoint commands for this zone. Shared with
        # the gateway wrapper so number entities and the custom PUT service
        # wait for a running climate command.
        lock = getattr(gateway_wrapper, "zone_lock", None)
        lock = lock(zone_id) if callable(lock) else None
        self._command_lock = lock if isinstance(lock, asyncio.Lock) else asyncio.Lock()

        # Zone data cache
        self._data: dict[str, Any] = {}
        self._name: str | None = None
        self._current_temp: float | None = None
        self._target_temp: float | None = None
        self._hvac_action: str | None = None
        self._hvac_mode: str | None = None
        self._min_temp: float = 5.0
        self._max_temp: float = 30.0
        self._update_initialized: bool = False

        # Additional sensor data
        self._valve_position: float | None = None
        self._next_setpoint: float | None = None
        self._time_to_next_setpoint: float | None = None
        self._optimum_start_state: str | None = None
        self._optimum_start_heatup_rate: float | None = None
        self._window_detection_enabled: bool | None = None
        self._window_detection_status: bool | None = None

        # Control/number entity data
        self._manual_temp_heating: float | None = None
        self._clock_program: float | None = None
        self._clock_override_temp: float | None = None

        _LOGGER.debug("Created RestZone for %s on device %s", zone_id, device_id)

    async def _get_resource(self, path: str) -> dict[str, Any] | None:
        """Read a resource from the gateway cache."""
        if self._gateway_wrapper is not None:
            return self._gateway_wrapper.get_cached_resource(path)
        return await self.client.get_resource(path)

    def source_path(self, attribute: str) -> str | None:
        """Return the PointT resource path backing a zone property."""
        suffix = self.SOURCE_PATHS.get(attribute)
        return f"/zones/{self.zone_id}/{suffix}" if suffix else None

    @property
    def id(self) -> str:
        """Return zone ID for unique entity ID."""
        return self.zone_id

    @property
    def parent_id(self) -> str | None:
        """Return parent ID (zones don't have parents)."""
        return None

    @property
    def name(self) -> str:
        """Return zone name."""
        return self._name or f"Zone {self.zone_id}"

    @property
    def device_name(self) -> str:
        """Return descriptive zone device name."""
        return f"Heating Zone: {self.name}"

    @property
    def state(self) -> bool:
        """Return zone state (on/off)."""
        # Zone is "on" if it has valid data
        return bool(self._data)

    @property
    def current_temperature(self) -> float | None:
        """Return current temperature."""
        return self._current_temp

    @property
    def current_temp(self) -> float | None:
        """Return current temperature (alias for current_temperature)."""
        return self._current_temp

    @property
    def target_temperature(self) -> float | None:
        """Return target temperature."""
        return self._target_temp

    @property
    def min_temp(self) -> float:
        """Return minimum temperature."""
        return self._min_temp

    @property
    def max_temp(self) -> float:
        """Return maximum temperature."""
        return self._max_temp

    @property
    def hvac_action(self) -> str | None:
        """Return current HVAC action (heating/idle/off)."""
        return self._hvac_action

    @property
    def hvac_mode(self) -> str | None:
        """Return current HVAC mode (heat/auto/off)."""
        return self._hvac_mode

    @property
    def ha_mode(self) -> str | None:
        """Return current HA mode (alias for hvac_mode)."""
        return self._hvac_mode

    @property
    def ha_modes(self) -> list[str]:
        """Return supported HA HVAC modes."""
        # CT200 supports: off, heat, auto
        return ["off", "heat", "auto"]

    @property
    def support_target_temp(self) -> bool:
        """Return if target temperature can be set."""
        return True

    @property
    def setpoint(self) -> str:
        """Return current setpoint/mode name.

        This is displayed in the climate entity's state attributes.
        """
        # Return the current operation mode or preset as the setpoint
        if self._hvac_mode:
            return self._hvac_mode
        return "unknown"

    @property
    def support_presets(self) -> bool:
        """Return if presets are supported."""
        return False

    @property
    def preset_modes(self) -> list[str]:
        """Return available preset modes."""
        return []

    @property
    def preset_mode(self) -> str | None:
        """Return current preset mode."""
        return None

    @property
    def update_initialized(self) -> bool:
        """Return whether zone has been successfully updated at least once."""
        return self._update_initialized

    @property
    def temp_units(self) -> str:
        """Return temperature units."""
        return "C"

    @property
    def valve_position(self) -> float | None:
        """Return valve position percentage (0-100)."""
        return self._valve_position

    @property
    def next_setpoint_temp(self) -> float | None:
        """Return next scheduled setpoint temperature."""
        return self._next_setpoint

    @property
    def time_to_next_setpoint(self) -> float | None:
        """Return minutes until next setpoint change."""
        return self._time_to_next_setpoint

    @property
    def optimum_start_active(self) -> bool:
        """Return whether optimum start is active."""
        return self._optimum_start_state == "on" if self._optimum_start_state else False

    @property
    def window_detection_enabled(self) -> bool | None:
        """Return whether window detection is enabled."""
        return self._window_detection_enabled

    @property
    def window_open(self) -> bool | None:
        """Return whether window is detected as open."""
        return self._window_detection_status

    @property
    def optimum_start_heatup_rate(self) -> float | None:
        """Return optimum start heatup rate in s/K."""
        return self._optimum_start_heatup_rate

    @property
    def manual_temp_heating(self) -> float | None:
        """Return manual heating temperature setpoint."""
        return self._manual_temp_heating

    @property
    def clock_program(self) -> float | None:
        """Return current clock program number."""
        return self._clock_program

    @property
    def clock_override_temp(self) -> float | None:
        """Return clock override temperature."""
        return self._clock_override_temp

    async def initialize(self) -> bool:
        """Initialize zone - fetch initial data.

        Returns:
            True if successful
        """
        try:
            await self.update()
            return True
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Failed to initialize zone %s: %s", self.zone_id, err)
            return False

    async def update(self) -> None:
        """Update zone data from API.

        The modeled resources are refreshed by exact endpoint path.
        """
        try:
            # Fetch individual zone resources
            # The zone root returns a refEnum with references, not actual data
            current_temp_data = await self._get_resource(f"/zones/{self.zone_id}/temperatureActual")
            target_temp_data = await self._get_resource(f"/zones/{self.zone_id}/temperatureHeatingSetpoint")
            user_mode_data = await self._get_resource(f"/zones/{self.zone_id}/userMode")
            status_data = await self._get_resource(f"/zones/{self.zone_id}/status")
            name_data = await self._get_resource(f"/zones/{self.zone_id}/name")

            # Parse temperature values
            value = _as_float(current_temp_data)
            if value is not None:
                self._current_temp = value
            else:
                _LOGGER.debug("No current temperature data for %s", self.zone_id)

            value = _as_float(target_temp_data)
            if value is not None:
                self._target_temp = value
            else:
                _LOGGER.debug("No target temperature data for %s", self.zone_id)

            # Parse zone name (API returns base64 encoded names)
            if name_data and "value" in name_data:
                try:
                    name_encoded = name_data["value"]
                    name_decoded = base64.b64decode(name_encoded).decode("utf-8")
                    self._name = name_decoded
                    _LOGGER.debug("Decoded zone name: %s -> %s", name_encoded, name_decoded)
                except Exception:
                    self._name = name_data["value"]

            # Parse user mode and map to HA HVAC mode
            if user_mode_data and "value" in user_mode_data:
                mode_value = user_mode_data["value"]
                ha_mode = self._map_mode_to_ha(mode_value)
                if ha_mode is not None:
                    self._hvac_mode = ha_mode
                    _LOGGER.debug("Zone %s mode: %s -> %s", self.zone_id, mode_value, ha_mode)
                else:
                    _LOGGER.warning(
                        "Ignoring unsupported zone mode %r for %s", mode_value, self.zone_id
                    )

            # Parse status for HVAC action
            if status_data and "value" in status_data:
                status_value = status_data["value"]
                self._hvac_action = self._map_status_to_action(status_value)

            # Fetch additional sensor data
            valve_data = await self._get_resource(f"/zones/{self.zone_id}/actualValvePosition")
            value = _as_float(valve_data)
            if value is not None:
                self._valve_position = value

            next_setpoint_data = await self._get_resource(f"/zones/{self.zone_id}/nextSetpoint")
            value = _as_float(next_setpoint_data)
            if value is not None:
                self._next_setpoint = value

            time_to_next_data = await self._get_resource(f"/zones/{self.zone_id}/timeToNextSetpoint")
            value = _as_float(time_to_next_data)
            if value is not None:
                self._time_to_next_setpoint = value

            optimum_start_data = await self._get_resource(f"/zones/{self.zone_id}/optimumStartState")
            if optimum_start_data and "value" in optimum_start_data:
                self._optimum_start_state = optimum_start_data["value"]

            heatup_rate_data = await self._get_resource(f"/zones/{self.zone_id}/optimumStartHeatupRate")
            value = _as_float(heatup_rate_data)
            if value is not None:
                self._optimum_start_heatup_rate = value

            # Window detection has sub-resources
            try:
                window_enabled_data = await self._get_resource(
                    f"/zones/{self.zone_id}/openWindowDetection/enabled"
                )
                if window_enabled_data and "value" in window_enabled_data:
                    self._window_detection_enabled = window_enabled_data["value"] == "on"

                window_status_data = await self._get_resource(
                    f"/zones/{self.zone_id}/openWindowDetection/status"
                )
                if window_status_data and "value" in window_status_data:
                    self._window_detection_status = window_status_data["value"] == "open"
            except Exception as err:
                _LOGGER.debug("Could not fetch window detection data: %s", err)

            # Fetch control/number entity values
            manual_temp_data = await self._get_resource(f"/zones/{self.zone_id}/manualTemperatureHeating")
            value = _as_float(manual_temp_data)
            if value is not None:
                self._manual_temp_heating = value

            clock_program_data = await self._get_resource(f"/zones/{self.zone_id}/clockProgram")
            value = _as_float(clock_program_data)
            if value is not None:
                self._clock_program = value

            clock_override_data = await self._get_resource(
                f"/zones/{self.zone_id}/clockOverride/temperatureHeating"
            )
            value = _as_float(clock_override_data)
            if value is not None:
                self._clock_override_temp = value

            # Mark as initialized after successful update
            self._update_initialized = True

            _LOGGER.debug(
                "Updated zone %s: current=%s, target=%s, mode=%s, action=%s",
                self.zone_id,
                self._current_temp,
                self._target_temp,
                self._hvac_mode,
                self._hvac_action,
            )

        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error updating zone %s: %s", self.zone_id, err)
            raise

    def _map_mode_to_ha(self, mode_value: str) -> str:
        """Map PointT API mode to Home Assistant HVAC mode.

        Args:
            mode_value: Mode value from API (e.g., "manual", "automatic", "off")

        Returns:
            HA HVAC mode: "heat", "auto", "off", or None if unsupported
        """
        mode_map = {
            "manual": "heat",
            "automatic": "auto",
            "off": "off",
        }
        # No fallback: an unknown or wrongly typed mode must not be reported
        # as "heat". None means "keep the last confirmed mode".
        if not isinstance(mode_value, str):
            return None
        return mode_map.get(mode_value.lower())

    def _map_status_to_action(self, status_value: str) -> str:
        """Map PointT API status to HA HVAC action.

        Args:
            status_value: Status from API

        Returns:
            HA HVAC action: "heating", "idle", or "off"
        """
        status_text = str(status_value).lower() if status_value is not None else ""
        if "heat" in status_text:
            return "heating"
        elif "idle" in status_text:
            return "idle"
        return "idle"

    async def _write(self, path: str, value: Any) -> None:
        """Write a zone resource; raise HomeAssistantError if it fails.

        The gateway wrapper maps HTTP/transient/auth failures to
        HomeAssistantError. The direct-client fallback is only used without a
        wrapper (tests/tools) and treats a falsy result as failure.
        """
        if self._gateway_wrapper is not None:
            # Callers hold self._command_lock (the wrapper's zone lock).
            await self._gateway_wrapper.set_resource_value(path, value, zone_lock_held=True)
            return
        if not await self.client.set_resource(path, value):
            raise HomeAssistantError(f"Writing {path} failed: rejected by Bosch cloud")

    # HA mode -> (zone path suffix, attribute) that holds the writable setpoint
    # for that mode. temperatureHeatingSetpoint is the effective (read-only,
    # writeable=0) setpoint the CT200 derives from these.
    SETPOINT_WRITE_TARGETS = {
        "heat": ("manualTemperatureHeating", "_manual_temp_heating"),
        "auto": ("clockOverride/temperatureHeating", "_clock_override_temp"),
    }
    # Both writable setpoints declare stepSize 0.5 (PointT metadata).
    SETPOINT_STEP = 0.5
    HA_TO_API_MODE = {
        "heat": "manual",
        "auto": "automatic",
        "off": "off",
    }

    def _validate_mode(self, mode: str) -> str:
        """Return the PointT mode for an HA mode or raise ServiceValidationError."""
        api_mode = self.HA_TO_API_MODE.get(mode)
        if api_mode is None:
            raise ServiceValidationError(
                f"Unsupported HVAC mode '{mode}' for zone {self.zone_id}; "
                f"supported: {', '.join(self.HA_TO_API_MODE)}"
            )
        return api_mode

    async def _read_live_mode(self) -> str:
        """Read the zone mode directly from Bosch (not from the poll cache).

        The cached mode can be stale or overtaken by a change in the Bosch
        app; it must not select a setpoint write path.

        Raises:
            HomeAssistantError: the mode could not be read or is unknown
        """
        path = f"/zones/{self.zone_id}/userMode"
        if self._gateway_wrapper is not None:
            data = await self._gateway_wrapper.read_resource_live(path)
        else:
            data = await self.client.get_resource(path)
        value = data.get("value") if isinstance(data, dict) else None
        mode = self._map_mode_to_ha(value)
        if mode is None:
            raise HomeAssistantError(
                f"Cannot set a temperature for zone {self.zone_id}: its current "
                f"mode could not be confirmed (read {value!r})"
            )
        self._hvac_mode = mode
        return mode

    async def set_temperature(self, temperature: float, hvac_mode: str | None = None) -> bool:
        """Set the target temperature, optionally together with a new mode.

        Manual mode writes the manual setpoint; automatic mode writes the
        clock override setpoint. The effective setpoint
        (temperatureHeatingSetpoint) is read-only and is only taken from the
        next poll. Without `hvac_mode` the current mode is read live from
        Bosch first; with `hvac_mode` the mode is written first and the
        setpoint only if that succeeded.

        Raises:
            ServiceValidationError: temperature outside the allowed range,
                unsupported mode, or the (requested or current) mode is off
            HomeAssistantError: a read/write failed. If the mode had already
                been changed, the message says so.
        """
        if temperature is None or not (self.min_temp <= temperature <= self.max_temp):
            raise ServiceValidationError(
                f"Temperature {temperature} is outside the allowed range "
                f"{self.min_temp}-{self.max_temp} °C for zone {self.zone_id}"
            )
        steps = temperature / self.SETPOINT_STEP
        if abs(steps - round(steps)) > 1e-6:
            raise ServiceValidationError(
                f"Temperature {temperature} is not a multiple of "
                f"{self.SETPOINT_STEP} °C for zone {self.zone_id}"
            )
        # Unit conversion (e.g. 70.7 °F) leaves float noise: send the exact step.
        temperature = round(steps) * self.SETPOINT_STEP
        if hvac_mode is not None:
            self._validate_mode(hvac_mode)
            if hvac_mode not in self.SETPOINT_WRITE_TARGETS:
                raise ServiceValidationError(
                    f"Cannot set a temperature for zone {self.zone_id} together "
                    f"with mode '{hvac_mode}'"
                )

        async with self._command_lock:
            if hvac_mode is not None:
                await self._write_mode(hvac_mode)
                mode = hvac_mode
            else:
                mode = await self._read_live_mode()

            target = self.SETPOINT_WRITE_TARGETS.get(mode)
            if target is None:
                raise ServiceValidationError(
                    f"Cannot set a temperature for zone {self.zone_id} in mode "
                    f"'{mode}'; switch it to heat (manual) or auto first"
                )
            path_suffix, attribute = target

            try:
                await self._write(f"/zones/{self.zone_id}/{path_suffix}", temperature)
            except HomeAssistantError as err:
                if hvac_mode is not None:
                    raise HomeAssistantError(
                        f"Zone {self.zone_id} was switched to '{hvac_mode}', but "
                        f"setting the temperature failed: {err}"
                    ) from err
                raise
            # Bosch accepted the writable setpoint. The effective setpoint is
            # not assumed; the next poll reads it back.
            setattr(self, attribute, temperature)
        _LOGGER.info(
            "Set %s for %s to %s (mode %s)", path_suffix, self.zone_id, temperature, mode
        )
        return True

    async def _write_mode(self, mode: str) -> None:
        """Write the zone mode (caller holds the command lock)."""
        api_mode = self._validate_mode(mode)
        await self._write(f"/zones/{self.zone_id}/userMode", api_mode)
        self._hvac_mode = mode
        _LOGGER.info("Set HVAC mode for %s to %s", self.zone_id, mode)

    async def set_ha_mode(self, mode: str) -> bool:
        """Set HVAC mode.

        Raises:
            ServiceValidationError: unsupported mode
            HomeAssistantError: the write failed; the confirmed mode stays
        """
        self._validate_mode(mode)
        async with self._command_lock:
            await self._write_mode(mode)
        return True
