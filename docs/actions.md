# Actions

Part of the [Silomatic documentation](../README.md#documentation).

Some rules apply to all of them:

- `silomatic.send_message` and `silomatic.terminate_session` target media players. The others
  target a server; give `config_entry_id` only if you have more than one.
- A library is named by its ID or by its name. A profile is named by its ID or by
  its name, and must belong to the account of the key. Without `profile`, the
  profile chosen for the integration is used.
- Only administrators of Home Assistant can use `silomatic.scan_library`,
  `silomatic.refresh_metadata` and the three actions for media requests.
- Other users of Home Assistant can use `silomatic.search`, `silomatic.get_item`,
  `silomatic.mark_watched` and `silomatic.set_favorite` only as a profile that is released
  under **Profiles for the dashboard** in the [options](setup.md#options). For any other
  profile the action fails and says so.
- Both rules count for a script that such a user starts as well. Automations, and scripts
  that no user started, can use every action and every profile of the key's account. So
  can administrators.
- `content_id` is Silo's ID of an item. You get it from `silomatic.search`, from the
  library events and from the `media_content_id` of a media player.

| Action | Name in the interface | Response | Needs |
|---|---|---|---|
| `silomatic.send_message` | Send message | optional | `admin:monitor:read`, `admin:sessions:control` |
| `silomatic.terminate_session` | End session | none | `admin:monitor:read`, `admin:sessions:control` |
| `silomatic.scan_library` | Scan library | optional | Administrator's key **without scopes** |
| `silomatic.refresh_metadata` | Refresh metadata | optional | Administrator's key **without scopes** |
| `silomatic.search` | Search library | always | `catalog:read` |
| `silomatic.get_item` | Get item details | always | `catalog:read` |
| `silomatic.mark_watched` | Mark as watched | none | `catalog:read`, `watch:write` |
| `silomatic.set_favorite` | Set favorite | none | `catalog:read`, `watch:write` |
| `silomatic.get_requests` | Get media requests | always | `admin:monitor:read` |
| `silomatic.approve_request` | Approve media request | none | Administrator's key **without scopes** |
| `silomatic.decline_request` | Decline media request | none | Administrator's key **without scopes** |

The three actions for media requests are described in [Media requests](requests.md).
The player of a playback device that is paired with a TV also takes Home Assistant's own
`media_player.play_media`: see [Start a title on a TV](launch.md).

## `silomatic.send_message`

Shows a message in every session of the targeted media players.

| Field | Required | Meaning |
|---|:---:|---|
| `message` | yes | The text, at most 2048 characters |
| `title` | no | A heading, at most 256 characters. Some apps do not show it |

```yaml
action: silomatic.send_message
target:
  entity_id: media_player.silomatic_living_room_tv
data:
  message: Dinner is ready.
response_variable: result
```

The response has one entry for each media player:

```yaml
media_player.silomatic_living_room_tv:
  status: sent
  sessions: 1
  accepted: 1
  acknowledged: 1
```

| Key | Meaning |
|---|---|
| `status` | `sent`: Silo took the message for at least one session. `no_session`: nothing is playing there. `failed`: there were sessions, but Silo took the message for none of them |
| `sessions` | Sessions the message was meant for |
| `accepted` | Sessions for which Silo took the message |
| `acknowledged` | Sessions whose app confirmed that it received the message |
| `error` | The reason, in English. Only with `failed` |
| `error_code` | The same reason as a word that does not change, for templates. Only with `failed` |

| `error_code` | Meaning |
|---|---|
| `no_live_control` | The app has no live control connection |
| `command_superseded` | The session got a newer command first |
| `session_gone` | The session has ended |
| `control_denied` | The key may not control playback |
| `command_failed` | Anything else, for example because Silo cannot be reached |

`sent` with `acknowledged: 0` means that Silo passed the message on but the app did
not confirm it in time. It may or may not have been shown. Even a confirmation says
that the app received the message, not that somebody read it.

If you do not ask for a response, a player on which nothing plays or which cannot be
reached makes the action fail with an error instead.

## `silomatic.terminate_session`

Ends what the media player shows and withdraws its right to keep streaming. Use it
when stop is not enough. The optional `reason` (at most 1024 characters) is sent to
the app, which may show it.

```yaml
action: silomatic.terminate_session
target:
  entity_id: media_player.silomatic_living_room_tv
data:
  reason: The server is going down for maintenance.
```

## `silomatic.scan_library`

Starts looking for new, changed and removed files. All fields are optional; without
any it scans all libraries.

| Field | Meaning |
|---|---|
| `library_id` | ID or name of one library |
| `library_type` | Only libraries of this type: `movies`, `series`, `mixed`, `audiobooks`, `ebooks`, `podcasts`, `manga` |
| `config_entry_id` | The server, if you have several |

```yaml
action: silomatic.scan_library
data:
  library_type: movies
```

The response `scans` lists the libraries with `library_id`, `name`, `type`, `mode`
and `status`. It says that the scans were started, not that they are done.

## `silomatic.refresh_metadata`

Loads descriptions, artwork and other metadata again. It takes the same fields as
`scan_library`, and `mode`: `quick` (the default) refreshes only items that need it,
`full` refreshes all of them and takes much longer.

```yaml
action: silomatic.refresh_metadata
data:
  library_id: Movies
  mode: quick
```

The response `jobs` lists the libraries with `library_id`, `name`, `type`, `job_id`,
`kind` and `state`.

## `silomatic.search`

| Field | Required | Meaning |
|---|:---:|---|
| `query` | yes | What to look for |
| `media_type` | no | `movie`, `series`, `episode`, `audiobook`, `ebook`, `manga`, or `video` for movies and series |
| `library_id` | no | ID or name of one library |
| `limit` | no | Number of items, 1 to 50. Default: 10 |
| `profile` | no | The profile to search as |
| `config_entry_id` | no | The server, if you have several |

```yaml
action: silomatic.search
data:
  query: northern lights
  media_type: movie
  limit: 5
response_variable: found
```

The response has `items`, `total` and `total_exact`. `total` is the number of all
matches, and `total_exact` is `false` if it is only an estimate. The fields of an item
are those of [`library_item_added`](events.md#library-events).

## `silomatic.get_item`

Returns the details of one item. Fields: `content_id` (required), `profile`,
`config_entry_id`.

```yaml
action: silomatic.get_item
data:
  content_id: "{{ found['items'][0].content_id }}"
response_variable: item
```

In addition to the fields of a search result, it returns the full `overview`,
`ratings`, `cast` (up to ten names), `watched`, `favorite` and `artwork`. The artwork
links expire soon, so use them at once and do not store them.

## `silomatic.mark_watched`

Fields: `content_id` (required), `watched` (default `true`; `false` marks the item as
unwatched), `profile`, `config_entry_id`. A season or series includes all its
episodes.

```yaml
action: silomatic.mark_watched
data:
  content_id: "{{ state_attr('media_player.silomatic_anna', 'media_content_id') }}"
  profile: Anna
```

## `silomatic.set_favorite`

Fields: `content_id` (required), `favorite` (default `true`; `false` removes it),
`profile`, `config_entry_id`.

```yaml
action: silomatic.set_favorite
data:
  content_id: "{{ state_attr('media_player.silomatic_anna', 'media_content_id') }}"
  favorite: true
  profile: Anna
```
