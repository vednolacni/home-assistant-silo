"""Actions for media requests: list them, approve one, decline one."""

from __future__ import annotations

from typing import Any

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
import voluptuous as vol

from .api import SiloConflictError, SiloError, SiloNotFoundError
from .const import (
    ATTR_LIMIT,
    ATTR_REASON,
    ATTR_REQUEST_ID,
    ATTR_VIEW,
    DOMAIN,
    SERVICE_APPROVE_REQUEST,
    SERVICE_DECLINE_REQUEST,
    SERVICE_GET_REQUESTS,
)
from .hub import Capability
from .requests import (
    MAX_REQUESTS,
    REQUEST_VIEWS,
    VIEW_NEEDS_APPROVAL,
    has_more,
    page_rows,
    request_summary,
    requester,
)
from .services import (
    _SERVER_FIELDS,
    _async_get_entry,
    _optional,
    _request_error,
    _require,
    _required_text,
    _text,
)
from .shelf import is_id

#: The contract sets no limit. The text is shown to the person who asked.
MAX_DECLINE_REASON_LENGTH = 500
#: Problem the server names when an administrator switched requests off.
CODE_SWITCHED_OFF = "capability_disabled"


def _one_line(value: Any) -> str:
    """Validate a text and put it on one line."""
    return " ".join(cv.string(value).split())


GET_REQUESTS_SCHEMA = vol.Schema(
    {
        **_SERVER_FIELDS,
        vol.Optional(ATTR_VIEW, default=VIEW_NEEDS_APPROVAL): vol.All(
            cv.string, vol.Lower, vol.In(REQUEST_VIEWS)
        ),
        vol.Optional(ATTR_LIMIT, default=MAX_REQUESTS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_REQUESTS)
        ),
    }
)
APPROVE_REQUEST_SCHEMA = vol.Schema(
    {**_SERVER_FIELDS, vol.Required(ATTR_REQUEST_ID): _required_text}
)
DECLINE_REQUEST_SCHEMA = vol.Schema(
    {
        **_SERVER_FIELDS,
        vol.Required(ATTR_REQUEST_ID): _required_text,
        vol.Optional(ATTR_REASON): vol.All(_one_line, _text(MAX_DECLINE_REASON_LENGTH)),
    }
)


async def _async_get_requests(call: ServiceCall) -> ServiceResponse:
    """Handle the action that lists media requests."""
    entry = _async_get_entry(call)
    client = _require(entry, Capability.REQUESTS)
    try:
        page = await client.admin_requests(view=call.data[ATTR_VIEW], limit=call.data[ATTR_LIMIT])
    except SiloError as err:
        raise _request_error(err) from err
    profiles = entry.runtime_data.server.profiles
    return {
        "requests": [request_summary(row, requester(row, profiles)) for row in page_rows(page)],
        "has_more": has_more(page),
    }


def _not_found(request_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="media_request_not_found",
        translation_placeholders={"request_id": request_id},
    )


async def _async_decide(call: ServiceCall, action: str) -> None:
    """Approve or decline one request, and let the events follow at once."""
    entry = _async_get_entry(call)
    client = _require(entry, Capability.REQUEST_DECISIONS)
    request_id: str = call.data[ATTR_REQUEST_ID]
    if not is_id(request_id):
        # It would become part of a path.
        raise _not_found(request_id)
    coordinator = entry.runtime_data.requests
    try:
        await client.decide_request(request_id, action, reason=_optional(call, ATTR_REASON))
    except SiloNotFoundError as err:
        raise _not_found(request_id) from err
    except SiloConflictError as err:
        if err.code == CODE_SWITCHED_OFF:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="media_requests_disabled",
                translation_placeholders={"server": entry.title},
            ) from err
        if coordinator is not None:
            # Somebody else was faster: show what they decided.
            await coordinator.async_refresh()
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="media_request_already_decided",
            translation_placeholders={"error": str(err)},
        ) from err
    except SiloError as err:
        raise _request_error(err) from err
    if coordinator is not None:
        await coordinator.async_refresh()


async def _async_approve_request(call: ServiceCall) -> None:
    """Handle the action that approves a media request."""
    await _async_decide(call, "approve")


async def _async_decline_request(call: ServiceCall) -> None:
    """Handle the action that declines a media request."""
    await _async_decide(call, "decline")


@callback
def async_setup_request_services(hass: HomeAssistant) -> None:
    """Register the actions for media requests. Called once, from ``async_setup``.

    The list says what everybody on the server asked for, and a decision counts
    for all of them. So Home Assistant lets only its administrators use these.
    Automations run without a user and may as well.
    """
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_REQUESTS,
        _async_get_requests,
        GET_REQUESTS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass, DOMAIN, SERVICE_APPROVE_REQUEST, _async_approve_request, APPROVE_REQUEST_SCHEMA
    )
    async_register_admin_service(
        hass, DOMAIN, SERVICE_DECLINE_REQUEST, _async_decline_request, DECLINE_REQUEST_SCHEMA
    )
