"""Bosch base entity."""
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .devices import device_info_for, heat_source_device_info


class BoschCoordinatorEntity(CoordinatorEntity):
    """Coordinator entity that is only available while its source path is fresh.

    `CoordinatorEntity.available` covers a failed coordinator update (total
    outage). On partial outages the coordinator still succeeds, so each entity
    additionally requires that its own PointT resource path was validly
    received within STALE_AFTER (see RestGatewayWrapper.is_path_fresh).
    """

    _source_path: str | None = None

    async def async_added_to_hass(self) -> None:
        """Take the state from the data already polled.

        The first coordinator refresh runs before the platforms add their
        entities, so entities that keep a cached value would stay unknown
        until the next poll. Home Assistant writes the first state itself.
        """
        await super().async_added_to_hass()
        if self.coordinator.last_update_success:
            self._refresh_from_cache()

    def _refresh_from_cache(self) -> None:
        """Update cached values from the wrapper without writing state."""

    def _handle_coordinator_update(self) -> None:
        """Refresh cached values, then write the state."""
        self._refresh_from_cache()
        super()._handle_coordinator_update()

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
    """Bosch base entity class.

    Entity names are short and prefixed by the (translated) device name;
    the device is derived from the backing object (see devices.py).
    """

    _attr_has_entity_name = True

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
        return device_info_for(self._uuid, self._gateway, self._bosch_object)


def resolve_source_path(bosch_object, attribute: str) -> str | None:
    """Return the resource path behind `attribute` of a zone/HC/DHW object."""
    source_path = getattr(bosch_object, "source_path", None)
    if not callable(source_path):
        return None
    path = source_path(attribute)
    return path if isinstance(path, str) else None


class BoschHeatSourceEntity(BoschCoordinatorEntity):
    """Base for heat-source (boiler) entities, using the modern entity pattern.

    New entities only: `has_entity_name` + `translation_key`, unique ID
    `<uuid>_hs1_<key>` and a device identified by the pair
    `(DOMAIN, "<uuid>_hs1")` below the CT200 device.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator, gateway, heat_source, uuid: str, description) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._gateway = gateway
        self._heat_source = heat_source
        self._uuid = uuid
        self._attr_translation_key = description.key
        self._attr_unique_id = f"{uuid}_{heat_source.id}_{description.key}"
        self._source_path = heat_source.source_path(description.source)
        self._extra_source_paths = tuple(
            path
            for path in (heat_source.source_path(source) for source in description.extra_sources)
            if path
        )
        self._attr_device_info = heat_source_device_info(uuid, heat_source.id, gateway)

    @property
    def available(self) -> bool:
        """Available while the main and all additional source paths are fresh."""
        if not super().available:
            return False
        return all(self._gateway.is_path_fresh(path) for path in self._extra_source_paths)
