# SiloHA

SiloHA connects Home Assistant to [Silo](https://github.com/Silo-Server/silo-server),
the self-hosted media server. It shows who is watching what, lets you pause, stop
and write messages to the screens that are playing, reports what is new in the
library, and keeps an eye on the server.

It runs locally: Home Assistant talks to your Silo server directly, with an API
key you give it.

> **Community project.** SiloHA is not affiliated with or endorsed by the Silo
> project or Silo Media L.L.C. "Silo" is a trademark of Silo Media L.L.C.

> **New software.** Version 0.1.0 has not been released yet and has seen little
> use on real servers. See [Limits and honest notes](#limits-and-honest-notes),
> and please [report](https://github.com/vednolacni/SiloHA/issues) what works and
> what does not.

**Contents:** [What you get](#what-you-get) · [Requirements](#requirements) ·
[Installation](#installation) · [API keys](#api-keys) · [Setup](#setup) ·
[Entities](#entities) · [Dashboard cards](#dashboard-cards) · [Actions](#actions) ·
[On-screen messages](#on-screen-messages) · [Events](#events) ·
[Limits and honest notes](#limits-and-honest-notes) ·
[Troubleshooting](#troubleshooting) · [Development](#development)

## What you get

**Who is watching**

- A media player for each profile and for each playback device, with title,
  artwork, position and the technical details of the stream.
- Sensors for the number of streams, how many of them are converted or remote,
  and their total bitrate.
- Events when playback starts, pauses, resumes and stops.

**Control and messages**

- Pause, resume and stop from Home Assistant, and an action that ends a session
  for good.
- Text messages on the screens that are playing: one screen, one person, or all.

**The library**

- Counts of movies, series and episodes, and the latest arrivals.
- Events when movies and episodes are added and when items are removed.
- Buttons and an action to scan libraries, and an action to refresh metadata.
- Actions to search, read the details of an item, mark it as watched and make it
  a favorite.

**The server**

- CPU, memory, disk and network use, errors and warnings, the last start, a
  pending restart, the version, and the media requests that wait for someone.

**On the dashboard**

- Two cards that come with the integration: what one screen is playing, with controls
  and a message box, and a list of everyone who is watching. See
  [docs/cards.md](docs/cards.md).

The texts are in English and Slovenian.

Ready-made automations are in [docs/examples.md](docs/examples.md).

## Requirements

- Home Assistant 2026.6.0 or newer. The automated tests run on 2026.6.4 and
  2026.12.3.
- A Silo server with version 2 of the native API (`/api/v2`), reachable from Home
  Assistant.
- One or two Silo API keys. The next sections explain which.

## Installation

### With HACS

SiloHA is not in the HACS default list, so add it as a custom repository:

1. In HACS, open the menu in the top right corner and choose **Custom
   repositories**.
2. Enter `https://github.com/vednolacni/SiloHA` and choose the type
   **Integration**.
3. Find **SiloHA** in HACS, download it, and restart Home Assistant.

### By hand

1. Copy the folder `custom_components/siloha` from this repository to
   `custom_components/siloha` in your Home Assistant configuration folder (the
   one with `configuration.yaml`).
2. Restart Home Assistant.

Then continue with the API keys.

## API keys

An API key is a text that starts with `sa_`. It always acts for the Silo account
it belongs to and can never do more than that account may.

### Which key do I need?

**You administer the server and want everything.** Create one key **without
scopes** in Silo and enter it. SiloHA then offers to create the second key it needs
for live updates. Accept, and you are done.

**You administer the server and do not want to hand out full access.** Create one
key with the five scopes listed [below](#what-each-scope-is-for). You get
everything except library scans, metadata refreshes and the library size.

**You are not an administrator.** A key with the scopes `catalog:read` and
`watch:write` gives you the library, but not who is watching.

### What each key gives

| | Administrator, no scopes | Administrator, five scopes | Not an administrator, `catalog:read` |
|---|:---:|:---:|:---:|
| Media players, stream sensors, playback events | yes | yes | no |
| Pause, resume, stop, messages, end session | yes | yes | no |
| Server health, media requests, number of users | yes | yes | no |
| **Live updates** | **no** | yes | library only |
| Library counts, latest items, search, item details | yes | yes | yes |
| Mark as watched, set favorite | yes | yes | with `watch:write` |
| Events for added movies and episodes | yes, up to 15 minutes later | yes | yes |
| Events for removed items | no | yes | no |
| Library size | yes | no | no |
| Scan libraries | yes | **no** | no |
| Refresh metadata | yes | **no** | no |

SiloHA does not ask what kind of key it was given. It tries what the key can do
and creates only the entities the key can serve.

### Why two keys?

No single key covers the whole table. Silo opens its live event stream only for a
key **with** scopes, and allows scans and metadata refreshes only for a key
**without** them. SiloHA can therefore use two keys together and picks the right
one for each request. If both can do something, the first one does it. Watched marks
and favorites belong to a person, so they are only ever written with a key of the
account whose key reads the library.

One key is enough to start. You can add the second later by reconfiguring the
integration.

### What each scope is for

| Scope | What SiloHA uses it for |
|---|---|
| `admin:monitor:read` | Who is watching, live updates, server health, users, devices, media requests |
| `admin:sessions:control` | Pause, resume, stop, messages, end session. Needs `admin:monitor:read` as well, to find the sessions |
| `catalog:read` | Library counts, latest items, search, item details |
| `watch:write` | Mark as watched, set favorite |
| `watch:read` | Not used by this version, but part of the key SiloHA creates |

The two `admin:` scopes only work in a key that belongs to an administrator
account.

### Where to create a key

- **Administrators:** in Silo's web app, on the API keys page of the
  administration (`/admin/api-keys`).
- **Other accounts:** on the **API Keys** page of the account settings, if the
  administrator allows users to create keys. Such a key always has at least one
  scope.

Silo shows the full key only once, so copy it right away.

### The key SiloHA creates

If you enter an administrator's key without scopes, the next step offers
**Create the second key for me**. You get the same offer when you reconfigure an
integration that has only such a key. SiloHA then creates a key named
"Home Assistant (SiloHA)" with the five scopes above. It creates nothing unless you
turn this on.

SiloHA deletes that key from Silo again when:

- you remove the integration;
- you replace the second key with another one, or remove it;
- you close the setup before it is finished, or paste a key of your own after all.

It needs a first key with full access to do so. If the deletion fails, the Home
Assistant log says so and names the label of the key, and you have to delete it in
Silo yourself. The same is true if Home Assistant stops while the setup is still
open: then the key stays, and nothing reports it.

SiloHA never deletes a key you created yourself.

### What you hand over

- **A key without scopes on an administrator account can do nearly everything that
  administrator can.** Treat it like a password.
- **A key can act as every profile of its account, also one that is protected by a
  PIN.** Whoever can run actions in your Home Assistant can search the library and
  change watched marks and favorites as any of those profiles. The exception is a
  key that was created for a single profile: it acts only as that profile and has
  no administrator access.
- SiloHA sends the keys only to the server address you entered. If that address
  redirects, it follows only the step from `http` to `https` on the same host.

## Setup

Go to **Settings > Devices & services > Add integration** and choose **SiloHA**.

1. **Connect to Silo.** Enter:
   - **Server address**, for example `http://silo.local:8070`. Without `https://`
     at the start, `http` is used. An address with a path works too.
   - **API key**.
   - **Name**. Leave it at "Silo" if you have one server. Another name becomes part
     of the entity IDs.
   - **Verify SSL certificate**. Turn it off only for a self-signed certificate
     that you trust.
2. Depending on the key, one of these steps follows, or neither:
   - **Add live updates**, after an administrator's key without scopes. Paste a
     key in **Second API key**, turn on **Create the second key for me**, or leave
     both as they are to continue without live updates.
   - **Add a second key**, when something else is missing. Leave the field empty
     to continue with one key.
3. **Choose a profile.** Every profile in Silo has its own view of the library.
   The library sensors, searches, watched marks and favorites use the profile you
   choose here. The step is skipped if there is only one profile or the keys cannot
   read the library.

To connect several servers, add the integration once for each.

### Options

Open the options of the integration to change:

| Option | Default | Meaning |
|---|---|---|
| **Update interval** | 10 seconds | How often SiloHA asks what is playing, from 5 to 300 seconds. With live updates it asks only once a minute while nothing plays |
| **Entities for profiles** | on | A media player and a message target for each profile. Turning it off removes them |
| **Entities for playback devices** | on | The same for each device that has played something. Turning it off removes them |
| **Profile** | chosen at setup | The profile for the library. Shown only if there is more than one |
| **Profiles for the dashboard** | all without a PIN | The profiles whose library the dashboard cards may show. Those with a PIN in Silo are marked "(PIN)". Shown only if a key can read the library |
| **Address for Open in Silo** | empty | The address at which people open Silo in a browser, for example `https://silo.example.org`, if it is not the server address. Used for links only; SiloHA does not check whether it can be reached |

Saving reloads the integration.

> **Releasing a profile for the dashboard shows it to everybody.** Everyone who can open
> a dashboard in your Home Assistant sees the library, the progress and the favorites of
> that profile, and can change its watched marks and favorites if a key allows it. A PIN
> in Silo does not protect the profile here. Until you save the options for the first
> time, every profile without a PIN is released, also one that you add later. After that
> it is exactly the profiles you selected.

### New keys or a new address

- **A key stopped working.** Home Assistant reports that the integration needs
  attention and leads you to the form **Renew the API keys**. Fill in only the key you
  want to replace; an empty field keeps the stored one. **Remove the second API key**
  forgets the second key. If SiloHA created that key, it is deleted in Silo as well.
- **You want to change something yourself.** Choose **Reconfigure** in the menu of
  the integration. You can change the address, both keys and the certificate check.
  The address must lead to the same Silo server as before. If the only key is an
  administrator's key without scopes, the step **Add live updates** follows; send it
  empty to go on without a second key.

## Entities

All entities belong to a device for the server, except those of a playback device,
which has a device of its own named after it, for example "Living room TV (Silo)".

**Entity IDs** start with `siloha_`, for example `sensor.siloha_active_streams`. If
you gave the server a name other than "Silo", the name follows: a server named
"Cabin" has `sensor.siloha_cabin_active_streams`. If two entities would get the
same ID, for example a profile and a device that are both called "Anna", Home
Assistant adds `_2` to one of them.

In the tables below, **Needs** names the scope. An administrator's key without
scopes covers all of them, unless the table says otherwise.

### Media players

| | One per profile | One per playback device |
|---|---|---|
| Answers | What is Anna watching? | What is playing on the living room TV? |
| Example | `media_player.siloha_anna` | `media_player.siloha_living_room_tv` |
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
> session. That is how Silo works, and SiloHA gives apps the longest time Silo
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
| `video_decision`, `audio_decision` | The same for video and audio alone: `direct`, `remux`, `transcode` |
| `stream_location` | `local` or `remote` |
| `bitrate_kbps` | Bitrate of the stream in kbit/s |
| `video_codec`, `resolution`, `audio_codec`, `audio_channels` | The source file |
| `transcode_video_codec`, `transcode_resolution`, `transcode_audio_codec` | What it is converted to |
| `subtitle_language` | Language of the subtitles |
| `session_count` | Number of sessions of this player |
| `can_show_messages` | `true` if a message sent now is expected to reach the app: it has a live control connection, and a key may send messages. Otherwise `false` |

`media_content_id` is Silo's ID of the item. Use it as `content_id` in the actions.

### Sensors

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
| Users | Accounts on the server | `admin:monitor:read` |
| Library size | Storage used by the library | Administrator's key **without scopes** |
| Server version | Version of Silo | Any key |

If an administrator's key without scopes cannot read the library as any profile,
Movies and Series show the totals of the whole server and the other library sensors
are missing.

After you switch media requests on or off in Silo, reload the integration to add or
remove their sensors.

### Binary sensors

| Name | On means | Needs |
|---|---|---|
| Live updates | The live connection to Silo is up | A key **with** `admin:monitor:read` or `catalog:read` as a scope |
| Restart required | Silo wants a restart. The attributes `reason`, `reasons` and `since` say why and since when | `admin:monitor:read` |

### Buttons

| Name | Does | Needs |
|---|---|---|
| Scan all libraries | Starts a scan of every library | Administrator's key **without scopes** |
| Scan *library* | Starts a scan of one library, for example `button.siloha_scan_library_movies`. The attribute `library_id` holds its ID | Administrator's key **without scopes** |

### Event entities

| Name | Shows | Needs |
|---|---|---|
| Playback | The last start, pause, resume or stop | `admin:monitor:read` |
| Library | The last addition or removal | `catalog:read` |

See [Events](#events).

### Notify entities

| Name | Example | Needs |
|---|---|---|
| Message to all screens | `notify.siloha_all_screens` | `admin:monitor:read` and `admin:sessions:control` |
| Message to *profile* | `notify.siloha_anna` | the same |
| Message (on the playback device) | `notify.siloha_living_room_tv` | the same |

See [On-screen messages](#on-screen-messages).

## Dashboard cards

SiloHA installs two dashboard cards together with the integration. Open a dashboard,
choose **Edit dashboard**, then **Add card**, and search for "Silo":

- **Silo: now playing** shows what one profile or one device is playing: poster, progress,
  pause, resume and stop, and on request the stream details, a box for writing a message
  to that screen, and the power and volume of the television or receiver in the same room.
- **Silo: who is watching** lists everyone who is watching something right now.

Their options are described in [docs/cards.md](docs/cards.md). The cards have not been
tried in a real Home Assistant yet; that page says what has been checked.

## Actions

Some rules apply to all of them:

- `siloha.send_message` and `siloha.terminate_session` target media players. The others
  target a server; give `config_entry_id` only if you have more than one.
- A library is named by its ID or by its name. A profile is named by its ID or by
  its name, and must belong to the account of the key. Without `profile`, the
  profile chosen for the integration is used.
- `content_id` is Silo's ID of an item. You get it from `siloha.search`, from the
  library events and from the `media_content_id` of a media player.

| Action | Name in the interface | Response | Needs |
|---|---|---|---|
| `siloha.send_message` | Send message | optional | `admin:monitor:read`, `admin:sessions:control` |
| `siloha.terminate_session` | End session | none | `admin:monitor:read`, `admin:sessions:control` |
| `siloha.scan_library` | Scan library | optional | Administrator's key **without scopes** |
| `siloha.refresh_metadata` | Refresh metadata | optional | Administrator's key **without scopes** |
| `siloha.search` | Search library | always | `catalog:read` |
| `siloha.get_item` | Get item details | always | `catalog:read` |
| `siloha.mark_watched` | Mark as watched | none | `catalog:read`, `watch:write` |
| `siloha.set_favorite` | Set favorite | none | `catalog:read`, `watch:write` |

### `siloha.send_message`

Shows a message in every session of the targeted media players.

| Field | Required | Meaning |
|---|:---:|---|
| `message` | yes | The text, at most 2048 characters |
| `title` | no | A heading, at most 256 characters. Some apps do not show it |

```yaml
action: siloha.send_message
target:
  entity_id: media_player.siloha_living_room_tv
data:
  message: Dinner is ready.
response_variable: result
```

The response has one entry for each media player:

```yaml
media_player.siloha_living_room_tv:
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

### `siloha.terminate_session`

Ends what the media player shows and withdraws its right to keep streaming. Use it
when stop is not enough. The optional `reason` (at most 1024 characters) is sent to
the app, which may show it.

```yaml
action: siloha.terminate_session
target:
  entity_id: media_player.siloha_living_room_tv
data:
  reason: The server is going down for maintenance.
```

### `siloha.scan_library`

Starts looking for new, changed and removed files. All fields are optional; without
any it scans all libraries.

| Field | Meaning |
|---|---|
| `library_id` | ID or name of one library |
| `library_type` | Only libraries of this type: `movies`, `series`, `mixed`, `audiobooks`, `ebooks`, `podcasts`, `manga` |
| `config_entry_id` | The server, if you have several |

```yaml
action: siloha.scan_library
data:
  library_type: movies
```

The response `scans` lists the libraries with `library_id`, `name`, `type`, `mode`
and `status`. It says that the scans were started, not that they are done.

### `siloha.refresh_metadata`

Loads descriptions, artwork and other metadata again. It takes the same fields as
`scan_library`, and `mode`: `quick` (the default) refreshes only items that need it,
`full` refreshes all of them and takes much longer.

```yaml
action: siloha.refresh_metadata
data:
  library_id: Movies
  mode: quick
```

The response `jobs` lists the libraries with `library_id`, `name`, `type`, `job_id`,
`kind` and `state`.

### `siloha.search`

| Field | Required | Meaning |
|---|:---:|---|
| `query` | yes | What to look for |
| `media_type` | no | `movie`, `series`, `episode`, `audiobook`, `ebook`, `manga`, or `video` for movies and series |
| `library_id` | no | ID or name of one library |
| `limit` | no | Number of items, 1 to 50. Default: 10 |
| `profile` | no | The profile to search as |
| `config_entry_id` | no | The server, if you have several |

```yaml
action: siloha.search
data:
  query: northern lights
  media_type: movie
  limit: 5
response_variable: found
```

The response has `items`, `total` and `total_exact`. `total` is the number of all
matches, and `total_exact` is `false` if it is only an estimate. The fields of an item
are those of [`library_item_added`](#library-events).

### `siloha.get_item`

Returns the details of one item. Fields: `content_id` (required), `profile`,
`config_entry_id`.

```yaml
action: siloha.get_item
data:
  content_id: "{{ found['items'][0].content_id }}"
response_variable: item
```

In addition to the fields of a search result, it returns the full `overview`,
`ratings`, `cast` (up to ten names), `watched`, `favorite` and `artwork`. The artwork
links expire soon, so use them at once and do not store them.

### `siloha.mark_watched`

Fields: `content_id` (required), `watched` (default `true`; `false` marks the item as
unwatched), `profile`, `config_entry_id`. A season or series includes all its
episodes.

```yaml
action: siloha.mark_watched
data:
  content_id: "{{ state_attr('media_player.siloha_anna', 'media_content_id') }}"
  profile: Anna
```

### `siloha.set_favorite`

Fields: `content_id` (required), `favorite` (default `true`; `false` removes it),
`profile`, `config_entry_id`.

```yaml
action: siloha.set_favorite
data:
  content_id: "{{ state_attr('media_player.siloha_anna', 'media_content_id') }}"
  favorite: true
  profile: Anna
```

## On-screen messages

You can put a text on a screen **while something is playing or paused on it**. There
are two ways:

- **Notify entities**, with Home Assistant's own action `notify.send_message`. This is
  the simple way and works wherever Home Assistant offers a notification target.
- **`siloha.send_message`**, which targets media players and can
  [tell you](#silohasend_message) whether the message arrived.

```yaml
action: notify.send_message
target:
  entity_id: notify.siloha_all_screens
data:
  title: Front door
  message: Somebody is at the door.
```

| Target | Reaches | When nothing is playing there |
|---|---|---|
| **Message to all screens** | Every session whose app can take a message | Nothing happens, and no error |
| **Message to *profile*** | Every session of that profile | An error: "Nothing is playing on …" |
| **Message** of a playback device | Every session on that device | An error: "Nothing is playing on …" |

The difference is on purpose: an automation that announces the doorbell should not
fail because all televisions are off.

If a message reaches the same session in two ways, for example through the profile and
through the device, it is shown once. The same text to the same session counts as a
repeat for two seconds after it was delivered.

**What the viewer sees** is up to the Silo app: it decides how the message looks and how
long it stays. Some apps do not show the title, so put what matters in the message.

**Which apps can receive one.** The app needs a live control connection to the server.
Silo has one for its own players, but SiloHA has not been tried with each of them. Apps
that connect to Silo as Jellyfin apps never have one. They appear as media players and
can be stopped, but they cannot be paused and cannot show a message. While something
plays, the attribute `can_show_messages` of the media player tells you whether a message
is expected to arrive.

### A text box in the interface

Home Assistant has no input box for a notify entity. A script with `fields` gives you
one: open the script in the interface, and its dialog shows the fields and a button to
run it.

```yaml
script:
  message_to_a_screen:
    alias: Message to a screen
    icon: mdi:message-text
    fields:
      screen:
        name: Screen
        required: true
        default: notify.siloha_all_screens
        selector:
          entity:
            filter:
              - integration: siloha
                domain: notify
      message:
        name: Message
        required: true
        selector:
          text:
            multiline: true
    sequence:
      - action: notify.send_message
        target:
          entity_id: "{{ screen }}"
        data:
          message: "{{ message }}"
```

[docs/examples.md](docs/examples.md#4-a-text-box-that-writes-to-one-screen) shows how
to put a text box on a dashboard.

The card **Silo: now playing** has such a box built in: switch on its option
`show_message`, and it also tells you whether the message arrived. See
[docs/cards.md](docs/cards.md#silo-now-playing).

## Events

SiloHA fires `siloha_event` on the Home Assistant event bus. The field `type` says what
happened, and `config_entry_id` says on which server.

```yaml
triggers:
  - trigger: event
    event_type: siloha_event
    event_data:
      type: playback_started
```

The event entities `event.siloha_playback` and `event.siloha_library` show the last event
of their kind with the same fields as attributes. Three things differ there: the type is
in the attribute `event_type`, `config_entry_id` is missing, and so is every field
without a value.

### Playback events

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
| `position`, `duration` | In seconds |
| `progress_percent` | 0 to 100 |
| `play_method`, `stream_location` | As on the [media player](#media-players) |
| `session_id` | Silo's ID of the session |
| `end_reason` | Only with `playback_stopped`, and only if known: see below |

| `end_reason` | Meaning |
|---|---|
| `stopped` | Stopped by the viewer |
| `terminated` | Ended by an administrator, for example with `siloha.terminate_session` |
| `expired` | The player stopped responding |
| `aborted` | Aborted by the server |
| `replaced` | Continues in a new session |

What is already playing when Home Assistant starts does not fire `playback_started`.

### Library events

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
small, SiloHA checks at most the 20 newest of those that are not among the newest 50
movies and 50 episodes of the profile. `count` is the number of new items without
those that the check found to be hidden. After a very large import it can therefore
include some items the profile cannot see, but never their IDs. If SiloHA finds no item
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

### When a library event is late or missing

SiloHA checks a change before it announces it, because Silo also calls an item "added"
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
- **Without live updates**, SiloHA looks for new items every 15 minutes, among the newest
  50 movies and 50 episodes.

You get no event for:

- items that Silo added more than 24 hours ago, whatever changed about them since;
- items that arrived while Home Assistant or the integration was not running;
- new items other than movies and episodes;
- new items that the chosen profile cannot see. If Silo does not answer that question
  after three tries, there is usually no event either.

## Limits and honest notes

**What Silo's API does not offer to integrations.** For a running session it knows pause,
resume, stop, message and end. So SiloHA has no seek, no volume, no next or previous
track, and cannot start playback on a device.

**Without live updates** SiloHA still works, but it asks at intervals. Changes in playback
arrive up to one update interval late (10 seconds by default), and something that starts
and stops in between is not seen. If a session disappears before Silo has recorded why,
SiloHA waits up to two minutes before it reports the stop. With live updates it still
reads the list of sessions at intervals, to refresh the position and to catch anything
the connection missed.

**How often other things are read:** server health and media requests every minute; profiles,
device names and libraries every 30 minutes; library counts every 15 minutes, and soon after
a change if there are live updates.

**What has been tested.** The parts that talk to Silo have their own test suite. Further
tests load the integration in two Home Assistant releases, 2026.6.4 and 2026.12.3. All of
them run against a simulated Silo server, which was written from Silo's API description. A
simulation behaves as its authors understood the real thing. SiloHA has seen little use on
real servers so far, with few apps and few setups.

If you try it, please [open an issue](https://github.com/vednolacni/SiloHA/issues). Reports
about on-screen messages on different apps, large libraries and servers behind a reverse
proxy help most. "It works with these versions" is a useful report, too.

## Troubleshooting

### Errors during setup

| Message starts with | What to do |
|---|---|
| "This is not a valid address." | Enter the address as in your browser, for example `http://silo.local:8070` |
| "No supported Silo server answers at this address." | Something answered, but not a Silo server with the API version SiloHA needs. Check the port, and update Silo if it is old |
| "This address redirects to another one." | Enter the address your browser shows once Silo has loaded. If a login page of a reverse proxy sits in front of Silo, use an address that bypasses it |
| "Silo does not accept the API key." | Copy the key again, all of it, and check that it still exists in Silo |
| "Silo cannot be reached, or is starting or overloaded." | Check that Home Assistant can reach the address. With a self-signed certificate, turn off **Verify SSL certificate**. Otherwise wait a moment and try again |
| "The API key allows neither watching streams nor browsing the library." | The key lacks a scope, or `admin:monitor:read` is on a key of an account that is not an administrator. See [API keys](#api-keys) |
| "Silo did not create the second key." | Create the key in Silo yourself and paste it, or continue without live updates |
| "Silo did not confirm the new key, so it may exist already." | Look for "Home Assistant (SiloHA)" among the API keys in Silo, delete it, and try again |
| "A different Silo server answers at this address." | When reconfiguring, enter the address of the same server. Add another server as a new entry |
| "Silo gave an unexpected answer." | Look in the Home Assistant log and report the problem |

### Something is missing or does not work

- **Entities are missing.** Usually the key cannot serve them. Compare your key with the
  [table](#what-each-key-gives), then add or replace a key by reconfiguring the
  integration.
- **No player for a device.** It appears when the device plays something for the first
  time.
- **Pause is missing on a player.** The app has no live control connection now. See
  [On-screen messages](#on-screen-messages).
- **"Live updates" does not exist.** No key can receive them. Reconfigure the integration
  and add a second key with the five scopes.
- **"Live updates" is off.** SiloHA keeps trying to connect. Behind a reverse proxy, check
  that it passes WebSocket connections on.
- **Marking as watched is refused.** No key may do it for this profile. It takes
  `watch:write` on the key that reads the library, or on a second key of the same account.

### Reporting a problem

1. **Diagnostics.** In **Settings > Devices & services > SiloHA**, open the menu of the
   server and choose **Download diagnostics**. The file describes the connection and what
   the keys can do. It leaves out the keys, the server address, the names of people and
   what they watch. It does contain the names and versions of the apps that are playing.
2. **Debug log.** Choose **Enable debug logging** in the same place, repeat the problem, and
   disable it again to get the log. Or add this to `configuration.yaml` and restart:

   ```yaml
   logger:
     logs:
       custom_components.siloha: debug
   ```

   Read the log before you post it: unlike the diagnostics, it can contain addresses.
3. [Open an issue](https://github.com/vednolacni/SiloHA/issues) with the versions of Home
   Assistant and Silo, and the app that was playing.

### Removing the integration

Delete the server in **Settings > Devices & services > SiloHA**. If SiloHA created a key, it
deletes it in Silo. Keys you created yourself stay, so delete those in Silo when you no
longer need them.

## Development

The client, the models and the handling of live events do not import Home Assistant, so
their tests run anywhere:

```bash
python -m pip install -r requirements_core.txt
pytest tests/core
```

The tests in `tests/ha` need Home Assistant itself and run in GitHub Actions:

```bash
python -m pip install -r requirements_test.txt
pytest tests/ha
```

Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE). SiloHA contains no Silo source code and none of Silo's brand assets.
