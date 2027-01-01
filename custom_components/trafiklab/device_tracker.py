"""Vehicle tracker: live position of a sensor's next departure or arrival."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.device_tracker import SourceType
from homeassistant.components.device_tracker.config_entry import TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DIRECTION,
    CONF_LINE_FILTER,
    CONF_LIVE_POSITION,
    CONF_OPERATOR,
    CONF_SENSOR_TYPE,
    CONF_TRANSPORT_MODES,
    DOMAIN,
    OPERATOR_AUTO,
    SENSOR_TYPE_ARRIVAL,
    SENSOR_TYPE_DEPARTURE,
)
from .coordinator import TrafikLabCoordinator
from .map_icons import PICTURES, vehicle_icon
from .sensor import filter_realtime_items
from .vehicle_positions import (
    Candidate,
    VehiclePosition,
    async_get_manager,
    upcoming_candidates,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the vehicle tracker when live position is enabled."""
    config = {**entry.data, **entry.options}
    enabled = config.get(CONF_LIVE_POSITION) and config.get(CONF_SENSOR_TYPE) in (
        SENSOR_TYPE_DEPARTURE,
        SENSOR_TYPE_ARRIVAL,
    )
    if not enabled:
        registry = er.async_get(hass)
        if entity_id := registry.async_get_entity_id(
            "device_tracker", DOMAIN, f"{entry.entry_id}_vehicle"
        ):
            registry.async_remove(entity_id)
        return
    async_add_entities([TrafikLabVehicleTracker(hass.data[DOMAIN][entry.entry_id], entry)])


class TrafikLabVehicleTracker(CoordinatorEntity[TrafikLabCoordinator], TrackerEntity):
    """The first upcoming vehicle that reports a live position."""

    _attr_has_entity_name = True
    _attr_translation_key = "vehicle"
    # Trackers are diagnostic entities by default; this one is a main feature
    _attr_entity_category = None

    def __init__(self, coordinator: TrafikLabCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_vehicle"
        self._manager = async_get_manager(coordinator.hass)
        self._position: VehiclePosition | None = None
        self._candidate: Candidate | None = None

    @property
    def device_info(self) -> dict[str, Any]:
        return {
            "identifiers": {(DOMAIN, self._entry.entry_id)},
            "name": self._entry.data.get(CONF_NAME),
            "manufacturer": "Trafiklab",
            "model": "Public Transport",
        }

    @property
    def icon(self) -> str:
        """Icon for the followed vehicle, or the sensor's only transport mode."""
        if self._candidate:
            mode = (self._candidate.item.get("route") or {}).get("transport_mode")
        else:
            modes = {**self._entry.data, **self._entry.options}.get(CONF_TRANSPORT_MODES) or []
            mode = modes[0] if len(modes) == 1 else None
        return vehicle_icon(mode)

    @property
    def entity_picture(self) -> str:
        """Show the vehicle icon on the map instead of initials."""
        return PICTURES[self.icon]

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        return self._position.latitude if self._position else None

    @property
    def longitude(self) -> float | None:
        return self._position.longitude if self._position else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self._position or not self._candidate:
            return {}
        route = self._candidate.item.get("route") or {}
        speed = self._position.speed
        return {
            "line": route.get("designation", ""),
            "destination": route.get("direction", ""),
            "transport_mode": route.get("transport_mode", ""),
            "expected_time": self._candidate.time.isoformat(),
            "trip_id": self._candidate.trip_id,
            "operator": self._candidate.operator,
            "bearing": self._position.bearing,
            "speed_kmh": round(speed * 3.6, 1) if speed is not None else None,
            "position_timestamp": self._position.timestamp.isoformat(),
            "attribution": "Data from Trafiklab.se",
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._manager.async_register(self))

    def candidates(self, now: datetime) -> list[Candidate]:
        """Upcoming departures/arrivals passing the sensor's filters."""
        config = {**self._entry.data, **self._entry.options}
        key = "arrivals" if config.get(CONF_SENSOR_TYPE) == SENSOR_TYPE_ARRIVAL else "departures"
        items = filter_realtime_items(
            (self.coordinator.data or {}).get(key) or [],
            config.get(CONF_LINE_FILTER) or "",
            config.get(CONF_DIRECTION) or "",
            config.get(CONF_TRANSPORT_MODES) or [],
        )
        return upcoming_candidates(items, config.get(CONF_OPERATOR) or OPERATOR_AUTO, now)

    @callback
    def async_refresh_position(self) -> None:
        """Re-match against the latest feeds and publish the result."""
        self._update_position()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_refresh_position()
        self._manager.async_schedule()

    def _update_position(self) -> None:
        now = dt_util.utcnow()
        self._position = self._candidate = None
        for candidate in self.candidates(now):
            if position := self._manager.find_position(candidate, now):
                self._position, self._candidate = position, candidate
                return
