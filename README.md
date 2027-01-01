<div align="center">

![ha-silo](docs/images/logo.svg)

# ha-silo

### See who is watching, show your library and write to the screen.

<p>
<a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-2026.6%2B-18BCF2.svg" alt="Home Assistant 2026.6 or newer"></a>
<a href="https://github.com/Silo-Server/silo-server"><img src="https://img.shields.io/badge/Silo-API%20v2-F50B4F.svg" alt="Silo API version 2"></a>
<!-- ha-marketplace:exclude-start -->
<a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=vednolacni&amp;repository=home-assistant-silo&amp;category=integration"><img src="https://img.shields.io/badge/Marketplace%20%C2%B7%20HACS-default-41BDF5.svg" alt="In the default list of the Marketplace and of HACS"></a>
<!-- ha-marketplace:exclude-end -->
<a href="https://github.com/vednolacni/home-assistant-silo#good-to-know"><img src="https://img.shields.io/badge/Status-early%20preview-FA7604.svg" alt="Early preview"></a>
<a href="https://github.com/vednolacni/home-assistant-silo/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="MIT license"></a>
</p>

A [Home Assistant](https://www.home-assistant.io/) integration for your own [Silo](https://github.com/Silo-Server/silo-server) media server. It talks only to that server, with an API key you give it.

<p>
<a href="https://github.com/vednolacni/home-assistant-silo#get-started">Get started</a> &middot;
<a href="https://github.com/vednolacni/home-assistant-silo#dashboard-cards">Dashboard cards</a> &middot;
<a href="https://github.com/vednolacni/home-assistant-silo#guides">Guides</a> &middot;
<a href="https://github.com/vednolacni/home-assistant-silo#documentation">Documentation</a> &middot;
<a href="https://github.com/vednolacni/home-assistant-silo#good-to-know">Good to know</a> &middot;
<a href="https://github.com/vednolacni/home-assistant-silo/blob/main/CHANGELOG.md">What is new</a>
</p>

![The three dashboard cards of ha-silo side by side: now playing, who is watching and the library](docs/images/cards.webp)

<sub>A community project. Not affiliated with or endorsed by the Silo project or Silo Media L.L.C. "Silo" is a trademark of Silo Media L.L.C.</sub>

</div>

> [!IMPORTANT]
> **Early preview.** ha-silo is new and has run in one real home so far. [Good to know](https://github.com/vednolacni/home-assistant-silo#good-to-know) says what was tried there and what was not. If you try it, please [report](https://github.com/vednolacni/home-assistant-silo/issues) what works and what does not.

## Features

| See what is playing | Know who is watching |
| :---: | :---: |
| ![The now playing card: a poster, the title, the progress and buttons for pause and stop](docs/images/feature-now-playing.webp) | ![The who is watching card: a row for each stream with the person, the screen and the time left](docs/images/feature-who-is-watching.webp) |
| Poster, progress, pause and stop, for one profile or one screen | A row for each stream: who, on which screen, and how long is left |

| Your library on the dashboard | Every detail of a title |
| :---: | :---: |
| ![The library card with one large new title above a row of posters](docs/images/feature-library.webp) | ![The details of a series: buttons to play it, mark it as watched and open it in Silo, its description, and how much of each season is watched](docs/images/feature-details.webp) |
| What is new, what to continue, what is trending, your favorites or a whole library | Seasons and episodes, cast and versions. Mark a title as watched or make it a favorite |

| Write to the screen | Start it on the TV |
| :---: | :---: |
| ![The now playing card with a field for a message, and the note that it was shown on the screen](docs/images/feature-message.webp) | ![The details of a movie with a choice of three TVs to play it on](docs/images/feature-play-on-tv.webp) |
| A text on the screen that is playing: one screen, one person or everybody | The TV's own integration opens the title in Silo's app. Seen working on an Android TV |

Make it yours:

| Stream details and the room's remote | A cover that fills the card |
| :---: | :---: |
| ![The now playing card with the quality of the stream, a power button, a volume slider and a field for a message](docs/images/feature-stream-details.webp) | ![The now playing card as one large picture, with the title and the buttons on it](docs/images/feature-cover.webp) |
| Quality, conversion and bitrate, with the power and volume of the TV or receiver in the room | The poster as the whole card, with the title and the buttons on it |

| A shelf for what comes next | A search for the whole library |
| :---: | :---: |
| ![A row of posters to continue watching, each with its progress](docs/images/feature-shelves.webp) | ![A library with a search field above the movies it found](docs/images/feature-search.webp) |
| Continue watching, next up or favorites, as one row to scroll | Find a title, or filter and sort a library the way you like it |

| A row, a grid, a list or one large title | Pause or stop any screen |
| :---: | :---: |
| ![A library as a list with small posters, years, ratings and genres](docs/images/feature-list.webp) | ![The who is watching card with the quality of each stream and buttons for pause and stop in every row](docs/images/feature-controls.webp) |
| Four layouts for every shelf | Who is watching can show the stream details and the buttons in every row |

The pictures were taken in a real Home Assistant, with titles from a real Silo library. Who is watching, where and how far is made up for them.

Also built in:

- 🔔 **Automations.** Events when playback starts, pauses, resumes, stops and reaches the end credits, when movies and episodes arrive, and when somebody asks for a title.
- 🎬 **Media requests.** See what people asked for, and approve or decline it from a notification on your phone.
- 📅 **A release calendar** for each profile you choose, with the coming episodes and movies of the titles it follows.
- ⏱️ **Watch time.** How long and how often was watched today, on the whole server and for each profile.
- 🩺 **The server's health.** CPU, memory, disk and network, errors and warnings, a pending restart, backups and open problem reports.
- 🔘 **Buttons** that scan your libraries and start a backup.
- 📺 **A media player** for every profile and every playback device, and Home Assistant's media browser for a paired TV.
- 🔑 **The key you have is enough.** ha-silo tries what your API key may do and creates only what the key can serve.
- 🌍 **English and Slovenian.**

<details>
<summary><b>Every feature in detail</b></summary>

All of it in more words:

- **Who is watching.** A media player for every profile and every playback device, with title, artwork, position and the details of the stream. Tap one, and the dialog of Home Assistant shows how the stream gets there: played directly or converted, resolution, codecs, bitrate and, if your version of Silo tells, why it is converted. Sensors count the streams, how many of them are converted or remote, and their bitrate. [Entities](docs/entities.md) lists them all.
- **Control and messages.** Pause, resume and stop from Home Assistant, end a session for good, and write a text message to one screen, one person or every screen that is playing. See [Actions](docs/actions.md) and [On-screen messages](docs/messages.md).
- **The library on your dashboard.** Recently added, continue watching, next up, trending, favorites or a whole library as a card, with details, cast, seasons and episodes. Mark a title as watched or make it a favorite. See [Dashboard cards](docs/cards.md).
- **Automations.** Events when playback starts, pauses, resumes, stops and reaches the end credits, when movies and episodes arrive, and when somebody asks for a title. [Events](docs/events.md) has their fields, and [Examples](docs/examples.md) nine automations and scripts to copy.
- **Media requests.** See what people asked for, and approve or decline it, for example from a notification on your phone. See [Media requests](docs/requests.md).
- **Release calendar and watch time.** A calendar of the coming episodes and movies for each profile, and how long was watched today, on the whole server and per profile. See [Release calendar](docs/calendar.md) and [Watch time, plays and end credits](docs/viewing.md).
- **Looking after the server.** CPU, memory, disk and network use, errors and warnings, a pending restart, backups with a button that starts one, open problem reports, and buttons that scan your libraries. See [Looking after the server](docs/server.md).
- **Start a title on a TV (experimental).** Pair a TV with its Android TV Remote, Android Debug Bridge, Apple TV or Roku integration, then start movies, episodes and series from automations, the media browser or the library card. It has worked on one Android TV so far. Nobody has tried an Apple TV or a Roku yet. See [Start a title on a TV](docs/launch.md).

What you get depends on your API key: **API keys** under [Guides](https://github.com/vednolacni/home-assistant-silo#guides) says which key gives what.

</details>

## Get started

You need Home Assistant **2026.6** or newer, and a Silo server with version 2 of its API (`/api/v2`) that Home Assistant can reach.

1. **Create an API key in Silo.** If you administer the server and want everything, create one key **without scopes** on the API keys page of Silo's administration (`/admin/api-keys`). Silo shows the key only once. **API keys** under [Guides](https://github.com/vednolacni/home-assistant-silo#guides) lists the other choices.

   <!-- ha-marketplace:exclude-start -->

2. **Install ha-silo.** Search for **ha-silo** in the Marketplace, or in HACS if your Home Assistant is older than 2026.11. This button opens it there:

   [![Open your Home Assistant instance and open ha-silo in the Marketplace or in HACS.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=vednolacni&repository=home-assistant-silo&category=integration)

   **Installing** under [Guides](https://github.com/vednolacni/home-assistant-silo#guides) has every step, also for copying the files by hand.

   <!-- ha-marketplace:exclude-end -->

3. **Add the integration.** After an installation from the Marketplace, Home Assistant opens the setup by itself. Otherwise go to **Settings > Devices & services > Add integration** and choose **ha-silo**, or use this button:

   [![Open your Home Assistant instance and start setting up ha-silo.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ha_silo)

4. **Enter the server's address and the key.** The address looks like `http://silo.local:8070`. After a key without scopes, ha-silo offers to create the second key it needs for live updates. Accept, then choose the profile whose library the sensors use.
5. **Add the cards.** Open a dashboard, choose **Edit dashboard**, then **Add card**, and search for "ha-silo".

Every step, the options and how to renew a key are in [Setup and options](docs/setup.md).

## Dashboard cards

The three cards come with the integration. There is nothing else to install, and each card has a form for its options.

<details>
<summary><b>ha-silo: now playing</b>: one profile or one screen, with its buttons</summary>

What one profile or one device is playing: poster, progress, pause, resume and stop. On request it also shows the stream details, a box for a message to that screen, and the power and volume of the television or receiver in the same room.

![The now playing card in its two layouts, light and dark](docs/images/card-now-playing.webp)

```yaml
type: custom:ha-silo-now-playing-card
entity: media_player.ha_silo_living_room_tv
```

</details>

<details>
<summary><b>ha-silo: who is watching</b>: everybody at once</summary>

Everyone who is watching something right now, one row per screen. A tap on a row opens the player and shows how the stream gets there: played directly or converted, resolution, codecs and bitrate.

![The who is watching card, light and dark](docs/images/card-who-is-watching.webp)

```yaml
type: custom:ha-silo-who-is-watching-card
```

</details>

<details>
<summary><b>ha-silo: library</b>: a shelf of titles, and the details of each</summary>

A shelf of titles as one profile sees them: recently added, continue watching, next up, trending, favorites or a whole library, as a carousel, a grid, a list or with one large featured title.

![The library card with a featured title and as a list](docs/images/card-library.webp)

```yaml
type: custom:ha-silo-library-card
entity: event.ha_silo_library
source: continue_watching
```

`event.ha_silo_library` is the **Library** entity of ha-silo. You have it with every key that can read the library, also with that of an account that is not an administrator.

A tap on a title opens its details: description, cast, versions, seasons and episodes, watched marks and favorites, a script of your own, and for a paired TV the button "Play on ...".

![The details of a movie and of a series, opened from the library card](docs/images/card-library-details.webp)

</details>

Every option of the three cards is in [Dashboard cards](docs/cards.md).

## Guides

<!-- ha-marketplace:exclude-start -->

<details>
<summary><b>Installing</b>: from the Marketplace, with HACS or by hand</summary>

**Home Assistant 2026.11 or newer, from the Marketplace:**

1. Go to **Settings > Marketplace** and search for **ha-silo**. On your first visit, the Marketplace shows a notice to accept. It does not need a GitHub account for ha-silo.
2. Open **ha-silo** and select **Install**. The first installation needs no restart, and Home Assistant goes straight on to the setup. Have your API key ready.

**Home Assistant 2026.6 to 2026.10, with HACS:**

1. Open HACS and search for **ha-silo**.
2. Download it, and restart Home Assistant.

**Updates** from the Marketplace or HACS appear among the other updates of Home Assistant. Restart it after an update.

**By hand:**

1. Copy the folder `custom_components/ha_silo` from this repository to `custom_components/ha_silo` in your Home Assistant configuration folder (the one with `configuration.yaml`).
2. Restart Home Assistant.

</details>

<!-- ha-marketplace:exclude-end -->

<details>
<summary><b>API keys</b>: which key gives what</summary>

An API key is a text that starts with `sa_`. It always acts for the Silo account it belongs to and can never do more than that account may.

| You | Create in Silo | You get |
| --- | --- | --- |
| administer the server and want everything | One key **without scopes**. ha-silo offers to create the second key it needs for live updates | Everything |
| administer the server and do not want to hand out full access | One key with the scopes `admin:monitor:read`, `admin:sessions:control`, `catalog:read`, `watch:read` and `watch:write` | Everything except library scans, metadata refreshes, the library size, backups, deciding media requests and the release calendar |
| are not an administrator | One key with the scopes `catalog:read` and `watch:write` | The library and its card, but not who is watching |

**Not an administrator?** Silo lets you create a key once an administrator has turned on **Let users create API keys**. In the library card, choose the entity **Library**: there are no players without an administrator's key.

ha-silo does not ask what kind of key it was given. It tries what the key can do and creates only the entities the key can serve. A key without scopes on an administrator account can do nearly everything that administrator can, so treat it like a password.

Why there are two keys, what each scope is for and when ha-silo deletes the key it created: [API keys](docs/keys.md).

</details>

<details>
<summary><b>On-screen messages</b>: from a card, an automation or a notification</summary>

Write a text that appears on the screens that are playing: one screen, one person or all of them. It works from the card, from an automation and from Home Assistant's own **Notify** actions.

![The message box of the now playing card: a text to send, and the note that it was shown](docs/images/message.webp)

```yaml
action: ha_silo.send_message
target:
  entity_id: media_player.ha_silo_living_room_tv
data:
  message: Dinner is ready.
```

Only an app that has a live control connection to Silo shows a message. How to tell, and what the answer of the action says, is in [On-screen messages](docs/messages.md).

</details>

<details>
<summary><b>Automations</b>: react to what happens on the server</summary>

Everything ha-silo notices becomes an event of the type `ha_silo_event` and the state of an event entity. This tells your phone when somebody starts to watch:

```yaml
alias: Somebody started watching
triggers:
  - trigger: event
    event_type: ha_silo_event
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

[Events](docs/events.md) lists every event and its fields, and [Examples](docs/examples.md) has nine automations and scripts to copy.

</details>

<details>
<summary><b>Start a title on a TV</b>: an experiment with Android TV, Apple TV and Roku</summary>

Silo's server cannot start anything on a device by itself. So ha-silo asks the integration that already controls the TV in Home Assistant to open the title in the Silo app: Android TV Remote, Android Debug Bridge, Apple TV or Roku. **It has worked on one Android TV so far**, through Android TV Remote and through Android Debug Bridge. Nobody has tried an Apple TV or a Roku yet.

1. Open **Settings > Devices & services > ha-silo > Configure** and choose **Play on a TV (experimental)**.
2. Under **Playback device**, choose the device as Silo knows it, and under **Media player of the same TV** the player that the other integration made for that TV.
3. Start a title with **Play on ...** in the library card, from Home Assistant's media browser, or with `media_player.play_media` in an automation.

![The details of an episode with the button "Play on ...", and the choice between several TVs](docs/images/launch.webp)

What you need, what it interrupts and what to do when nothing happens: [Start a title on a TV](docs/launch.md).

</details>

## Documentation

| For | Read |
| --- | --- |
| Setting up | [Setup and options](docs/setup.md) · [API keys](docs/keys.md) · [Troubleshooting](docs/troubleshooting.md) |
| The dashboard | [Dashboard cards](docs/cards.md) |
| Automations | [Events](docs/events.md) · [Actions](docs/actions.md) · [Examples](docs/examples.md) |
| What Home Assistant gets | [Entities](docs/entities.md) |
| Texts on the screen | [On-screen messages](docs/messages.md) |
| Requests, releases and viewing | [Media requests](docs/requests.md) · [Release calendar](docs/calendar.md) · [Watch time, plays and end credits](docs/viewing.md) |
| The server | [Looking after the server](docs/server.md) |
| A TV | [Start a title on a TV](docs/launch.md) |
| Releases | [Changelog](CHANGELOG.md) |

## Where data goes

ha-silo talks to your Silo server, at the address you entered and with the key or keys you gave it, and it loads pictures from where Silo keeps them. The cards get their data and their pictures from Home Assistant. Nothing goes anywhere else, and there is no telemetry.

<details>
<summary><b>What goes where, exactly</b></summary>

- **Your Silo server.** ha-silo reads the sessions, the library, the server's health and whatever else your key allows. It sends something only when you use it: a command for a session, a message for a screen, a watched mark or a favorite, a scan, a backup, a decision about a media request.
- **Where the pictures come from.** Silo gives a link for each poster. Home Assistant loads the picture from there: from your server, or from the storage service your server uses. The key is not sent along.
- **What the setup sends.** A key cannot read its own rights, so ha-silo tries them. Three of these tries are requests that would change something if they named a real thing: a command for a session, the removal of a favorite, and the approval of a media request. Each names a random ID that belongs to nothing. They are repeated whenever the integration loads.
- **The key ha-silo creates.** Only if you accept the offer during setup, ha-silo creates a second key on your server, named "Home Assistant (ha-silo)". It deletes that key again when you remove the integration or replace the key. [API keys](docs/keys.md) has the details.
- **Your browser.** A card shows what Home Assistant passes on. Two buttons lead out of Home Assistant, and only when you tap them: **Open in Silo** opens your server's own page, and **Trailer** opens the trailer on YouTube or Vimeo.
- **A TV.** To start a title, ha-silo hands a link with the title's ID to the integration of the TV you paired.
- **Diagnostics.** What you download for a bug report describes the connection and what your keys can do. It leaves out the keys, the server's address, who uses the server and what they watch.

</details>

## Good to know

- **No seek, no volume, no next title.** For a running session Silo's API offers pause, resume, stop, message and end. ha-silo cannot start playback through the server either.
- **Starting a title on a TV is an experiment.** It has worked on one Android TV so far. Nobody has tried an Apple TV or a Roku yet.
- **Without live updates** ha-silo still works, but it asks at intervals: a change in playback arrives up to 10 seconds late by default.
- **A pause with the TV's own remote arrives late, too.** Silo hears of it only with the next report of its app, after up to ten seconds. A pause from Home Assistant is there at once.
- **Links to Silo** in the library card use the server address you entered. If people open Silo at another address, enter it in the options as **Address for Open in Silo**.
- **Scans, backups and media requests** are for administrators of Home Assistant and for automations. For anybody else these buttons and actions fail.
- **It used to be called Silomatic**, in version 0.1.0. If you installed that version, remove it and install ha-silo: [Coming from Silomatic](docs/setup.md#coming-from-silomatic) has the steps.
- **There is another integration for Silo.** [Silo Media Server](https://github.com/JosephMcGrath1999/HA_SiloMediaServer) is a project of its own, with many sensors for the library, media requests and releases. ha-silo is the one with players you can control, messages on the screen, events for playback and cards for the dashboard. Home Assistant tells the two apart, so you can have both.

<details>
<summary><b>What has been tested, and what has not</b></summary>

Every part has automated tests. They run against a simulated Silo server, in two Home Assistant releases, 2026.6.4 and 2026.12.4, and in the beta of 2027.1. In all three the cards, their forms, the options and the stream details were also operated in Home Assistant's own app, in Chromium, Firefox and WebKit, the engine of Safari. A simulation behaves as its authors understood the real thing, so ha-silo has also run in one real home: Home Assistant 2026.12.3, later 2026.12.4, and a Silo server, with an administrator's key and a monitoring key. What that showed is fixed and listed in the [changelog](CHANGELOG.md).

Seen working there:

- The setup, the options, the diagnostics, and a restart of Home Assistant while something was playing.
- Live updates, the media players for direct and converted streams, the sensors and the release calendar.
- Pause, resume, stop and end, and a message on the screen, with Silo's app for Android TV.
- The events for a start, a pause, a resume, a stop and the end credits.
- The start of an episode and of a series on an Android TV, through Android TV Remote and through Android Debug Bridge, and the media browser of a paired TV.
- The three cards and their forms in a Chromium browser, on a wide screen and at the width of a phone, with their buttons, the message box, the search, the details and the seasons.
- The stream details in the dialog of a player, for direct play.
- Searching, reading the details of a title, marking it as watched and making it a favorite.
- The buttons that scan a library and start a backup.

Not seen working on anything real yet:

- The start of a title on an Apple TV or a Roku.
- Metadata refreshes, and decisions about media requests.
- The key of an account that is not an administrator. The library card with such a key has run against the simulated server only.
- The stream details in that dialog for a converted stream, and the reasons for it. They have only been seen with made-up data.
- Other apps than Silo's for Android TV.
- The cards in Home Assistant's app for Android, and in Firefox with a real server. In the app for the iPhone, somebody else has opened and closed the details of a title.

If you try it, please [open an issue](https://github.com/vednolacni/home-assistant-silo/issues). Reports about on-screen messages on different apps, large libraries and servers behind a reverse proxy help most. "It works with these versions" is a useful report, too.

</details>

<details>
<summary><b>How often ha-silo asks the server</b></summary>

- **With live updates** changes arrive at once. ha-silo still reads the list of sessions at intervals, to refresh the position and to catch anything the connection missed.
- **Without live updates** something that starts and stops between two reads is not seen. If a session disappears before Silo has recorded why, ha-silo waits up to two minutes before it reports the stop.
- **Other things:** server health and media request counters every minute; profiles, device names and libraries every 30 minutes; library counts every 15 minutes, and soon after a change if there are live updates.

</details>

## Contributing

Reports are welcome, and so are pull requests: [open an issue](https://github.com/vednolacni/home-assistant-silo/issues) to say what works, what does not, or what is missing.

<details>
<summary><b>How it is built and tested</b></summary>

The client, the models and the handling of live events do not import Home Assistant, so their tests run anywhere. The cards have tests of their own and a demo page in `dev/cards`.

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

Those in `tests/live` start a Home Assistant of their own and operate the cards in its app, in a real browser. GitHub Actions runs them once a week, also with the newest beta of Home Assistant:

```bash
python -m pip install homeassistant -r requirements_live.txt
python -m playwright install chromium
pytest tests/live
```

The pictures of the feature grid are made by `dev/readme/tiles.py` from screenshots of the cards, all at one size, so one can be replaced without the others.

</details>

## Credits

Built for [Silo](https://github.com/Silo-Server/silo-server), the self-hosted media server. ha-silo contains no Silo source code.

The idea and the list of features follow [JellyHA](https://github.com/zupancicmarko/JellyHA), which does the same for Jellyfin. ha-silo contains none of its code either.

## AI disclosure

ha-silo was made with the help of AI. The code, the tests and this documentation were written with Claude, by Anthropic.

## License

[MIT](LICENSE), for the code and the documentation. The posters and other artwork in the pictures belong to their owners and are not part of it.

Not affiliated with or endorsed by the Silo project or Silo Media L.L.C. "Silo" is a trademark of Silo Media L.L.C.
