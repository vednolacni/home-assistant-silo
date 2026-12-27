![SiloHA: the Silo media server in Home Assistant](docs/images/banner.png)

# SiloHA

![Home Assistant 2026.6 or newer](https://img.shields.io/badge/Home%20Assistant-2026.6%2B-18BCF2)
![Silo API version 2](https://img.shields.io/badge/Silo-API%20v2-F50B4F)
![MIT license](https://img.shields.io/badge/license-MIT-FA7604)

SiloHA connects Home Assistant to [Silo](https://github.com/Silo-Server/silo-server),
the self-hosted media server. It shows who is watching what, puts your library on
the dashboard, lets you pause, stop and write messages to the screens that are
playing, and turns what happens on the server into events for your automations.

It runs locally: Home Assistant talks to your Silo server directly, with an API
key you give it.

![The three dashboard cards: now playing, who is watching and the library](docs/images/cards.png)

The three dashboard cards that come with SiloHA. Every title and name in the
pictures on this page is invented.

> **Community project.** SiloHA is not affiliated with or endorsed by the Silo
> project or Silo Media L.L.C. "Silo" is a trademark of Silo Media L.L.C.

> **New software.** Version 0.1.0 has not been released yet. It is tested against
> a simulated Silo server and has not yet run as a whole against a real one. Read
> [Limits and honest notes](#limits-and-honest-notes), and please
> [report](https://github.com/vednolacni/SiloHA/issues) what works and what does
> not.

## What you get

- **Who is watching.** A media player for every profile and every playback
  device, with title, artwork, position and the technical details of the stream.
  Sensors count the streams, how many of them are converted or remote, and their
  bitrate.
- **Control and messages.** Pause, resume and stop from Home Assistant, end a
  session for good, and write a text message to one screen, one person or every
  screen that is playing.
- **The library on your dashboard.** Recently added, continue watching, next up,
  favorites or a whole library as a card, with details, cast, seasons and
  episodes. Mark a title as watched or make it a favorite.
- **Automations.** Events when playback starts, pauses, resumes, stops and
  reaches the end credits, when movies and episodes arrive, and when somebody
  asks for a title.
- **Media requests.** See what people asked for, and approve or decline it, for
  example from a notification on your phone.
- **Release calendar and watch time.** A calendar of the coming episodes and
  movies for each profile, and how long was watched today, on the whole server
  and per profile.
- **Looking after the server.** CPU, memory, disk and network use, errors and
  warnings, a pending restart, backups with a button that starts one, open
  problem reports, and buttons that scan your libraries.
- **Start a title on a TV (experimental).** Pair a TV with its Android TV Remote,
  Android Debug Bridge, Apple TV or Roku integration, then start movies, episodes
  and series from automations, the media browser or the library card. Nobody has
  seen this work on a real TV yet.

The texts are in English and Slovenian. What you get depends on your API key: see
[API keys](#api-keys).

## Install

SiloHA needs Home Assistant 2026.6.0 or newer and a Silo server with version 2 of
its native API (`/api/v2`) that Home Assistant can reach.

The Marketplace and HACS can only install from a public repository. Until this one
is public, copy the files by hand.

<!-- ha-marketplace:exclude-start -->

**Home Assistant 2026.11 or newer: Marketplace**

1. Go to **Settings > Marketplace** and select **Add from link** in the upper-right
   corner. The Marketplace asks you to connect GitHub if you have not done so.
2. Enter `https://github.com/vednolacni/SiloHA` and select **Add**.
3. Open **SiloHA** in the list and select **Install**.

**Home Assistant 2026.6 to 2026.10: HACS**

1. In HACS, open the menu in the top right corner and choose **Custom
   repositories**.
2. Enter `https://github.com/vednolacni/SiloHA` and choose the type **Integration**.
3. Find **SiloHA** in HACS, download it, and restart Home Assistant.

**By hand**

1. Copy the folder `custom_components/siloha` from this repository to
   `custom_components/siloha` in your Home Assistant configuration folder (the one
   with `configuration.yaml`).
2. Restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Set up

1. **Create an API key in Silo.** If you administer the server and want
   everything, create one key **without scopes** on the API keys page of Silo's
   administration (`/admin/api-keys`). Silo shows the key only once.
   [API keys](#api-keys) lists the other choices.
2. **Add the integration.** Go to **Settings > Devices & services > Add
   integration** and choose **SiloHA**, or use this button:

   [![Open your Home Assistant instance and start setting up SiloHA.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=siloha)

3. **Enter the server address and the key.** The address looks like
   `http://silo.local:8070`. After a key without scopes, SiloHA offers to create
   the second key it needs for live updates. Accept, then choose the profile whose
   library the sensors use.
4. **Add the cards.** Open a dashboard, choose **Edit dashboard**, then **Add
   card**, and search for "Silo".

Every step, the options and how to renew a key are in
[Setup and options](docs/setup.md).

## Dashboard cards

The cards come with the integration; there is nothing else to install, and every
card has a form for its options. All options are in
[Dashboard cards](docs/cards.md). The cards have run on a demo page with invented
data, not yet inside a real Home Assistant.

### Now playing

What one profile or one device is playing: poster, progress, pause, resume and
stop. On request it also shows the stream details, a box for a message to that
screen, and the power and volume of the television or receiver in the same room.

![The now playing card in its two layouts, light and dark](docs/images/card-now-playing.png)

```yaml
type: custom:siloha-now-playing-card
entity: media_player.siloha_living_room_tv
```

### Who is watching

Everyone who is watching something right now, one row per screen.

![The who is watching card, light and dark](docs/images/card-who-is-watching.png)

```yaml
type: custom:siloha-who-is-watching-card
```

### Library

A shelf of titles as one profile sees them: recently added, continue watching,
next up, favorites or a whole library, as a carousel, a grid, a list or with one
large featured title.

![The library card with a featured title and as a list](docs/images/card-library.png)

```yaml
type: custom:siloha-library-card
entity: media_player.siloha_anna
source: continue_watching
```

A tap on a title opens its details: description, cast, versions, seasons and
episodes, watched marks and favorites, a script of your own, and for a paired TV
the button "Play on ...".

![The details of a movie and of a series, opened from the library card](docs/images/card-library-details.png)

## On-screen messages

Write a text that appears on the screens that are playing: one screen, one person
or all of them. It works from the card, from an automation and from Home
Assistant's own **Notify** actions.

![The message box of the now playing card after a message was shown](docs/images/message.png)

```yaml
action: siloha.send_message
target:
  entity_id: media_player.siloha_living_room_tv
data:
  message: Dinner is ready.
```

Only an app that has a live control connection to Silo shows a message. How to
tell, and what the answer of the action says, is in
[On-screen messages](docs/messages.md).

## Automations

Everything SiloHA notices becomes an event of the type `siloha_event` and the
state of an event entity. This tells your phone when somebody starts to watch:

```yaml
alias: Somebody started watching
triggers:
  - trigger: event
    event_type: siloha_event
    event_data:
      type: playback_started
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: Silo
      message: >-
        {{ trigger.event.data.profile_name or 'Somebody' }} started
        {{ trigger.event.data.title or 'something' }}
```

[Events](docs/events.md) lists every event and its fields, and
[Examples](docs/examples.md) has nine automations and scripts to copy.

## API keys

An API key is a text that starts with `sa_`. It always acts for the Silo account it
belongs to and can never do more than that account may.

| You | Create in Silo | You get |
|---|---|---|
| administer the server and want everything | One key **without scopes**. SiloHA offers to create the second key it needs for live updates | Everything |
| administer the server and do not want to hand out full access | One key with the scopes `admin:monitor:read`, `admin:sessions:control`, `catalog:read`, `watch:read` and `watch:write` | Everything except library scans, metadata refreshes, the library size, backups, deciding media requests and the release calendar |
| are not an administrator | One key with the scopes `catalog:read` and `watch:write` | The library and its card, but not who is watching |

SiloHA does not ask what kind of key it was given. It tries what the key can do
and creates only the entities the key can serve. A key without scopes on an
administrator account can do nearly everything that administrator can, so treat
it like a password.

Why there are two keys, what each scope is for and when SiloHA deletes the key it
created: [API keys](docs/keys.md).

## Documentation

| Page | What is in it |
|---|---|
| [Setup and options](docs/setup.md) | Every step of the setup, the options, new keys or a new address |
| [API keys](docs/keys.md) | Which key gives what, the scopes, the key SiloHA creates, what you hand over |
| [Entities](docs/entities.md) | Media players and their attributes, sensors, buttons, calendars, event and notify entities |
| [Dashboard cards](docs/cards.md) | Every option of the three cards |
| [Actions](docs/actions.md) | Messages, ending a session, scans, search, watched marks, favorites, media requests |
| [On-screen messages](docs/messages.md) | Who can receive a message and what the answer says |
| [Events](docs/events.md) | Playback and library events and their fields |
| [Media requests](docs/requests.md) | Request events, and approving or declining from your phone |
| [Release calendar](docs/calendar.md) | The calendar of each profile |
| [Watch time, plays and end credits](docs/viewing.md) | The sensors for today, and the event when the credits begin |
| [Looking after the server](docs/server.md) | Backups and problem reports |
| [Start a title on a TV](docs/launch.md) | Pairing a TV, `media_player.play_media`, the media browser. Experimental |
| [Examples](docs/examples.md) | Automations and scripts to copy |
| [Troubleshooting](docs/troubleshooting.md) | Errors during setup, missing entities, reporting a problem, removing SiloHA |
| [Changelog](CHANGELOG.md) | What changed |

## Limits and honest notes

- **What Silo's API does not offer to integrations.** For a running session it
  knows pause, resume, stop, message and end. So SiloHA has no seek, no volume and
  no next or previous title, and it cannot start playback through the server.
- **Starting a title on a TV is an experiment.** SiloHA asks the integration that
  already controls the TV to open the title in Silo's app. Nobody has seen that
  work on a real TV yet. See [Start a title on a TV](docs/launch.md).
- **What the setup sends to your server.** A key cannot read its own rights, so
  SiloHA tries them. Three of these tries are requests that would change something
  if they named a real thing, and each names one that cannot exist: a command for
  a session, the removal of a favorite, and the approval of a media request. They
  are repeated whenever the integration loads.
- **Without live updates** SiloHA still works, but it asks at intervals. Changes
  in playback arrive up to one update interval late (10 seconds by default), and
  something that starts and stops in between is not seen. If a session disappears
  before Silo has recorded why, SiloHA waits up to two minutes before it reports
  the stop. With live updates it still reads the list of sessions at intervals, to
  refresh the position and to catch anything the connection missed.
- **How often other things are read:** server health and media request counters
  every minute; profiles, device names and libraries every 30 minutes; library
  counts every 15 minutes, and soon after a change if there are live updates.
- **Links to Silo** in the library card use the server address you entered. If
  people open Silo at another address, enter it in the options as **Address for
  Open in Silo**.
- **What has been tested.** Every part has automated tests. They run against a
  simulated Silo server, in two Home Assistant releases, 2026.6.4 and 2026.12.3. A
  simulation behaves as its authors understood the real thing. Against a real Silo
  server only single read requests have been tried so far: the sessions, the
  library, the counters of media requests and problem reports, and the watch time.
  The integration as a whole has not run in a real Home Assistant yet. No command,
  message, watched mark, request decision, backup, calendar, credits event or start
  on a TV has been seen working there, and the cards have only run on a demo page.

If you try it, please [open an issue](https://github.com/vednolacni/SiloHA/issues).
Reports about on-screen messages on different apps, large libraries and servers
behind a reverse proxy help most. "It works with these versions" is a useful
report, too.

## Development

The client, the models and the handling of live events do not import Home
Assistant, so their tests run anywhere. The cards have tests of their own and a
demo page in `dev/cards`.

```bash
python -m pip install -r requirements_core.txt
pytest tests/core
node --test "tests/frontend/**/*.test.js"
```

The tests in `tests/ha` need Home Assistant itself and run in GitHub Actions:

```bash
python -m pip install -r requirements_test.txt
pytest tests/ha
```

## License

[MIT](LICENSE). SiloHA contains no Silo source code.
