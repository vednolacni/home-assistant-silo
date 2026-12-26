# Dashboard cards

SiloHA brings two cards for Home Assistant dashboards. They are installed with
the integration: there is no resource to add and nothing to download.

- **Silo: now playing** shows what one profile or one device is playing, with
  controls and, if you want, a box for writing a message to that screen.
- **Silo: who is watching** lists everyone who is watching something right now.

The cards read the media players that SiloHA creates. They show nothing that
those entities do not hold, and they ask the Silo server for nothing themselves.

> **Not tried in a real Home Assistant yet.** The cards were built and looked at
> on a test page with stand-ins for Home Assistant's own elements, in a Chromium
> browser. That they are served and announced by Home Assistant is covered by
> the automated tests. If a card shows "Custom element doesn't exist" or looks
> wrong, please [report it](https://github.com/vednolacni/SiloHA/issues) with
> your Home Assistant version and browser.

## Adding a card

Open a dashboard, choose **Edit dashboard**, then **Add card**, and search for
"Silo". Both cards have a form for their options, so no YAML is needed. The YAML
below is for those who prefer it.

If the cards are missing from the list right after the first installation,
reload the page once.

## Silo: now playing

```yaml
type: custom:siloha-now-playing-card
entity: media_player.siloha_living_room_tv
```

| Option | Default | What it does |
|---|---|---|
| `entity` | none, required | A media player of SiloHA: a profile or a playback device. |
| `title` | none | A heading above the card. |
| `layout` | `horizontal` | `horizontal` puts the poster beside the text. `cover` fills the card with the poster and writes on it. |
| `show_poster` | `true` | The poster or episode picture. |
| `show_progress` | `true` | The progress bar, the position and the time that is left. |
| `show_controls` | `true` | Pause, resume and stop, as far as the player allows them. |
| `show_user` | `true` | The profile that is watching. |
| `show_device` | `true` | The device and the Silo app. |
| `show_technical` | `false` | Whether the stream is played directly or converted, with resolution, codecs and bitrate. |
| `show_message` | `false` | A box for writing a message to this screen. |
| `power_entity` | none | Any entity that can be switched on and off, such as the television itself. Adds a power button. |
| `volume_entity` | none | A media player whose volume the card sets, such as the television or a receiver. Adds a volume slider. |
| `idle` | `compact` | What the card does when nothing plays: `compact` shows one line, `hide` removes the card from the dashboard. |

Things to know:

- **Stop asks twice.** The first tap turns the button into "Tap again to stop";
  only the second one stops playback. The question goes away after a few
  seconds.
- **The power button acts on the first tap**, also when it switches a
  television off.
- **Silo's players have no volume of their own.** The slider sets the volume of
  the entity you name in `volume_entity`, and the card does not check that this
  is the same room.
- **The message box** sends the text with the action `siloha.send_message` and
  writes below the box what became of it: shown, shown on some screens, sent
  without a confirmation, or not sent and why. See
  [On-screen messages](../README.md#on-screen-messages) for what Silo needs for
  a message to arrive.
- **A movie shows no year**, because the media player holds none.

A card with everything switched on:

```yaml
type: custom:siloha-now-playing-card
entity: media_player.siloha_living_room_tv
title: Living room
layout: cover
show_technical: true
show_message: true
power_entity: media_player.living_room_tv
volume_entity: media_player.living_room_receiver
idle: hide
```

## Silo: who is watching

```yaml
type: custom:siloha-who-is-watching-card
```

Without options the card finds SiloHA's players by itself and shows one row for
each that is playing or paused, the playing ones first.

| Option | Default | What it does |
|---|---|---|
| `title` | none | A heading above the list, with the number of streams beside it. |
| `entities` | none | A list of media players to follow. With it, `players` is ignored. |
| `players` | `auto` | Which of SiloHA's players to follow when `entities` is not given: `devices`, `profiles`, or `auto`. |
| `show_poster` | `true` | A small poster in each row. |
| `show_progress` | `true` | A progress bar and the time that is left. |
| `show_technical` | `false` | Direct play or converted, resolution, codecs, bitrate, local or remote. |
| `show_controls` | `false` | Pause, resume and stop in each row. Stop asks twice here as well. |
| `max_rows` | no limit | The largest number of rows. The rest is summed up as "+3 more". |
| `empty` | `message` | What the card does when nobody is watching: `message` says so, `hide` removes the card from the dashboard. |

Things to know:

- **`auto` follows the playback devices** as soon as SiloHA knows one, and the
  profiles before that. A device gets its player the first time it plays, so a
  stream of a device that Silo does not name can be missing from the list.
  Choose `profiles` if you would rather have one row per person.
- **One stream can have two players**, the profile's and the device's. `auto`
  avoids showing it twice; a list in `entities` that names both shows both.
- A tap on a row opens the usual dialog of that media player.

## Loading the cards by hand

Home Assistant loads the cards on every page by itself. If you would rather
manage them as a dashboard resource, or a dashboard does not find them, add
this address under **Settings → Dashboards → Resources** with the type
**JavaScript module**:

```text
/siloha_frontend/siloha-cards.js
```

It always leads to the files of the installed version.

## Languages

English and Slovenian, following the language of your Home Assistant profile.
Other languages fall back to English.
