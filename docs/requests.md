# Media requests

Part of the [Silomatic documentation](../README.md#documentation).

People who use your Silo server can ask for a movie or a series it does not
have yet. Silomatic tells Home Assistant when that happens and what becomes of the
request, and lets you approve or decline it from an automation, a script or a
notification on your phone.

> **Not tried with real requests yet.** The counters and the list were read from
> one real Silo server, but requests were switched off there and the list was
> empty. The events and both decisions were built from Silo's published API and
> tested only with a stand-in for the server. If something behaves differently,
> please [report it](https://github.com/vednolacni/home-assistant-silo/issues).

## What you need

| Part | API key of an administrator |
|---|---|
| Events, the event entity and `silomatic.get_requests` | Without scopes, or with the scope `admin:monitor:read`. |
| `silomatic.approve_request` and `silomatic.decline_request` | Without scopes. Silo has no scope for decisions. |

Silomatic tries out what each key may do and offers only that. Requests must also
be switched on in Silo. After switching them on or off, reload the integration.

## Events

What happens to a request appears in two places: as an event `silomatic_event` on
the event bus, and in the event entity **Media requests**
(`event.silomatic_requests`).

| Event type | What happened |
|---|---|
| `request_submitted` | Somebody asked for a title, and the request awaits approval. |
| `request_approved` | The request was approved, by a person or by a rule of the server. |
| `request_declined` | It was declined. |
| `request_available` | The title has arrived in the library. |
| `request_failed` | It could not be fulfilled. |

Every event has the same data:

| Field | Content |
|---|---|
| `type` | The event type. In the entity it is the attribute `event_type`. |
| `request_id` | Silo's ID of the request. The actions need it. |
| `title`, `year` | What was asked for. |
| `media_type` | `movie` or `series`. |
| `seasons` | The numbers of the seasons, if only some were asked for. |
| `status` | `pending`, `approved`, `queued`, `downloading` or `completed`. |
| `outcome` | `active`, `declined`, `cancelled` or `failed`. |
| `requested_by` | The name of the profile, or of its account if the profile is not known. Empty if neither is. |
| `requested_by_profile_id`, `requested_by_user_id` | Silo's IDs of the two. Only in the event, not in the entity. |

## Actions

Only administrators of Home Assistant can use these three actions, and automations
can. The list names what everybody on the server asked for, and a decision counts
for all of them.

### `silomatic.get_requests`

Returns the requests of one stage, the newest first.

| Field | Default | What it does |
|---|---|---|
| `view` | `needs_approval` | `needs_approval`, `in_progress`, `failed` or `done`. Declined and cancelled requests are in `done`. |
| `limit` | `50` | The largest number of requests, from 1 to 50. |
| `config_entry_id` | none | Which server. Only needed if you have set up more than one. |

```yaml
action: silomatic.get_requests
data:
  view: in_progress
response_variable: answer
```

The response has a list `requests` and `has_more`, which is true when the
server holds more than it returned. A request in it looks like this:

```yaml
request_id: "42"
title: Granite Tide
year: 2024
media_type: movie
status: downloading
outcome: active
requested_by: Marta
created_at: "2026-12-20T12:00:00.000Z"
download:
  percent: 40
  phase: downloading
```

What the server does not say is left out.

### `silomatic.approve_request` and `silomatic.decline_request`

| Field | Default | What it does |
|---|---|---|
| `request_id` | none, required | The ID from an event or from `silomatic.get_requests`. |
| `reason` | none | Only for declining: one line of at most 500 characters that Silo stores with the request. |
| `config_entry_id` | none | Which server. Only needed if you have set up more than one. |

```yaml
action: silomatic.decline_request
data:
  request_id: "42"
  reason: We already have the director's cut.
```

If somebody else decided first, the action fails with a message that says so,
and nothing is changed.

## Decide from your phone

This automation sends a notification with two buttons for every new request and
carries out what you tap. Replace `notify.mobile_app_my_phone` with your
phone.

```yaml
alias: Decide media requests on the phone
mode: queued
triggers:
  - trigger: event
    id: submitted
    event_type: silomatic_event
    event_data:
      type: request_submitted
  - trigger: event
    id: tapped
    event_type: mobile_app_notification_action
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: submitted
        sequence:
          - action: notify.mobile_app_my_phone
            data:
              title: New media request
              message: >-
                {{ trigger.event.data.requested_by or 'Somebody' }} asks for
                {{ trigger.event.data.title }}{% if trigger.event.data.year %}
                ({{ trigger.event.data.year }}){% endif %}
              data:
                tag: "silo-request-{{ trigger.event.data.request_id }}"
                actions:
                  - action: "SILO_APPROVE_{{ trigger.event.data.request_id }}"
                    title: Approve
                  - action: "SILO_DECLINE_{{ trigger.event.data.request_id }}"
                    title: Decline
      - conditions:
          - condition: trigger
            id: tapped
          - condition: template
            value_template: "{{ trigger.event.data.action.startswith('SILO_APPROVE_') }}"
        sequence:
          - action: silomatic.approve_request
            data:
              request_id: "{{ trigger.event.data.action | replace('SILO_APPROVE_', '') }}"
      - conditions:
          - condition: trigger
            id: tapped
          - condition: template
            value_template: "{{ trigger.event.data.action.startswith('SILO_DECLINE_') }}"
        sequence:
          - action: silomatic.decline_request
            data:
              request_id: "{{ trigger.event.data.action | replace('SILO_DECLINE_', '') }}"
```

**Whoever gets the notification can decide.** An automation may always use the
two actions, whoever tapped the button. Send it only to phones of people who
are allowed to make this decision.

With more than one Silo server, add `config_entry_id` to the two actions and to
`event_data`, and make one automation for each server.

## Limits and honest notes

- **Up to about a minute late.** Silo does not announce requests, so Silomatic
  asks. It reads the counters of requests once a minute and the list when they
  have changed, and the list every five minutes in any case.
- **Steps can be skipped.** If a request is approved and arrives between two
  readings, there is only the event for the last step. A request that is made
  and closed between two readings is not noticed at all.
- **Nothing is announced at the start.** What happened while Home Assistant was
  not running is not made up for.
- **Fifty requests per stage.** Silomatic follows the newest 50 requests that
  await approval and the newest 50 in progress. Older ones have no events.
- **When several requests close at once**, their events may take a few minutes,
  because Silomatic looks up no more than one page after each reading.
- **A cancelled request has no event.** The person who asked withdrew it.
- **Declining also works on an approved request**, as long as Silo has not sent
  it to a download server.
- **Names are in the events.** Home Assistant stores the titles and who asked
  for them in its history, like any other event entity. Exclude
  `event.silomatic_requests` from the recorder if you do not want that.
