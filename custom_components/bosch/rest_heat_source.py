"""Heat source (boiler) model for the CT200 PointT resources."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .const import redact_id

if TYPE_CHECKING:
    from .pointt_rest_client import PointTRestClient

from .const import get_logger  # noqa: E402
from .status_codes import STATUS_CODES, describe  # noqa: E402

_LOGGER = get_logger(__name__)

# English descriptions of all known cause codes (see status_codes.py).
STATUS_CODE_DESCRIPTIONS: dict[int, str] = {code: entry.en for code, entry in STATUS_CODES.items()}

BURNER_MODES = ["off", "ch", "dhw", "unknown"]
MAX_NOTIFICATIONS_ATTRIBUTE = 10
# State for an empty display code (translated: "No code" / "Kein Code").
DISPLAY_CODE_NONE = "none"


def _as_float(data: dict[str, Any] | None) -> float | None:
    """Return the payload value as float, or None if missing/unparseable."""
    if not data or "value" not in data:
        return None
    try:
        return float(data["value"])
    except (TypeError, ValueError, OverflowError):
        return None


def _as_bool(data: dict[str, Any] | None) -> bool | None:
    """Parse "true"/"false" (or a JSON bool) into a bool."""
    if not data or "value" not in data:
        return None
    value = data["value"]
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return None


class RestHeatSource:
    """Boiler / heat source values exposed by the CT200 (read only)."""

    # Property name -> PointT resource path (used for freshness/availability).
    SOURCE_PATHS = {
        "supply_temperature": "/heatSources/actualSupplyTemperature",
        "return_temperature": "/heatSources/returnTemperature",
        "burner_modulation": "/heatSources/actualModulation",
        "pump_modulation": "/heatSources/CHpumpModulation",
        "flame_indication": "/heatSources/flameIndication",
        "flame": "/heatSources/flameIndication",
        "burner_mode": "/heatSources/flameIndication",
        "burner_starts": "/heatSources/numberOfStarts",
        "status_code": "/system/appliance/causeCode",
        "display_code": "/system/appliance/displayCode",
        "blocking_error": "/system/appliance/blockingError",
        "locking_error": "/system/appliance/lockingError",
        "maintenance_request": "/system/appliance/maintenanceRequest",
        "active_notifications": "/notifications",
        "anti_cycle_time": "/heatSources/antiFastCycleTime",
        # Power the CT200 requests from the boiler for heating circuit hc1 (%).
        "power_request": "/heatingCircuits/hc1/powerSetpoint",
    }

    def __init__(
        self,
        client: PointTRestClient,
        device_id: str,
        gateway_wrapper=None,
        hs_id: str = "hs1",
    ) -> None:
        """Initialize the heat source model."""
        self.client = client
        self.device_id = device_id
        self.hs_id = hs_id
        self._gateway_wrapper = gateway_wrapper
        self._supply_temperature: float | None = None
        self._return_temperature: float | None = None
        self._burner_modulation: float | None = None
        self._pump_modulation: float | None = None
        self._flame_indication: str | None = None
        self._burner_starts: float | None = None
        self._status_code: float | None = None
        self._display_code: str | None = None
        self._blocking_error: bool | None = None
        self._locking_error: bool | None = None
        self._maintenance_request: bool | None = None
        self._notifications: list[Any] | None = None
        self._anti_cycle_time: float | None = None
        self._power_request: float | None = None
        self._logged_unknown_modes: set[str] = set()
        self._update_initialized = False

    @property
    def id(self) -> str:
        """Return the heat source identifier (used in unique IDs)."""
        return self.hs_id

    @property
    def update_initialized(self) -> bool:
        """Return whether the model was updated at least once."""
        return self._update_initialized

    def source_path(self, attribute: str) -> str | None:
        """Return the PointT resource path backing a property."""
        return self.SOURCE_PATHS.get(attribute)

    def _cached(self, attribute: str) -> dict[str, Any] | None:
        if self._gateway_wrapper is None:
            return None
        return self._gateway_wrapper.get_cached_resource(self.SOURCE_PATHS[attribute])

    async def initialize(self) -> bool:
        """Read initial values from the gateway cache."""
        await self.update()
        return True

    async def update(self) -> None:
        """Refresh values from the bulk cache (no HTTP requests).

        Each field is parsed on its own; an unparseable value keeps the last
        confirmed one (the wrapper already rejects unusable payloads).
        """
        for attribute in (
            "supply_temperature",
            "return_temperature",
            "burner_modulation",
            "pump_modulation",
            "burner_starts",
            "status_code",
            "anti_cycle_time",
            "power_request",
        ):
            value = _as_float(self._cached(attribute))
            if value is not None:
                setattr(self, f"_{attribute}", value)

        flame = self._cached("flame_indication")
        if flame and isinstance(flame.get("value"), str):
            self._flame_indication = flame["value"]

        display = self._cached("display_code")
        if display and "value" in display and isinstance(display["value"], str):
            self._display_code = display["value"]

        for attribute in ("blocking_error", "locking_error", "maintenance_request"):
            value = _as_bool(self._cached(attribute))
            if value is not None:
                setattr(self, f"_{attribute}", value)

        notifications = self._cached("active_notifications")
        if notifications and isinstance(notifications.get("value"), list):
            self._notifications = notifications["value"]

        self._update_initialized = True

    # -- values ---------------------------------------------------------------

    @property
    def supply_temperature(self) -> float | None:
        """Return the boiler supply (flow) temperature in °C."""
        return self._supply_temperature

    @property
    def return_temperature(self) -> float | None:
        """Return the boiler return temperature in °C."""
        return self._return_temperature

    @property
    def temperature_spread(self) -> float | None:
        """Return supply minus return temperature in K."""
        if self._supply_temperature is None or self._return_temperature is None:
            return None
        return round(self._supply_temperature - self._return_temperature, 2)

    @property
    def power_request(self) -> float | None:
        """Return the power the controller requests from the boiler in %."""
        return self._power_request

    @property
    def burner_modulation(self) -> float | None:
        """Return the burner modulation in %."""
        return self._burner_modulation

    @property
    def pump_modulation(self) -> float | None:
        """Return the central-heating pump modulation in %."""
        return self._pump_modulation

    @property
    def flame_indication(self) -> str | None:
        """Return the raw flame indication (off/ch/dhw/...)."""
        return self._flame_indication

    @property
    def flame(self) -> bool | None:
        """Return True while the flame is on (value other than 'off')."""
        if self._flame_indication is None:
            return None
        return self._flame_indication.lower() != "off"

    @property
    def burner_mode(self) -> str | None:
        """Return the burner mode as enum value (off/ch/dhw/unknown)."""
        if self._flame_indication is None:
            return None
        mode = self._flame_indication.lower()
        if mode in BURNER_MODES and mode != "unknown":
            return mode
        if mode not in self._logged_unknown_modes:
            self._logged_unknown_modes.add(mode)
            _LOGGER.warning(
                "Unknown flame indication %r on %s; reported as 'unknown'",
                self._flame_indication,
                redact_id(self.device_id),
            )
        return "unknown"

    @property
    def burner_starts(self) -> int | None:
        """Return the burner start counter."""
        return None if self._burner_starts is None else int(self._burner_starts)

    @property
    def status_code(self) -> int | None:
        """Return the appliance operating/status (cause) code."""
        return None if self._status_code is None else int(self._status_code)

    @property
    def status_description(self) -> str | None:
        """Return the English description for the status code, if known."""
        return describe(self.status_code)

    def status_attributes(self, language: str | None) -> dict:
        """Description (German or English), display code and category."""
        code = self.status_code
        entry = STATUS_CODES.get(code) if code is not None else None
        return {
            "description": describe(code, language),
            "display_code": entry.display if entry else None,
            "category": entry.category if entry else None,
        }

    @property
    def display_code(self) -> str | None:
        """Return the display (fault) code.

        "" from PointT means the display was cleared and is reported as the
        (translated) state "none"; real codes are returned unchanged. None
        only if no valid value was ever received.
        """
        if self._display_code is None:
            return None
        return self._display_code or DISPLAY_CODE_NONE

    @property
    def blocking_error(self) -> bool | None:
        """Return whether a blocking error is active."""
        return self._blocking_error

    @property
    def locking_error(self) -> bool | None:
        """Return whether a locking error is active."""
        return self._locking_error

    @property
    def maintenance_request(self) -> bool | None:
        """Return whether maintenance is requested."""
        return self._maintenance_request

    @property
    def notifications(self) -> list[Any] | None:
        """Return the active notifications (at most 10 for attributes)."""
        if self._notifications is None:
            return None
        return self._notifications[:MAX_NOTIFICATIONS_ATTRIBUTE]

    @property
    def active_notifications(self) -> int | None:
        """Return the number of active notifications."""
        return None if self._notifications is None else len(self._notifications)

    @property
    def anti_cycle_time(self) -> float | None:
        """Return the anti fast-cycle time in minutes."""
        return self._anti_cycle_time
