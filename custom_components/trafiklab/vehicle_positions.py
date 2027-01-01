"""Live vehicle positions from the GTFS Sweden 3 Realtime feeds.

One manager per Home Assistant instance serves every vehicle tracker. It makes at
most one feed request per interval, rotating over the operators currently needed,
so API usage does not grow with the number of sensors.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
import homeassistant.helpers.issue_registry as ir

from .api import (
    TrafikLabApiClient,
    TrafikLabApiError,
    TrafikLabAuthError,
    TrafikLabQuotaError,
)
from .const import (
    CONF_GTFS_API_KEY,
    CONF_REFRESH_INTERVAL,
    CONF_SENSOR_TYPE,
    DEFAULT_GTFS_INTERVAL,
    DOMAIN,
    OPERATOR_AUTO,
    SENSOR_TYPE_LIVE_POSITIONS,
    VEHICLE_POSITION_OPERATORS,
)

_LOGGER = logging.getLogger(__name__)

# Kept apart from hass.data[DOMAIN], which only holds sensor coordinators
DATA_MANAGER = f"{DOMAIN}_vehicle_positions"
ISSUE_MISSING_KEY = "live_positions_missing"

# Timetable API times are Swedish local time without an offset
_TIMETABLE_TZ = ZoneInfo("Europe/Stockholm")
_PASSED_GRACE = timedelta(seconds=60)
_MIN_MAX_AGE = 180
_QUOTA_BACKOFF = timedelta(minutes=15)

# Realtime API agency names, lowercased with everything but letters removed
_AGENCY_OPERATORS = {
    "sl": "sl",
    "storstockholmslokaltrafik": "sl",
    "ul": "ul",
    "upplandslokaltrafik": "ul",
    "östgötatrafiken": "otraf",
    "jlt": "jlt",
    "jönköpingslänstrafik": "jlt",
    "kronobergslänstrafik": "krono",
    "länstrafikenkronoberg": "krono",
    "klt": "klt",
    "kalmarlänstrafik": "klt",
    "gotlandskollektivtrafik": "gotland",
    "regiongotland": "gotland",
    "blekingetrafiken": "blekinge",
    "skånetrafiken": "skane",
    "hallandstrafiken": "halland",
    "värmlandstrafik": "varm",
    "länstrafikenörebro": "orebro",
    "vl": "vastmanland",
    "västmanlandslokaltrafik": "vastmanland",
    "dalatrafik": "dt",
    "xtrafik": "xt",
    "dintur": "dintur",
    "flixbus": "flixbus",
}


@dataclass(frozen=True)
class VehiclePosition:
    """A reported vehicle position for one trip."""

    latitude: float
    longitude: float
    timestamp: datetime
    start_date: str
    bearing: float | None = None
    speed: float | None = None  # metres per second


@dataclass(frozen=True)
class Candidate:
    """An upcoming departure/arrival that can be matched against a feed."""

    operator: str
    trip_id: str
    start_date: str
    time: datetime
    item: dict[str, Any]


class PositionConsumer(Protocol):
    """What the manager needs from a vehicle tracker."""

    def candidates(self, now: datetime) -> list[Candidate]: ...

    def async_refresh_position(self) -> None: ...


def get_live_positions_entry(hass: HomeAssistant) -> ConfigEntry | None:
    """Return the shared config entry holding the GTFS key, if there is one."""
    return next(
        (
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.data.get(CONF_SENSOR_TYPE) == SENSOR_TYPE_LIVE_POSITIONS
        ),
        None,
    )


def operator_for_agency(name: str | None) -> str | None:
    """Map a Realtime API agency name to a GTFS operator code."""
    return _AGENCY_OPERATORS.get(re.sub(r"[^a-zåäö]", "", (name or "").lower()))


def upcoming_candidates(
    items: list[dict[str, Any]], operator_override: str, now: datetime
) -> list[Candidate]:
    """Return matchable departures/arrivals, soonest first."""
    candidates: list[Candidate] = []
    for item in items:
        if item.get("canceled"):
            continue
        try:
            when = datetime.fromisoformat(item.get("realtime") or item.get("scheduled") or "")
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=_TIMETABLE_TZ)
        if when < now - _PASSED_GRACE:
            continue
        trip = item.get("trip") or {}
        if not (trip_id := trip.get("trip_id")):
            continue
        operator = (
            operator_override
            if operator_override != OPERATOR_AUTO
            else operator_for_agency((item.get("agency") or {}).get("name"))
        )
        if operator not in VEHICLE_POSITION_OPERATORS:
            continue
        start_date = (trip.get("start_date") or "").replace("-", "")
        candidates.append(Candidate(operator, trip_id, start_date, when, item))
    return sorted(candidates, key=lambda candidate: candidate.time)


def parse_vehicle_positions(
    payload: bytes, fetched_at: datetime
) -> dict[str, list[VehiclePosition]]:
    """Parse a VehiclePositions feed into positions per trip_id (run in executor)."""
    # Imported here so the protobuf modules are never loaded in the event loop
    from google.transit import gtfs_realtime_pb2

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(payload)
    positions: dict[str, list[VehiclePosition]] = {}
    for entity in feed.entity:
        vehicle = entity.vehicle
        if not vehicle.trip.trip_id or not vehicle.HasField("position"):
            continue
        position = vehicle.position
        if not position.latitude and not position.longitude:
            continue
        positions.setdefault(vehicle.trip.trip_id, []).append(
            VehiclePosition(
                latitude=round(position.latitude, 6),
                longitude=round(position.longitude, 6),
                timestamp=(
                    datetime.fromtimestamp(vehicle.timestamp, timezone.utc)
                    if vehicle.timestamp
                    else fetched_at
                ),
                start_date=vehicle.trip.start_date,
                bearing=position.bearing if position.HasField("bearing") else None,
                speed=position.speed if position.HasField("speed") else None,
            )
        )
    return positions


@callback
def async_get_manager(hass: HomeAssistant) -> VehiclePositionManager:
    """Return the shared manager, creating it on first use."""
    if DATA_MANAGER not in hass.data:
        hass.data[DATA_MANAGER] = VehiclePositionManager(hass)
    return hass.data[DATA_MANAGER]


class VehiclePositionManager:
    """Fetch VehiclePositions feeds on behalf of all vehicle trackers."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._consumers: set[PositionConsumer] = set()
        self._feeds: dict[str, dict[str, list[VehiclePosition]]] = {}
        self._attempts: dict[str, datetime] = {}
        self._wanted: list[str] = []
        self._last_request: datetime | None = None
        self._backoff_until: datetime | None = None
        self._rejected_key: str | None = None
        self.last_error: str | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._timer_due: datetime | None = None
        self._running = False
        self._job = HassJob(self._async_tick, cancel_on_shutdown=True)

    @property
    def interval(self) -> int:
        """Seconds between feed requests."""
        entry = get_live_positions_entry(self.hass)
        options = entry.options if entry else {}
        return int(options.get(CONF_REFRESH_INTERVAL) or DEFAULT_GTFS_INTERVAL)

    @callback
    def async_register(self, consumer: PositionConsumer) -> Callable[[], None]:
        """Start serving a tracker; returns the function that stops it."""
        self._consumers.add(consumer)
        if get_live_positions_entry(self.hass) is None:
            self._async_create_missing_issue()
        self.async_schedule()

        @callback
        def _unregister() -> None:
            self._consumers.discard(consumer)
            if not self._consumers:
                self._async_stop_timer()
                ir.async_delete_issue(self.hass, DOMAIN, ISSUE_MISSING_KEY)

        return _unregister

    @callback
    def async_schedule(self) -> None:
        """Make sure the next tick runs as soon as the interval allows."""
        if self._running or not self._consumers:
            return
        now = dt_util.utcnow()
        due = now
        if self._last_request:
            due = max(now, self._last_request + timedelta(seconds=self.interval))
        if self._timer_due and self._timer_due <= due:
            return
        self._async_start_timer((due - now).total_seconds())

    @callback
    def async_key_changed(self) -> None:
        """Forget earlier failures after the shared entry was (re)loaded."""
        self._rejected_key = None
        self._backoff_until = None
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_MISSING_KEY)
        self.async_schedule()

    @callback
    def async_entry_removed(self) -> None:
        """Drop all positions when the shared entry is deleted."""
        self._feeds.clear()
        # The entry is still listed while it is being removed
        if self._consumers:
            self._async_create_missing_issue()
        self._async_notify()

    def find_position(self, candidate: Candidate, now: datetime) -> VehiclePosition | None:
        """Return the current position of a candidate's vehicle, if known."""
        positions = self._feeds.get(candidate.operator, {}).get(candidate.trip_id)
        if not positions:
            return None
        # Each operator is only refreshed every len(wanted) intervals
        max_age = timedelta(
            seconds=max(_MIN_MAX_AGE, self.interval * (len(self._wanted) + 1))
        )
        matches = [
            position
            for position in positions
            if now - position.timestamp <= max_age
            and (
                position.start_date == candidate.start_date
                if position.start_date and candidate.start_date
                # Without a date, only the instance of the trip closest to now
                else abs(candidate.time - now) <= timedelta(hours=12)
            )
        ]
        return max(matches, key=lambda position: position.timestamp, default=None)

    def diagnostics(self) -> dict[str, Any]:
        """Return the manager's state, without any keys."""
        return {
            "trackers": len(self._consumers),
            "interval": self.interval,
            "operators_needed": self._wanted,
            "last_request": self._last_request.isoformat() if self._last_request else None,
            "last_error": self.last_error,
            "trips_with_position": {op: len(trips) for op, trips in self._feeds.items()},
        }

    @callback
    def _async_create_missing_issue(self) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_MISSING_KEY,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_MISSING_KEY,
        )

    @callback
    def _async_start_timer(self, delay: float) -> None:
        self._async_stop_timer()
        self._timer_due = dt_util.utcnow() + timedelta(seconds=delay)
        self._cancel_timer = async_call_later(self.hass, delay, self._job)

    @callback
    def _async_stop_timer(self) -> None:
        if self._cancel_timer:
            self._cancel_timer()
        self._cancel_timer = None
        self._timer_due = None

    @callback
    def _async_notify(self) -> None:
        for consumer in list(self._consumers):
            consumer.async_refresh_position()

    async def _async_tick(self, _now: datetime | None = None) -> None:
        self._cancel_timer = None
        self._timer_due = None
        if self._running:
            return
        self._running = True
        try:
            await self._async_fetch_next()
            self._async_notify()
        finally:
            self._running = False
            if self._consumers:
                self._async_start_timer(self.interval)

    async def _async_fetch_next(self) -> None:
        """Fetch the needed operator feed that was tried least recently."""
        now = dt_util.utcnow()
        self._wanted = sorted(
            {
                candidate.operator
                for consumer in self._consumers
                for candidate in consumer.candidates(now)
            }
        )
        self._feeds = {op: feed for op, feed in self._feeds.items() if op in self._wanted}

        entry = get_live_positions_entry(self.hass)
        if entry is None or entry.disabled_by or not self._wanted:
            return
        api_key = entry.data[CONF_GTFS_API_KEY]
        if api_key == self._rejected_key:
            return
        if self._backoff_until and now < self._backoff_until:
            return
        # Tolerate timer jitter, but never exceed one request per interval
        if self._last_request and now - self._last_request < timedelta(seconds=self.interval - 1):
            return

        never = datetime.min.replace(tzinfo=timezone.utc)
        operator = min(self._wanted, key=lambda op: self._attempts.get(op, never))
        self._attempts[operator] = self._last_request = now
        client = TrafikLabApiClient(api_key, session=async_get_clientsession(self.hass))
        try:
            payload = await client.get_vehicle_positions(operator)
            self._feeds[operator] = await self.hass.async_add_executor_job(
                parse_vehicle_positions, payload, now
            )
        except TrafikLabAuthError as err:
            self._rejected_key = api_key
            self._set_error(f"GTFS Realtime key rejected ({err})")
            entry.async_start_reauth(self.hass)
        except TrafikLabQuotaError as err:
            self._backoff_until = now + _QUOTA_BACKOFF
            self._set_error(f"GTFS Realtime quota exceeded ({err}), pausing")
        except TrafikLabApiError as err:
            self._set_error(f"Could not fetch positions for {operator}: {err}")
        except Exception as err:  # malformed protobuf and the like
            self._set_error(f"Could not read positions for {operator}: {type(err).__name__}")
        else:
            self.last_error = None

    def _set_error(self, message: str) -> None:
        # Warn once per distinct problem; repeats only at debug level
        log = _LOGGER.debug if message == self.last_error else _LOGGER.warning
        log("%s", message)
        self.last_error = message
