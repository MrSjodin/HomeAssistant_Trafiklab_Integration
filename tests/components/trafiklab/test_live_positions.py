"""Tests for stop coordinates and live vehicle positions."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from google.transit import gtfs_realtime_pb2
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.trafiklab.api import TrafikLabAuthError
from custom_components.trafiklab.const import DOMAIN
from custom_components.trafiklab.diagnostics import async_get_config_entry_diagnostics
from custom_components.trafiklab.vehicle_positions import (
    async_get_manager,
    get_live_positions_entry,
    parse_vehicle_positions,
    upcoming_candidates,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

_API = "custom_components.trafiklab.api.TrafikLabApiClient"


def _local(minutes: int) -> str:
    """A timetable timestamp: Swedish local time without an offset."""
    now = datetime.now(ZoneInfo("Europe/Stockholm"))
    return (now + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S")


def _departure(trip_id: str, minutes: int, agency: str = "SL", **extra) -> dict:
    return {
        "scheduled": _local(minutes),
        "realtime": _local(minutes),
        "route": {"designation": "52", "direction": "Centrum", "transport_mode": "BUS"},
        "agency": {"name": agency},
        "trip": {"trip_id": trip_id, "start_date": "2027-01-01"},
        **extra,
    }


def _response(*departures: dict) -> dict:
    return {
        "stops": [
            {"id": "1", "lat": 59.0, "lon": 18.0, "transport_modes": ["BUS"]},
            {"id": "2", "lat": 59.2, "lon": 18.2, "transport_modes": ["BUS"]},
            {"id": "3", "lat": 10.0, "lon": 10.0, "transport_modes": ["TRAIN"]},
        ],
        "departures": list(departures),
    }


def _feed(trip_id: str, start_date: str = "20270101", age: int = 0) -> bytes:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    entity = feed.entity.add()
    entity.id = "1"
    entity.vehicle.trip.trip_id = trip_id
    entity.vehicle.trip.start_date = start_date
    entity.vehicle.position.latitude = 59.5
    entity.vehicle.position.longitude = 17.5
    entity.vehicle.timestamp = int(dt_util.utcnow().timestamp()) - age
    return feed.SerializeToString()


def _sensor_entry(hass: HomeAssistant, stop_id: str = "740000001", **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"api_key": "k", "stop_id": stop_id, "name": f"Stop {stop_id}", "sensor_type": "departure"},
        options={"transport_modes": ["bus"], **options},
        unique_id=f"{stop_id}_departure",
        version=3,
    )
    entry.add_to_hass(hass)
    return entry


def _shared_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"sensor_type": "live_positions", "gtfs_api_key": "secret-gtfs"},
        unique_id="gtfs_live_positions",
        version=3,
    )
    entry.add_to_hass(hass)
    return entry


async def _tick(hass: HomeAssistant) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)


def test_candidates_skip_unmatchable_departures() -> None:
    items = [
        _departure("later", 20, agency="Skånetrafiken"),
        _departure("passed", -10),
        _departure("cancelled", 5, canceled=True),
        _departure("unsupported", 6, agency="SJ"),
        _departure("next", 10),
    ]
    found = upcoming_candidates(items, "auto", dt_util.utcnow())
    assert [(c.trip_id, c.operator) for c in found] == [("next", "sl"), ("later", "skane")]
    overridden = upcoming_candidates(items, "ul", dt_util.utcnow())
    assert {c.operator for c in overridden} == {"ul"}


@pytest.mark.parametrize(
    ("start_date", "age", "found"),
    [("20270101", 0, True), ("", 0, True), ("20261231", 0, False), ("20270101", 3600, False)],
)
async def test_position_matching(hass: HomeAssistant, start_date: str, age: int, found: bool) -> None:
    now = dt_util.utcnow()
    manager = async_get_manager(hass)
    manager._feeds["sl"] = parse_vehicle_positions(_feed("t1", start_date, age), now)
    candidate = upcoming_candidates([_departure("t1", 5)], "auto", now)[0]
    assert (manager.find_position(candidate, now) is not None) is found


async def test_gtfs_key_is_asked_for_only_once(hass: HomeAssistant) -> None:
    first = _sensor_entry(hass, "1")
    second = _sensor_entry(hass, "2")

    with patch(f"{_API}.get_departures", return_value=_response()), patch(
        f"{_API}.get_vehicle_positions", return_value=b""
    ):
        assert await hass.config_entries.async_setup(first.entry_id)
        await hass.async_block_till_done()

        flow = await hass.config_entries.options.async_init(first.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"live_position": True})
        assert flow["step_id"] == "gtfs_key"
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"gtfs_api_key": " new "})
        await hass.async_block_till_done()
        assert flow["type"] == "create_entry"

        shared = get_live_positions_entry(hass)
        assert shared.data["gtfs_api_key"] == "new"
        assert "gtfs_api_key" not in first.data | first.options

        flow = await hass.config_entries.options.async_init(second.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"live_position": True})
        await hass.async_block_till_done()
        assert flow["type"] == "create_entry"
        assert second.options["live_position"] is True

        for entry in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)


async def test_new_sensor_without_key_skips_live_position(hass: HomeAssistant) -> None:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"sensor_type": "departure", "api_key": "k", "name": "X"}
    )
    with patch("custom_components.trafiklab.config_flow.validate_input", return_value={}), patch(
        "custom_components.trafiklab.async_setup_entry", return_value=True
    ):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"stop_id": "1", "live_position": True}
        )
        assert flow["step_id"] == "gtfs_key"

        with patch(f"{_API}.get_vehicle_positions", side_effect=TrafikLabAuthError("HTTP 403")):
            flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"gtfs_api_key": "bad"})
        assert flow["errors"] == {"gtfs_api_key": "invalid_api_key"}

        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        await hass.async_block_till_done()

    assert flow["type"] == "create_entry"
    assert flow["options"]["live_position"] is False
    assert get_live_positions_entry(hass) is None


async def test_tracker_follows_first_vehicle_with_position(hass: HomeAssistant) -> None:
    shared = _shared_entry(hass)
    entry = _sensor_entry(hass, live_position=True)
    response = _response(_departure("no-gps", 3), _departure("t2", 8))

    with patch(f"{_API}.get_departures", return_value=response), patch(
        f"{_API}.get_vehicle_positions", return_value=_feed("t2")
    ) as positions:
        # Setting up one entry of a domain sets up them all
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await _tick(hass)

        tracker = _entity_id(hass, "device_tracker", f"{entry.entry_id}_vehicle")
        state = hass.states.get(tracker)
        assert (state.attributes["latitude"], state.attributes["longitude"]) == (59.5, 17.5)
        assert state.attributes["trip_id"] == "t2"
        # A second tick inside the interval must not use more quota
        await async_get_manager(hass)._async_tick()
        assert positions.call_count == 1

        # The sensor sits at the average of the stops serving its transport mode
        sensor = hass.states.get(_entity_id(hass, "sensor", f"{entry.entry_id}_next_departure"))
        assert (sensor.attributes["latitude"], sensor.attributes["longitude"]) == (59.1, 18.1)

        await hass.config_entries.async_remove(shared.entry_id)
        await hass.async_block_till_done()
        assert "latitude" not in hass.states.get(tracker).attributes
        assert ir.async_get(hass).async_get_issue(DOMAIN, "live_positions_missing")

        # Turning the option off removes the tracker
        hass.config_entries.async_update_entry(entry, options={"live_position": False})
        await hass.async_block_till_done()
        assert _entity_id(hass, "device_tracker", f"{entry.entry_id}_vehicle") is None
        assert not ir.async_get(hass).async_get_issue(DOMAIN, "live_positions_missing")
        await hass.config_entries.async_unload(entry.entry_id)


async def test_rejected_key_starts_reauth_and_stays_private(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    shared = _shared_entry(hass)
    entry = _sensor_entry(hass, live_position=True)

    with patch(f"{_API}.get_departures", return_value=_response(_departure("t1", 5))), patch(
        f"{_API}.get_vehicle_positions",
        side_effect=TrafikLabAuthError("HTTP 403", http_status=403),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await _tick(hass)

        flows = hass.config_entries.flow.async_progress()
        assert [f["context"]["source"] for f in flows] == ["reauth"]
        diagnostics = await async_get_config_entry_diagnostics(hass, shared)
        assert "secret-gtfs" not in str(diagnostics)
        assert "secret-gtfs" not in caplog.text

        with patch(f"{_API}.get_vehicle_positions", return_value=b""):
            result = await hass.config_entries.flow.async_configure(
                flows[0]["flow_id"], {"gtfs_api_key": "fresh"}
            )
            await hass.async_block_till_done()
        assert result["reason"] == "reauth_successful"
        assert shared.data["gtfs_api_key"] == "fresh"
        await hass.config_entries.async_unload(entry.entry_id)
