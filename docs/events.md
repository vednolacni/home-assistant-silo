# Events

Part of the [Silomatic documentation](../README.md#documentation).

Silomatic fires `silomatic_event` on the Home Assistant event bus. The field `type` says what
happened, and `config_entry_id` says on which server.

```yaml
triggers:
  - trigger: event
    event_type: silomatic_event
    event_data:
      type: playback_started
```

The event entities `event.silomatic_playback`, `event.silomatic_library` and
`event.silomatic_requests` show the last event of their kind, with the fields as
attributes. They differ from the event in three ways:

- The type is in the attribute `event_type`, and `config_entry_id` is missing.
- A field without a value is left out.
- The login name and Silo's IDs of people, devices and sessions are left out, because
  every user of Home Assistant can read an entity: `username`, `user_id`, `profile_id`,
  `device_id`, `session_id`, `requested_by_user_id` and `requested_by_profile_id`. An
  automation that needs one of them listens to the event.

This page describes the playback and library events. What happens to a media request
(`request_submitted` and four more types) is in [Media requests](requests.md).

## Playback events

`type` is `playback_started`, `playback_paused`, `playback_resumed` or
`playback_stopped`. All four have the same fields. A field that Silo does not know is
`null`.

| Field | Content |
|---|---|
| `title` | Full title, for example "Harbor S01E02 - Low Water" |
| `media_title`, `series_title`, `season_number`, `episode_number` | Its parts |
| `media_type` | For example `movie` or `episode` |
| `content_id` | Silo's ID of the item |
| `username`, `user_id` | The account |
| `profile_name`, `profile_id` | The profile |
| `device_id`, `device_platform`, `client_name` | The device and the app |
| `position`, `duration` | In seconds. The position is the last one the player reported, which can be up to 20 seconds old |
| `progress_percent` | 0 to 100 |
| `play_method`, `stream_location` | As on the [media player](entities.md#media-players) |
| `session_id` | Silo's ID of the session |
| `end_reason` | Only with `playback_stopped`, and only if known: see below |

| `end_reason` | Meaning |
|---|---|
| `stopped` | Stopped by the viewer |
| `terminated` | Ended by an administrator, for example with `silomatic.terminate_session` |
| `expired` | The player stopped responding |
| `aborted` | Aborted by the server |
| `replaced` | Continues in a new session |

What is already playing when Home Assistant starts does not fire `playback_started`.

**A pause or a resume with the TV's own remote arrives late**, also with live updates.
Silo hears of it only with the next report of its app: with the app for Android TV that
took up to ten seconds. A pause that Home Assistant sends is there at once.

A fifth type, `credits_started`, says that a playback has reached the end credits. It
has the same fields and one more, `credits_start`, and comes only for titles for which
Silo knows where the credits begin. See
[When the end credits begin](viewing.md#when-the-end-credits-begin).

## Library events

| `type` | Fields |
|---|---|
| `library_item_added` | Those in the next table |
| `library_items_added` | `count`, and `content_ids` with up to 50 IDs |
| `library_item_removed` | `content_id` only, because the item is gone |
| `library_items_removed` | `count`, and `content_ids` with up to 50 IDs |

More than ten additions or removals at once are reported as one event with a `count`, so
that a large import does not flood your phone.

Library events name only what the chosen profile can see. In `library_items_added`,
`content_ids` holds items the profile was seen to see. To keep the load on the server
small, Silomatic checks at most the 20 newest of those that are not among the newest 50
movies and 50 episodes of the profile. `count` is the number of new items without
those that the check found to be hidden. After a very large import it can therefore
include some items the profile cannot see, but never their IDs. If Silomatic finds no item
the profile can see, there is no event.

Fields of `library_item_added`. A field without a value is left out:

| Field | Content |
|---|---|
| `content_id`, `title`, `media_type`, `year` | The item. `media_type` is `movie` or `episode` |
| `added_at` | When it was added, as Silo reports it |
| `series_id`, `series_title`, `season_number`, `episode_number`, `air_date` | For episodes |
| `episode_labels` | `air_date` if the series is told apart by dates, not numbers |
| `genres`, `runtime` (minutes), `content_rating`, `rating_tmdb`, `rating_imdb` | Details |
| `overview` | Description, at most 300 characters |

## When a library event is late or missing

Silomatic checks a change before it announces it, because Silo also calls an item "added"
when it enters a second library, and "removed" when it leaves one of two. That takes
time:

- **Usually**, an event comes about 15 seconds after the last change. While a scan keeps
  changing things, it comes at least every two minutes or so.
- **Files Silo has not matched yet** are held back for 10 minutes. If Silo identifies the
  file in that time, you get one event with the final title instead of one with a
  provisional title.
- **Removals** wait 10 minutes and are then checked again, because a file that is being
  replaced is gone for a moment as well. They need live updates from a key with
  `admin:monitor:read`, and those made while the connection is down are not reported.
- **Without live updates**, Silomatic looks for new items every 15 minutes, among the newest
  50 movies and 50 episodes.

You get no event for:

- items that Silo added more than 24 hours ago, whatever changed about them since;
- items that arrived while Home Assistant or the integration was not running;
- new items other than movies and episodes;
- new items that the chosen profile cannot see. If Silo does not answer that question
  after three tries, there is usually no event either.
