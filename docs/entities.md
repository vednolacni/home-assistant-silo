# Entities

Part of the [ha-silo documentation](../README.md#documentation).

All entities belong to a device for the server, except those of a playback device,
which has a device of its own named after it, for example "Living room TV (Silo)".

**Entity IDs** start with `ha_silo_`, for example `sensor.ha_silo_active_streams`. If
you gave the server a name other than "Silo", the name follows: a server named
"Cabin" has `sensor.ha_silo_cabin_active_streams`. If two entities would get the
same ID, for example a profile and a device that are both called "Anna", Home
Assistant adds `_2` to one of them.

In the tables below, **Needs** names the scope. An administrator's key without
scopes covers all of them, unless the table says otherwise.

## Media players

| | One per profile | One per playback device |
|---|---|---|
| Answers | What is Anna watching? | What is playing on the living room TV? |
| Example | `media_player.ha_silo_anna` | `media_player.ha_silo_living_room_tv` |
| Appears | For every profile of an enabled account. New ones are found within about half an hour, or when they play | When the device plays something for the first time |
| Disappears | At the next reload after the profile was deleted in Silo, or when you turn off the option | When you delete the device in Home Assistant or turn off the option |
| Needs | `admin:monitor:read` | `admin:monitor:read` |

The same playback shows on both: on the player of the person and on that of the
device. If two accounts have a profile with the same name, the account is added,
as in "Anna (smith)". A playback device that you deleted comes back when it plays
again, or at once if it is playing.

The state is `playing`, `paused` or `idle`. If a player has several sessions, it
shows one: a playing one before a paused one, then the most recently updated. The
buttons act on the session it shows.

| Button | Works when |
|---|---|
| Pause, play | The key has `admin:sessions:control` **and** the app has a live control connection to Silo |
| Stop | The key has `admin:sessions:control` |

> If an app does not confirm a pause or resume within 10 seconds, Silo ends the
> session. That is how Silo works, and ha-silo gives apps the longest time Silo
> allows.

Besides the usual attributes for title, series, season, episode, duration, position,
picture and app, a player has these while something plays. One without a value is
left out:

| Attribute | Content |
|---|---|
| `session_id` | Silo's ID of the session |
| `user`, `profile` | Account and profile |
| `device`, `device_platform` | Name and platform of the device |
| `client`, `client_version` | App and its version |
| `play_method` | `direct`, `remux` (repackaged), `direct_stream` (audio converted) or `transcode` (converted) |
| `play_method_reasons` | Why it is not `direct`, as a list. See [Why a stream is converted](#why-a-stream-is-converted) |
| `video_decision`, `audio_decision` | The same for video and audio alone: `direct`, `remux`, `transcode` |
| `stream_location` | `local` or `remote` |
| `bitrate_kbps` | Bitrate of the stream in kbit/s |
| `video_codec`, `resolution`, `audio_codec`, `audio_channels` | The source file |
| `video_height` | The lines of its picture. A wide movie has fewer than its `resolution` says, for example 1606 in `2160p` |
| `transcode_video_codec`, `transcode_resolution` | What the picture is converted to. Only there if it is converted. The resolution counts the lines, so a wide movie in Full HD has for example `804p` |
| `transcode_audio_codec`, `transcode_audio_channels` | What the sound is converted to. Only there if it is converted |
| `subtitle_language` | Language of the subtitles |
| `session_count` | Number of sessions of this player |
| `can_show_messages` | `true` if a message sent now is expected to reach the app: it has a live control connection, and a key may send messages. Otherwise `false` |

`media_content_id` is Silo's ID of the item. Use it as `content_id` in the actions.
Home Assistant's history does not keep `session_id`, `user` and `play_method_reasons`.

The dialog that Home Assistant opens for a player shows most of this at a glance. See
[Stream details in the dialog of a player](cards.md#stream-details-in-the-dialog-of-a-player).

The player of a playback device that you paired with a TV also takes
`media_player.play_media` and shows the library in Home Assistant's media browser.
See [Start a title on a TV](launch.md).

### Why a stream is converted

`play_method_reasons` holds one or more of the words below, those about the picture
first. It is missing for direct play, for apps that connect to Silo as Jellyfin apps, and
if your version of Silo does not give reasons yet.

| Word | The dialog of the player says |
|---|---|
| `video_codec_unsupported` | The device does not support this video format |
| `video_capability_unconfirmed` | Unclear whether the device supports this video format |
| `dynamic_range_unsupported` | The device does not support this type of HDR |
| `resolution_limit` | The resolution is too high for the device |
| `bandwidth_limit` | The connection is too slow for the original |
| `buffering` | The quality was lowered after buffering |
| `bandwidth_cap` | Bitrate limit in the viewer's settings |
| `server_bitrate_limit` | Bitrate limit on the server |
| `quality_selected` | A lower quality was chosen in the app |
| `subtitle_burn_in` | The subtitles are drawn into the picture |
| `direct_play_failed` | The original did not play on the device |
| `audio_codec_unsupported` | The device does not support this audio format |
| `audio_channels_unsupported` | The audio has too many channels for the device |
| `device_workaround` | The device has a known problem with this audio |
| `audio_track_selection` | Another audio track was chosen |
| `container_unsupported` | The device does not support this type of file |
| `subtitle_unsupported` | The subtitles cannot be sent with the original |

## Sensors

| Name | Shows | Needs |
|---|---|---|
| Active streams | Number of sessions, paused ones included. The attribute `sessions` lists up to 25 of them with title, user, profile, device, state and progress | `admin:monitor:read` |
| Converted streams | Sessions whose video or audio the server converts | `admin:monitor:read` |
| Remote streams | Sessions that leave the local network | `admin:monitor:read` |
| Streaming bitrate | All streams together, in Mbit/s | `admin:monitor:read` |
| Movies, Series, Episodes | Number of items the chosen profile can see | `catalog:read` |
| Latest movie, Latest episode | Title of the newest one. The attribute `items` holds the newest five with details | `catalog:read` |
| CPU usage | In percent. Attributes: `cores`, `load1` | `admin:monitor:read` |
| Memory usage | In percent. Attributes: `used_mib`, `total_mib` | `admin:monitor:read` |
| Disk usage | The fullest disk, in percent. The attribute `disks` lists all of them | `admin:monitor:read` |
| Incoming network traffic, Outgoing network traffic | All traffic of the host, not only streams. **Off by default** | `admin:monitor:read` |
| Errors in the last 24 hours, Warnings in the last 24 hours | As counted by Silo | `admin:monitor:read` |
| Last start | When the server started | `admin:monitor:read` |
| Requests awaiting approval, Requests in progress, Failed requests | Media requests. Created only if requests are switched on in Silo | `admin:monitor:read` |
| Open problem reports | Problems that viewers reported and nobody has dealt with yet. Created only if problem reports are switched on in Silo | `admin:monitor:read` |
| Last successful backup | When the last backup that succeeded was finished | Administrator's key **without scopes** |
| Watch time today, Plays today | How long and how often was watched today on the whole server. Only finished viewings count | `admin:monitor:read` |
| Watch time today (*profile*), Plays today (*profile*) | The same for one profile, for example `sensor.ha_silo_anna_watch_time_today`. **Off by default** | `admin:monitor:read` |
| Users | Accounts on the server | `admin:monitor:read` |
| Library size | Storage used by the library | Administrator's key **without scopes** |
| Server version | Version of Silo | Any key |

If an administrator's key without scopes cannot read the library as any profile,
Movies and Series show the totals of the whole server and the other library sensors
are missing.

After you switch media requests or problem reports on or off in Silo, reload the
integration to add or remove their sensors.

More about some of them: [Looking after the server](server.md) for backups and problem
reports, and [Watch time, plays and end credits](viewing.md) for the sensors of today.

## Binary sensors

| Name | On means | Needs |
|---|---|---|
| Live updates | The live connection to Silo is up | A key **with** `admin:monitor:read` or `catalog:read` as a scope |
| Restart required | Silo wants a restart. The attributes `reason`, `reasons` and `since` say why and since when | `admin:monitor:read` |
| Backup problem | Somebody should look at the backups: Silo gives a warning, or the last backup failed or was interrupted. See [Looking after the server](server.md) | Administrator's key **without scopes** |

## Buttons

| Name | Does | Needs |
|---|---|---|
| Scan all libraries | Starts a scan of every library | Administrator's key **without scopes** |
| Scan *library* | Starts a scan of one library, for example `button.ha_silo_scan_library_movies`. The attribute `library_id` holds its ID | Administrator's key **without scopes** |
| Back up now | Starts a backup | Administrator's key **without scopes** |

Only administrators of Home Assistant can press these buttons, and automations can. For
anybody else they fail.

The button of a library that you switch off in Silo is unavailable until you switch the
library on again. It disappears at the next reload after the library was deleted.

## Event entities

| Name | Shows | Needs |
|---|---|---|
| Playback | The last start, pause, resume or stop, or the start of the end credits | `admin:monitor:read` |
| Library | The last addition or removal. The [library card](cards.md#ha-silo-library) finds the library through this entity | `catalog:read` |
| Media requests | The last thing that happened to a media request | `admin:monitor:read` |

See [Events](events.md) and [Media requests](requests.md).

## Calendars

| Name | Shows | Needs |
|---|---|---|
| Upcoming releases (*profile*) | The coming episodes and movies among the titles a profile follows, for example `calendar.ha_silo_anna`. One for each profile that is released in the options | A key **without scopes** of the account the profile belongs to |

See [Release calendar](calendar.md).

## Notify entities

| Name | Example | Needs |
|---|---|---|
| Message to all screens | `notify.ha_silo_all_screens` | `admin:monitor:read` and `admin:sessions:control` |
| Message to *profile* | `notify.ha_silo_anna` | the same |
| Message (on the playback device) | `notify.ha_silo_living_room_tv` | the same |

See [On-screen messages](messages.md).
