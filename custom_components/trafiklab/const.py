"""Constants for the Trafiklab integration."""
from typing import Final

DOMAIN: Final = "trafiklab"

# Configuration keys
CONF_API_KEY: Final = "api_key"
CONF_STOP_ID: Final = "stop_id"
CONF_SITE_ID: Final = "site_id"
CONF_LINE_NUMBER: Final = "line_number"
CONF_LINE_FILTER: Final = "line_filter"
CONF_DIRECTION: Final = "direction"
CONF_TRANSPORT_MODE: Final = "transport_mode"
CONF_SENSOR_TYPE: Final = "sensor_type"
CONF_TIME_WINDOW: Final = "time_window"
CONF_REFRESH_INTERVAL: Final = "refresh_interval"
CONF_UPDATE_CONDITION: Final = "update_condition"
CONF_NAME: Final = "name"
# Resrobot-specific config keys
CONF_ORIGIN_TYPE: Final = "origin_type"
CONF_ORIGIN: Final = "origin"
CONF_DESTINATION_TYPE: Final = "destination_type"
CONF_DESTINATION: Final = "destination"
CONF_VIA: Final = "via"
CONF_AVOID: Final = "avoid"
CONF_MAX_WALKING_DISTANCE: Final = "max_walking_distance"
CONF_MAX_TRIP_DURATION: Final = "max_trip_duration"
CONF_TRANSPORT_MODES: Final = "transport_modes"
CONF_INCLUDE_PLATFORM: Final = "include_platform"
CONF_REALTIME_API_KEY: Final = "realtime_api_key"
# Shared config key: max number of departures/arrivals/trips to return
CONF_MAX_RESULTS: Final = "max_results"


# Live vehicle position (Departure/Arrival sensors)
CONF_LIVE_POSITION: Final = "live_position"
CONF_OPERATOR: Final = "operator"
CONF_GTFS_API_KEY: Final = "gtfs_api_key"
OPERATOR_AUTO: Final = "auto"
# Operators with a GTFS Sweden 3 VehiclePositions feed
VEHICLE_POSITION_OPERATORS: Final = (
    "sl", "ul", "otraf", "jlt", "krono", "klt", "gotland", "blekinge", "skane",
    "halland", "varm", "orebro", "vastmanland", "dt", "xt", "dintur", "flixbus",
)
GTFS_VEHICLE_POSITIONS_URL: Final = (
    "https://opendata.samtrafiken.se/gtfs-rt-sweden/{operator}/VehiclePositionsSweden.pb"
)
# The shared config entry that holds the GTFS Sweden 3 Realtime key
LIVE_POSITIONS_UNIQUE_ID: Final = "gtfs_live_positions"
LIVE_POSITIONS_TITLE: Final = "Live positions"
# At 120 s a 31-day month is ~22,300 requests (Bronze quota: 30,000)
DEFAULT_GTFS_INTERVAL: Final = 120
MINIMUM_GTFS_INTERVAL: Final = 15

# Sensor types
# Not a sensor: marks the shared live positions config entry
SENSOR_TYPE_LIVE_POSITIONS: Final = "live_positions"
SENSOR_TYPE_DEPARTURE: Final = "departure"
SENSOR_TYPE_ARRIVAL: Final = "arrival"
SENSOR_TYPE_RESROBOT: Final = "resrobot_travel_search"

# Default values
DEFAULT_SCAN_INTERVAL: Final = 300  # 5 minutes in seconds
MINIMUM_SCAN_INTERVAL: Final = 60   # 1 minute minimum
DEFAULT_NAME: Final = "Trafiklab"
DEFAULT_TIME_WINDOW: Final = 60  # minutes
DEFAULT_UPDATE_CONDITION: Final = ""  # empty means always update
DEFAULT_MAX_RESULTS: Final = 10  # matches historical hardcoded limit

# The Trafiklab Timetable (Realtime) API always returns departures/arrivals within a
# fixed 60-minute window starting at the requested (or current) time. To support a
# configured CONF_TIME_WINDOW greater than this, the coordinator issues one extra API
# call per additional 60-minute chunk and merges the results. See
# coordinator.TrafikLabCoordinator._fetch_realtime_window.
REALTIME_WINDOW_MINUTES: Final = 60


# API endpoints
API_BASE_URL: Final = "https://realtime-api.trafiklab.se/v1"
DEPARTURES_ENDPOINT: Final = "/departures"
ARRIVALS_ENDPOINT: Final = "/arrivals"
STOP_LOOKUP_ENDPOINT: Final = "/stops/name"
TRIP_DETAILS_ENDPOINT: Final = "/trips"

# Resrobot API
RESROBOT_BASE_URL: Final = "https://api.resrobot.se/v2.1"
RESROBOT_TRAVEL_SEARCH_ENDPOINT: Final = "/trip"
RESROBOT_LOCATION_ENDPOINT: Final = "/location.name"

# Transport modes
TRANSPORT_MODES = {
    "bus": "BUS",
    "metro": "METRO",
    "train": "TRAIN",
    "tram": "TRAM",
    "boat": "SHIP"
}

# Resrobot products bitmask per transport mode (request-side filtering)
# Values are additive bitmasks as documented at trafiklab.se/api/our-apis/resrobot-v21/common/
# BUS = 128 (local buses) + 8 (express buses / Flygbussar) = 136
# TRAIN = 2 (high-speed / Arlanda Express) + 4 (regional / IC) + 16 (local trains) = 22
# METRO = 32, TRAM = 64, BOAT = 256 (ferries)
RESROBOT_PRODUCTS_MAP: dict[str, int] = {
    "bus": 136,
    "train": 22,
    "metro": 32,
    "tram": 64,
    "boat": 256,
}

# Service names
SERVICE_STOP_LOOKUP: Final = "stop_lookup"
SERVICE_UPDATE_NOW: Final = "update_now"
SERVICE_TRAVEL_SEARCH: Final = "travel_search"
SERVICE_TRIP_DETAILS: Final = "trip_details"
SERVICE_REALTIME_SEARCH: Final = "realtime_search"

# Service fields
ATTR_SEARCH_QUERY: Final = "search_query"
ATTR_STOPS_FOUND: Final = "stops_found"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_TRIP_ID: Final = "trip_id"
ATTR_START_DATE: Final = "start_date"
ATTR_DATETIME: Final = "datetime"

# Attributes
ATTR_STOP_NAME: Final = "stop_name"
ATTR_LINE: Final = "line"
ATTR_DESTINATION: Final = "destination"
ATTR_DIRECTION: Final = "direction"
ATTR_EXPECTED_TIME: Final = "expected_time"
ATTR_REAL_TIME: Final = "real_time"
ATTR_TRANSPORT_MODE: Final = "transport_mode"
ATTR_DEVIATIONS: Final = "deviations"

# Error messages
ERROR_API_KEY_INVALID: Final = "Invalid API key"
ERROR_STOP_NOT_FOUND: Final = "Stop not found"
ERROR_CONNECTION: Final = "Connection error"
