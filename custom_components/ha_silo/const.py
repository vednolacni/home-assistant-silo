"""Constants for the ha-silo integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "ha_silo"
MANUFACTURER: Final = "Silo"
DEFAULT_NAME: Final = "Silo"
USER_AGENT: Final = "ha-silo (Home Assistant)"

# Config entry data
CONF_SECONDARY_API_KEY: Final = "secondary_api_key"
CONF_SERVER_ID: Final = "server_id"
CONF_CREATE_MONITOR_KEY: Final = "create_monitor_key"
#: Id of the key the integration created, so it can delete it again.
CONF_CREATED_KEY_ID: Final = "created_key_id"

# Config entry options
OPT_PROFILE_ID: Final = "profile_id"
OPT_SCAN_INTERVAL: Final = "scan_interval"
OPT_PROFILE_PLAYERS: Final = "profile_players"
OPT_DEVICE_PLAYERS: Final = "device_players"
#: Ids of the profiles whose library dashboards may show. Without a choice
#: these are the profiles that have no PIN.
OPT_DASHBOARD_PROFILES: Final = "dashboard_profiles"
#: The same for the release calendars, when their key belongs to another account.
OPT_CALENDAR_PROFILES: Final = "calendar_profiles"
#: What was known when each of the two was chosen: the account the profiles belong
#: to, and which of the chosen ones had a PIN. Without it a choice does not count.
OPT_KNOWN: Final = {
    OPT_DASHBOARD_PROFILES: "dashboard_profiles_known",
    OPT_CALENDAR_PROFILES: "calendar_profiles_known",
}
#: Address of Silo's web app as the people at home reach it, for links to Silo.
OPT_PUBLIC_URL: Final = "public_url"
#: What starts Silo's app on the TV of a playback device, by the device's id.
OPT_LAUNCHERS: Final = "launchers"

DEFAULT_SCAN_INTERVAL: Final = 10
MIN_SCAN_INTERVAL: Final = 5
MAX_SCAN_INTERVAL: Final = 300

IDLE_INTERVAL: Final = 60
#: A session missing from one list is kept when a record of it is this fresh.
MISSING_GRACE: Final = 30.0
SERVER_INTERVAL: Final = 60
DIRECTORY_INTERVAL: Final = 1800
LIBRARY_INTERVAL: Final = 900
#: Wait for catalog events to settle before re-reading the library.
LIBRARY_DEBOUNCE: Final = 15.0
LATEST_COUNT: Final = 5
#: More new items than this in one batch are reported as one summary event.
LIBRARY_EVENT_LIMIT: Final = 10

#: Scopes of the key the integration offers to create for live updates.
MONITOR_KEY_LABEL: Final = "Home Assistant (ha-silo)"
MONITOR_KEY_SCOPES: Final = (
    "admin:monitor:read",
    "admin:sessions:control",
    "catalog:read",
    "watch:read",
    "watch:write",
)

# Events on the Home Assistant bus
EVENT_HA_SILO: Final = "ha_silo_event"
EVENT_PLAYBACK_STARTED: Final = "playback_started"
EVENT_PLAYBACK_PAUSED: Final = "playback_paused"
EVENT_PLAYBACK_RESUMED: Final = "playback_resumed"
EVENT_PLAYBACK_STOPPED: Final = "playback_stopped"
EVENT_CREDITS_STARTED: Final = "credits_started"
EVENT_LIBRARY_ITEM_ADDED: Final = "library_item_added"
EVENT_LIBRARY_ITEMS_ADDED: Final = "library_items_added"
EVENT_LIBRARY_ITEM_REMOVED: Final = "library_item_removed"
EVENT_LIBRARY_ITEMS_REMOVED: Final = "library_items_removed"
EVENT_REQUEST_SUBMITTED: Final = "request_submitted"
EVENT_REQUEST_APPROVED: Final = "request_approved"
EVENT_REQUEST_DECLINED: Final = "request_declined"
EVENT_REQUEST_AVAILABLE: Final = "request_available"
EVENT_REQUEST_FAILED: Final = "request_failed"

PLAYBACK_EVENTS: Final = (
    EVENT_PLAYBACK_STARTED,
    EVENT_PLAYBACK_PAUSED,
    EVENT_PLAYBACK_RESUMED,
    EVENT_PLAYBACK_STOPPED,
    EVENT_CREDITS_STARTED,
)
LIBRARY_EVENTS: Final = (
    EVENT_LIBRARY_ITEM_ADDED,
    EVENT_LIBRARY_ITEMS_ADDED,
    EVENT_LIBRARY_ITEM_REMOVED,
    EVENT_LIBRARY_ITEMS_REMOVED,
)
REQUEST_EVENTS: Final = (
    EVENT_REQUEST_SUBMITTED,
    EVENT_REQUEST_APPROVED,
    EVENT_REQUEST_DECLINED,
    EVENT_REQUEST_AVAILABLE,
    EVENT_REQUEST_FAILED,
)

#: Key of the event entity of the library. For the library card that entity stands
#: for the library itself, see ``library_api``.
KEY_LIBRARY: Final = "library"

# Services
SERVICE_SEND_MESSAGE: Final = "send_message"
SERVICE_TERMINATE_SESSION: Final = "terminate_session"
SERVICE_SCAN_LIBRARY: Final = "scan_library"
SERVICE_REFRESH_METADATA: Final = "refresh_metadata"
SERVICE_MARK_WATCHED: Final = "mark_watched"
SERVICE_SET_FAVORITE: Final = "set_favorite"
SERVICE_SEARCH: Final = "search"
SERVICE_GET_ITEM: Final = "get_item"
SERVICE_GET_REQUESTS: Final = "get_requests"
SERVICE_APPROVE_REQUEST: Final = "approve_request"
SERVICE_DECLINE_REQUEST: Final = "decline_request"

ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_LIBRARY_ID: Final = "library_id"
ATTR_LIBRARY_TYPE: Final = "library_type"
ATTR_MODE: Final = "mode"
#: Name or id of the profile an action acts as.
ATTR_PROFILE: Final = "profile"
ATTR_CONTENT_ID: Final = "content_id"
ATTR_WATCHED: Final = "watched"
ATTR_FAVORITE: Final = "favorite"
ATTR_QUERY: Final = "query"
ATTR_MEDIA_TYPE: Final = "media_type"
ATTR_LIMIT: Final = "limit"
ATTR_MESSAGE: Final = "message"
ATTR_TITLE: Final = "title"
ATTR_REASON: Final = "reason"
ATTR_REQUEST_ID: Final = "request_id"
ATTR_VIEW: Final = "view"

#: Words people use for a library type, mapped to Silo's own type names.
LIBRARY_TYPE_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "movies": ("movie", "movies"),
    "series": ("series", "tv", "tvshows", "shows", "show"),
    "mixed": ("mixed",),
    "audiobooks": ("audiobook", "audiobooks"),
    "ebooks": ("ebook", "ebooks", "book", "books"),
    "manga": ("manga",),
    "podcasts": ("podcast", "podcasts"),
}
