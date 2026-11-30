"""Bosch base entity."""
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


class BoschCoordinatorEntity(CoordinatorEntity):
    """Coordinator entity that is only available while its source path is fresh.

    `CoordinatorEntity.available` covers a failed coordinator update (total
    outage). On partial outages the coordinator still succeeds, so each entity
    additionally requires that its own PointT resource path was validly
    received within STALE_AFTER (see RestGatewayWrapper.is_path_fresh).
    """

    _source_path: str | None = None

    @property
    def available(self) -> bool:
        """Return True if the coordinator succeeded and the source is fresh."""
        if not super().available:
            return False
        if self._source_path is None:
            return True
        gateway = getattr(self, "_gateway", None) or getattr(self, "_gateway_wrapper", None)
        is_path_fresh = getattr(gateway, "is_path_fresh", None)
        if is_path_fresh is None:
            return True
        return bool(is_path_fresh(self._source_path))


class BoschEntity:
    """Bosch base entity class."""

    def __init__(self, **kwargs):
        """Initialize the entity."""
        self.hass = kwargs.get("hass")
        self._bosch_object = kwargs.get("bosch_object")
        self._gateway = kwargs.get("gateway")
        self._uuid = kwargs.get("uuid")

    @property
    def name(self):
        """Return the name of the entity."""
        return self._name

    @property
    def device_info(self) -> DeviceInfo:
        """Get attributes about the device."""
        return DeviceInfo(
            identifiers=self._domain_identifier,
            manufacturer=self._gateway.device_model,
            model=self._gateway.device_type,
            name=self.device_name,
            sw_version=self._gateway.firmware,
            hw_version=self._uuid,
            via_device=(DOMAIN, self._uuid),
        )


def resolve_source_path(bosch_object, attribute: str) -> str | None:
    """Return the resource path behind `attribute` of a zone/HC/DHW object."""
    source_path = getattr(bosch_object, "source_path", None)
    if not callable(source_path):
        return None
    path = source_path(attribute)
    return path if isinstance(path, str) else None
