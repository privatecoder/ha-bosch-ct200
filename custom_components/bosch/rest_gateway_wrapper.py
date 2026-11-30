"""REST Gateway Wrapper for OAuth2 API client."""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any, Callable, TYPE_CHECKING

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import DEVICE_ID, STALE_AFTER, UUID
from .exceptions import PointTTransientError
from .rest_dhw_circuit import RestDhwCircuit
from .rest_heating_circuit import RestHeatingCircuit
from .rest_zone import RestZone

if TYPE_CHECKING:
    from .pointt_rest_client import PointTRestClient

_LOGGER = logging.getLogger(__name__)


class RestGatewayWrapper:
    """Gateway wrapper for modeled CT200 PointT resources."""

    SYSTEM_CONTROL_ENDPOINTS = [
        "/devices/device1/thermostat/childLock/enabled",
        "/system/awayMode/enabled",
        "/system/autoAway/enabled",
        "/system/openWindowDetection/enabled",
        "/gateway/notificationLight/enabled",
        "/system/sensors/temperatures/offset",
        "/system/awayMode/temperature",
        "/system/openWindowDetection/duration",
        "/system/openWindowDetection/temperature",
        "/gateway/pirSensitivity",
        "/gateway/ui/splashScreen",
    ]
    SYSTEM_SENSOR_ENDPOINTS = [
        "/system/sensors/humidity/indoor_h1",
        "/system/sensors/temperatures/outdoor_t1",
        "/system/sensors/temperatures/indoorAirDigital",
        "/system/sensors/temperatures/indoorChip",
        "/system/sensors/temperatures/indoorPCB",
    ]
    SYSTEM_ENDPOINTS = [*SYSTEM_CONTROL_ENDPOINTS, *SYSTEM_SENSOR_ENDPOINTS]
    ZONE_CORE_ENDPOINTS = [
        "/zones/zn1/temperatureActual",
        "/zones/zn1/temperatureHeatingSetpoint",
        "/zones/zn1/userMode",
        "/zones/zn1/status",
        "/zones/zn1/name",
        "/zones/zn1/actualValvePosition",
        "/zones/zn1/timeToNextSetpoint",
        "/zones/zn1/optimumStartState",
        "/zones/zn1/optimumStartHeatupRate",
        "/zones/zn1/openWindowDetection/enabled",
        "/zones/zn1/openWindowDetection/status",
    ]
    ZONE_SUPPLEMENTAL_ENDPOINTS = [
        "/zones/zn1/nextSetpoint",
        "/zones/zn1/manualTemperatureHeating",
        "/zones/zn1/clockProgram",
        "/zones/zn1/clockOverride/temperatureHeating",
    ]
    ZONE_ENDPOINTS = [*ZONE_CORE_ENDPOINTS, *ZONE_SUPPLEMENTAL_ENDPOINTS]
    HEATING_CIRCUIT_CORE_ENDPOINTS = [
        "/heatingCircuits/hc1/supplyTemperatureSetpoint",
        "/heatingCircuits/hc1/minOutdoorTemp",
        "/heatingCircuits/hc1/nightThreshold",
        "/heatingCircuits/hc1/suWiThreshold",
        "/heatingCircuits/hc1/boostMode",
        "/heatingCircuits/hc1/operatingSeason",
        "/heatingCircuits/hc1/boostRemainingTime",
    ]
    HEATING_CIRCUIT_SUPPLEMENTAL_ENDPOINTS = [
        "/heatingCircuits/hc1/heatCurveMax",
        "/heatingCircuits/hc1/heatCurveMin",
        "/heatingCircuits/hc1/maxSupply",
        "/heatingCircuits/hc1/minSupply",
        "/heatingCircuits/hc1/roomInfluence",
        "/heatingCircuits/hc1/nightSwitchMode",
        "/heatingCircuits/hc1/suWiSwitchMode",
        "/heatingCircuits/hc1/type",
        "/heatingCircuits/hc1/control",
        "/heatingCircuits/hc1/buildingHeatup",
        "/heatingCircuits/hc1/setpointOptimization",
        "/heatingCircuits/hc1/boostDuration",
        "/heatingCircuits/hc1/boostTemperature",
    ]
    HEATING_CIRCUIT_ENDPOINTS = [
        *HEATING_CIRCUIT_CORE_ENDPOINTS,
        *HEATING_CIRCUIT_SUPPLEMENTAL_ENDPOINTS,
    ]
    DHW_CORE_ENDPOINTS = [
        "/dhwCircuits/dhw1/actualTemp",
        "/dhwCircuits/dhw1/hotWaterSystem",
        "/dhwCircuits/dhw1/state",
        "/dhwCircuits/dhw1/thermalDisinfect/lastResult",
        "/dhwCircuits/dhw1/thermalDisinfect/state",
        "/dhwCircuits/dhw1/thermalDisinfect/time",
        "/dhwCircuits/dhw1/thermalDisinfect/weekDay",
    ]
    DHW_SUPPLEMENTAL_ENDPOINTS = [
        "/dhwCircuits/dhw1/operationMode",
        "/dhwCircuits/dhw1/extraDhw",
        "/dhwCircuits/dhw1/extraDhwDuration",
        "/dhwCircuits/dhw1/temperatureLevels/high",
    ]
    DHW_ENDPOINTS = [*DHW_CORE_ENDPOINTS, *DHW_SUPPLEMENTAL_ENDPOINTS]
    MODELLED_ENDPOINTS = [
        *ZONE_ENDPOINTS,
        *SYSTEM_ENDPOINTS,
        *HEATING_CIRCUIT_ENDPOINTS,
        *DHW_ENDPOINTS,
    ]
    BULK_REQUEST_GROUPS = {
        "zone_core": ZONE_CORE_ENDPOINTS,
        "system_sensors": SYSTEM_SENSOR_ENDPOINTS,
        "heating_circuit_core": HEATING_CIRCUIT_CORE_ENDPOINTS,
        "dhw_core": DHW_CORE_ENDPOINTS,
        "system_controls": SYSTEM_CONTROL_ENDPOINTS,
        "zone_supplemental": ZONE_SUPPLEMENTAL_ENDPOINTS,
        "heating_circuit_supplemental": HEATING_CIRCUIT_SUPPLEMENTAL_ENDPOINTS,
        "dhw_supplemental": DHW_SUPPLEMENTAL_ENDPOINTS,
    }
    BULK_PRIMARY_ENDPOINTS = [
        path
        for paths in BULK_REQUEST_GROUPS.values()
        for path in paths
    ]
    BULK_BLACKLIST = {"/zones/zn1/humidity"}
    # Enumerated leaves: only these (case-insensitive) string values are
    # usable. Anything else (unknown text, booleans, numbers) is rejected so it
    # can never be mapped to a wrong state such as "heat".
    ENUM_ENDPOINTS = {
        "/zones/zn1/userMode": frozenset({"manual", "automatic", "off"}),
    }
    # Leaves the models parse with float(). A received value only counts as
    # valid if it is a finite number (0 is valid).
    NUMERIC_ENDPOINTS = frozenset(
        {
            "/zones/zn1/temperatureActual",
            "/zones/zn1/temperatureHeatingSetpoint",
            "/zones/zn1/actualValvePosition",
            "/zones/zn1/timeToNextSetpoint",
            "/zones/zn1/optimumStartHeatupRate",
            "/zones/zn1/nextSetpoint",
            "/zones/zn1/manualTemperatureHeating",
            "/zones/zn1/clockProgram",
            "/zones/zn1/clockOverride/temperatureHeating",
            "/heatingCircuits/hc1/supplyTemperatureSetpoint",
            "/heatingCircuits/hc1/minOutdoorTemp",
            "/heatingCircuits/hc1/nightThreshold",
            "/heatingCircuits/hc1/suWiThreshold",
            "/heatingCircuits/hc1/boostRemainingTime",
            "/heatingCircuits/hc1/heatCurveMax",
            "/heatingCircuits/hc1/heatCurveMin",
            "/heatingCircuits/hc1/maxSupply",
            "/heatingCircuits/hc1/minSupply",
            "/heatingCircuits/hc1/roomInfluence",
            "/heatingCircuits/hc1/boostDuration",
            "/heatingCircuits/hc1/boostTemperature",
            "/dhwCircuits/dhw1/actualTemp",
            "/dhwCircuits/dhw1/thermalDisinfect/time",
            "/dhwCircuits/dhw1/extraDhwDuration",
            "/dhwCircuits/dhw1/temperatureLevels/high",
            *SYSTEM_SENSOR_ENDPOINTS,
            "/system/sensors/temperatures/offset",
            "/system/awayMode/temperature",
            "/system/openWindowDetection/duration",
            "/system/openWindowDetection/temperature",
        }
    )

    def __init__(self, client: PointTRestClient, entry: ConfigEntry, hass=None):  # type: ignore[name-defined]
        """Initialize the gateway wrapper.

        Args:
            client: PointTRestClient instance
            entry: Config entry for this integration
            hass: Home Assistant instance (used to start reauth on write failures)

        Raises:
            ValueError: If config entry is missing required keys
        """
        self.client = client
        self.entry = entry
        self.hass = hass
        self.uuid = entry.data.get(UUID)
        self.device_id = entry.data.get(DEVICE_ID)
        if not self.uuid or not self.device_id:
            _LOGGER.error("Config entry missing required keys: uuid=%s, device_id=%s", self.uuid, self.device_id)
            raise ValueError("Invalid config entry: missing uuid or device_id")
        self._zones = {}
        self._resource_cache: dict[str, Any] = {}
        self._bulk_blacklist: set[str] = set(self.BULK_BLACKLIST)
        # Monotonic time of the last *validly received* payload per path.
        # Optimistic writes never touch this.
        self._last_valid: dict[str, float] = {}
        self._clock: Callable[[], float] = time.monotonic
        self._heating_circuits = []
        self._rest_heating_circuits = []
        self._dhw_circuits = []
        self.device_name = None
        self.firmware = None
        self.product_id = None
        self.device_model = "Bosch"  # Manufacturer name
        self.device_type = "CT200 (EasyControl)"  # Model name

        _LOGGER.debug("Initialized RestGatewayWrapper for device %s", self.device_id)

    @property
    def heating_circuits(self):
        """Return the climate-facing circuit list."""
        return self._heating_circuits

    @property
    def zones(self):
        """Return zones list."""
        return list(self._zones.values())

    @property
    def dhw_circuits(self):
        """Return DHW circuits."""
        return self._dhw_circuits

    @property
    def rest_heating_circuits(self):
        """Return REST heating circuits list."""
        return self._rest_heating_circuits

    @property
    def system_cache(self) -> dict[str, Any]:
        """Return the system endpoint cache (read-only view)."""
        return {
            path: payload
            for path, payload in self._resource_cache.items()
            if path in self.SYSTEM_ENDPOINTS
        }

    @property
    def bulk_cache(self) -> dict[str, Any]:
        """Return the bulk cache (read-only view)."""
        return self._resource_cache

    @property
    def bulk_blacklist(self) -> set[str]:
        """Return blacklisted bulk endpoints."""
        return self._bulk_blacklist

    async def initialize(self) -> bool:
        """Initialize the gateway - fetch device info and create zone objects.

        Returns:
            True if successful
        """
        try:
            device_info = await self.client.get_device_info()
            self.device_name = f"Bosch CT200 ({self.device_id})"
            self.firmware = device_info.get("firmware")
            self.product_id = device_info.get("product_id")

            # Create the modeled zone.
            zone = RestZone(
                client=self.client,
                zone_id="zn1",
                device_id=self.device_id,
                gateway_wrapper=self,
            )

            # Initialize zone
            if await zone.initialize():
                self._zones["zn1"] = zone
                self._heating_circuits.append(zone)
                _LOGGER.debug("Created and initialized zone zn1")
            else:
                _LOGGER.warning("Failed to initialize zone zn1")

            # Create the modeled heating circuit.
            hc = RestHeatingCircuit(
                client=self.client,
                hc_id="hc1",
                device_id=self.device_id,
                gateway_wrapper=self,
            )

            # Initialize heating circuit
            if await hc.initialize():
                self._rest_heating_circuits.append(hc)
                _LOGGER.debug("Created and initialized heating circuit hc1")
            else:
                _LOGGER.warning("Failed to initialize heating circuit hc1")

            # Create the modeled DHW circuit.
            dhw = RestDhwCircuit(
                client=self.client,
                dhw_id="dhw1",
                device_id=self.device_id,
                gateway_wrapper=self,
            )

            # Initialize DHW circuit
            if await dhw.initialize():
                self._dhw_circuits.append(dhw)
                _LOGGER.debug("Created and initialized DHW circuit dhw1")
            else:
                _LOGGER.warning("Failed to initialize DHW circuit dhw1")

            _LOGGER.info(
                "Initialized gateway %s (firmware: %s, zones: %d, REST heating circuits: %d, DHW circuits: %d)",
                self.device_id,
                self.firmware,
                len(self._zones),
                len(self._rest_heating_circuits),
                len(self._dhw_circuits),
            )
            return True

        except ConfigEntryAuthFailed:
            # Let HA trigger the reauth flow rather than retrying forever.
            raise
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Failed to initialize gateway: %s", err)
            return False

    def get_cached_resource(self, path: str) -> dict[str, Any] | None:
        """Return a cached resource payload if available."""
        return self._resource_cache.get(path)

    def is_path_fresh(self, path: str) -> bool:
        """Return True if `path` was validly received within STALE_AFTER.

        Paths that were never received (or only written optimistically) are
        not fresh. The cached last value is kept for diagnostics only.
        """
        received = self._last_valid.get(path)
        if received is None:
            return False
        return (self._clock() - received) <= STALE_AFTER.total_seconds()

    @classmethod
    def _is_usable_payload(cls, path: str, payload: Any) -> bool:
        """Return True if a payload carries a value the models can use.

        Requires a `value` key with a non-null scalar. Numeric leaves (see
        NUMERIC_ENDPOINTS, or payload type floatValue) must be finite numbers;
        0 is a legitimate value. Empty payloads, null, NaN/inf, unparseable
        strings and nested structures are not usable.
        """
        if not isinstance(payload, dict) or "value" not in payload:
            return False
        value = payload["value"]
        if value is None or isinstance(value, (dict, list)):
            return False
        allowed = cls.ENUM_ENDPOINTS.get(path)
        if allowed is not None:
            return isinstance(value, str) and value.lower() in allowed
        if path in cls.NUMERIC_ENDPOINTS or payload.get("type") == "floatValue":
            if isinstance(value, bool):
                return False
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                # OverflowError: JSON integer beyond the float range.
                return False
            return math.isfinite(number)
        return isinstance(value, (str, bool, int, float))

    @classmethod
    def _extract_bulk_payloads(cls, response_data: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        """Normalize bulk response into usable payloads and failures."""
        payloads: dict[str, Any] = {}
        failures: dict[str, Any] = {}

        if not isinstance(response_data, list):
            return payloads, {"__root__": response_data}

        for gateway_entry in response_data:
            if not isinstance(gateway_entry, dict):
                continue
            resource_entries = gateway_entry.get("resourcePaths")
            if not isinstance(resource_entries, list):
                # Malformed container: its paths simply count as missing.
                continue
            for resource_entry in resource_entries:
                if not isinstance(resource_entry, dict):
                    continue
                path = resource_entry.get("resourcePath")
                if not isinstance(path, str):
                    continue
                server_status = resource_entry.get("serverStatus")
                gateway_response = resource_entry.get("gatewayResponse")
                if (
                    server_status == 200
                    and isinstance(gateway_response, dict)
                    and gateway_response.get("status") == 200
                    and cls._is_usable_payload(path, gateway_response.get("payload"))
                ):
                    payloads[path] = gateway_response["payload"]
                else:
                    failures[path] = resource_entry

        return payloads, failures

    async def _update_bulk_cache(self) -> set[str]:
        """Fetch the CT200 payload set via PointT bulk requests.

        Returns the set of expected paths that did not yield a valid payload in
        this cycle (request failed, error status, or missing from the answer).

        Raises:
            UpdateFailed: if not a single expected path was validly received
                (total outage, including an unexpected response structure or
                only empty/unusable payloads), if nothing could be requested
                (all paths blacklisted) or the client cannot do bulk reads.
            ConfigEntryAuthFailed: credentials rejected -> reauth.
            PointTTransientError: token refresh failed temporarily; the cycle
                is aborted instead of re-trying the refresh for every group.
        """
        if not hasattr(self.client, "post_bulk_resources"):
            raise UpdateFailed(
                f"Client for {self.device_id} does not support PointT bulk reads"
            )

        expected_paths: set[str] = set()
        seen_paths: set[str] = set()
        for group_name, group_paths in self.BULK_REQUEST_GROUPS.items():
            bulk_paths = [
                path
                for path in group_paths
                if path not in self._bulk_blacklist and path not in seen_paths
            ]
            if not bulk_paths:
                continue
            expected_paths.update(bulk_paths)

            response_data = None
            for attempt in range(2):
                try:
                    response_data = await self.client.post_bulk_resources(bulk_paths)
                    break
                except (ConfigEntryAuthFailed, PointTTransientError):
                    # Auth rejections must reach HA (reauth); transient token
                    # refresh failures abort the cycle (UpdateFailed upstream).
                    raise
                except Exception as err:  # pylint: disable=broad-except
                    if attempt == 1:
                        _LOGGER.warning(
                            "Bulk fetch failed for %s group %s (%d endpoints): %s",
                            self.device_id,
                            group_name,
                            len(bulk_paths),
                            err,
                        )
                        _LOGGER.debug(
                            "Rejected bulk group %s endpoints: %s",
                            group_name,
                            bulk_paths,
                        )
                        response_data = None

            if response_data is None:
                continue

            try:
                payloads, failures = self._extract_bulk_payloads(response_data)
            except Exception as err:  # pylint: disable=broad-except
                # A defective group must never discard the other groups; its
                # paths count as failed and keep their previous receive time.
                _LOGGER.warning(
                    "Unusable bulk answer for %s group %s: %s",
                    self.device_id,
                    group_name,
                    err,
                )
                continue
            # Only paths requested by this group count; anything else in the
            # answer is ignored rather than trusted.
            requested = set(bulk_paths)
            received_at = self._clock()
            for path, payload in payloads.items():
                if path not in requested:
                    continue
                self._resource_cache[path] = payload
                self._last_valid[path] = received_at
                seen_paths.add(path)

            for path, failure in failures.items():
                if path not in requested:
                    continue
                if isinstance(failure, dict) and failure.get("serverStatus") == 403:
                    self._bulk_blacklist.add(path)

        # Anything requested but not validly received counts as failed,
        # including paths silently omitted from the answer.
        failed_paths = expected_paths - seen_paths

        if not expected_paths:
            # E.g. every modeled path was blacklisted after 403 answers: a
            # poll that requested nothing must not report success.
            raise UpdateFailed(
                f"No PointT resources left to request for {self.device_id} "
                f"({len(self._bulk_blacklist)} blacklisted)"
            )
        if not (expected_paths & seen_paths):
            raise UpdateFailed(
                f"No valid data from Bosch PointT for any of {len(expected_paths)} "
                f"resources of {self.device_id}"
            )

        if failed_paths:
            _LOGGER.debug(
                "Bulk cycle for %s: %d/%d resources valid, failed: %s",
                self.device_id,
                len(expected_paths) - len(failed_paths),
                len(expected_paths),
                sorted(failed_paths),
            )
        return failed_paths

    def _start_reauth(self) -> None:
        """Start the reauth flow for this entry, if possible."""
        if self.hass is None:
            return
        try:
            self.entry.async_start_reauth(self.hass)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Could not start reauth for %s: %s", self.device_id, err)

    async def set_resource_value(self, path: str, value: Any) -> bool:
        """Write a value and optimistically update the local cache.

        The optimistic cache value does not count as validly received, so it
        never refreshes a path's freshness timestamp.

        Returns:
            True on success.

        Raises:
            HomeAssistantError: if the write failed for any reason (HTTP error,
                timeout, network/transient error, rejected credentials). The
                cache keeps the last confirmed value in that case. Rejected
                credentials additionally start the reauth flow.
        """
        try:
            result = await self.client.set_resource(path, value)
        except ConfigEntryAuthFailed as err:
            self._start_reauth()
            raise HomeAssistantError(
                f"Writing {path} failed: Bosch rejected the stored credentials; "
                "re-authentication is required"
            ) from err
        except PointTTransientError as err:
            raise HomeAssistantError(
                f"Writing {path} failed: Bosch cloud temporarily unavailable ({err})"
            ) from err
        except asyncio.TimeoutError as err:
            raise HomeAssistantError(f"Writing {path} failed: request timed out") from err
        except aiohttp.ClientResponseError as err:
            raise HomeAssistantError(
                f"Writing {path} failed: HTTP {err.status} {err.message}".rstrip()
            ) from err
        except aiohttp.ClientError as err:
            raise HomeAssistantError(f"Writing {path} failed: network error ({err})") from err

        if not result:
            raise HomeAssistantError(f"Writing {path} failed: rejected by Bosch cloud")

        cached = dict(self._resource_cache.get(path, {}))
        cached["id"] = path
        cached["value"] = value
        self._resource_cache[path] = cached
        return True

    async def update(self) -> None:
        """Update all gateway data.

        Fetches latest zone, circuit, and system endpoint data from the API.
        """
        try:
            await self._update_bulk_cache()

            # Update all zone objects
            for zone in self._zones.values():
                await zone.update()

            # Update all REST heating circuit objects
            for hc in self._rest_heating_circuits:
                await hc.update()

            # Update all DHW circuit objects
            for dhw in self._dhw_circuits:
                await dhw.update()

            _LOGGER.debug("Updated gateway data for %s", self.device_id)

        except (ConfigEntryAuthFailed, UpdateFailed, PointTTransientError):
            raise
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error updating gateway data: %s", err)
            raise

    async def close(self) -> None:
        """Close the gateway and cleanup resources."""
        try:
            # PointTRestClient uses hass session, no need to close
            _LOGGER.debug("Closed RestGatewayWrapper for device %s", self.device_id)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error closing gateway: %s", err)
