# Dashboard cards

Part of the [ha-silo documentation](../README.md#documentation).

ha-silo brings three cards for Home Assistant dashboards. They are installed with
the integration: there is no resource to add and nothing to download.

- **ha-silo: now playing** shows what one profile or one device is playing, with
  controls and, if you want, a box for writing a message to that screen.
- **ha-silo: who is watching** lists everyone who is watching something right now.
- **ha-silo: library** shows a shelf of titles from the library of one profile:
  recently added, continue watching, trending, favorites and more, with the
  details of a title one tap away.

The first two cards read the media players that ha-silo creates and nothing
else, so they need an API key that may see who is watching. The library card
works with every key that can read the library. It asks ha-silo for titles, and
ha-silo asks Silo. No card talks to the Silo server itself, and no picture is
loaded from it directly.

ha-silo also adds [stream details](#stream-details-in-the-dialog-of-a-player) to the
dialog that Home Assistant opens for a player.

> **Tried in one real Home Assistant so far**, version 2026.12.4 with a real Silo
> server, in a Chromium browser, on a wide screen and at the width of a phone.
> The buttons for pause and resume, the message box and the volume were used with a
> real TV there. In Firefox and in WebKit, the engine of Safari, the cards have only
> run with a simulated Silo server, in Home Assistant 2026.6.4, 2026.12.4 and the beta
> of 2027.1. Somebody else opened and closed the details of a title in Home Assistant's
> app on an iPhone. Nobody has tried a screen reader. If a card shows "Custom element
> doesn't exist" or looks wrong, please
> [report it](https://github.com/vednolacni/home-assistant-silo/issues) with your Home
> Assistant version and browser.

## Adding a card

Open a dashboard, choose **Edit dashboard**, then **Add card**, and search for
"Silo". Every card has a form for their options, so no YAML is needed. The YAML
below is for those who prefer it.

If the cards are missing from the list right after the first installation,
reload the page once. Do the same if they show "Configuration error" after a
restart: a page that was opened while Home Assistant was still starting does not
know them yet.

## ha-silo: now playing

![The now playing card in its two layouts, light and dark](images/card-now-playing.webp)

```yaml
type: custom:ha-silo-now-playing-card
entity: media_player.ha_silo_living_room_tv
```

| Option | Default | What it does |
|---|---|---|
| `entity` | none, required | A media player of ha-silo: a profile or a playback device. |
| `title` | none | A heading above the card. |
| `layout` | `horizontal` | `horizontal` puts the poster beside the text. `cover` fills the card with the poster and writes on it. |
| `show_poster` | `true` | The poster or episode picture. |
| `show_progress` | `true` | The progress bar, the position and the time that is left. |
| `show_controls` | `true` | Pause, resume and stop, as far as the player allows them. |
| `show_user` | `true` | The profile that is watching. |
| `show_device` | `true` | The device and the Silo app. |
| `show_technical` | `false` | Whether the stream is played directly or converted, with resolution, codecs and bitrate. The form calls it **Stream details**. |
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
- **The message box** sends the text with the action `ha_silo.send_message` and
  writes below the box what became of it: shown, shown on some screens, sent
  without a confirmation, or not sent and why. See
  [On-screen messages](messages.md) for what Silo needs for
  a message to arrive. When Silo cannot reach a screen, the box is closed and
  says so.
- **The poster is a large one** if ha-silo can read the library and the profile
  you chose during the setup can see the title. Otherwise it is the small one
  that belongs to the stream, which looks soft in the layout `cover`.
- **A movie shows no year**, because the media player holds none.

A card with everything switched on:

```yaml
type: custom:ha-silo-now-playing-card
entity: media_player.ha_silo_living_room_tv
title: Living room
layout: cover
show_technical: true
show_message: true
power_entity: media_player.living_room_tv
volume_entity: media_player.living_room_receiver
idle: hide
```

## ha-silo: who is watching

![The who is watching card, light and dark](images/card-who-is-watching.webp)

```yaml
type: custom:ha-silo-who-is-watching-card
```

Without options the card finds ha-silo's players by itself and shows one row for
each that is playing or paused, the playing ones first.

| Option | Default | What it does |
|---|---|---|
| `title` | none | A heading above the list, with the number of streams beside it. |
| `entities` | none | A list of media players to follow. With it, `players` is ignored. |
| `players` | `auto` | Which of ha-silo's players to follow when `entities` is not given: `devices`, `profiles`, or `auto`. |
| `show_poster` | `true` | A small poster in each row. |
| `show_progress` | `true` | A progress bar and the time that is left. |
| `show_technical` | `false` | Direct play or converted, resolution, codecs, bitrate, local or remote. The form calls it **Stream details**. |
| `show_controls` | `false` | Pause, resume and stop in each row. Stop asks twice here as well. |
| `max_rows` | no limit | The largest number of rows. The rest is summed up as "+3 more". |
| `empty` | `message` | What the card does when nobody is watching: `message` says so, `hide` removes the card from the dashboard. |

Things to know:

- **`auto` shows every stream once.** One stream can have two players, the
  device's and the profile's. `auto` looks at both kinds and shows the device,
  or the profile where Silo does not name the device. Choose `profiles` if you
  would rather have one row per person.
- **A list in `entities` is shown as it is.** If it names both players of a
  stream, the stream has two rows.
- **A profile that plays on several devices at once** has one player, which
  shows one of the streams. If Silo does not name the other device, that stream
  is missing.
- **A tap on a row opens the dialog of that media player**, with the
  [stream details](#stream-details-in-the-dialog-of-a-player).

## ha-silo: library

![The library card with a featured title and as a list](images/card-library.webp)

```yaml
type: custom:ha-silo-library-card
entity: event.ha_silo_library
```

A shelf of titles, as one Silo profile sees them: with that profile's age limit,
progress and favorites. Titles can carry marks: new, watched, how many episodes
are left, how far a title was watched, and who is watching it right now.

A tap opens the details: description, cast, quality, versions, and for a series
its seasons and episodes. From there a title can be marked watched or made a
favorite, opened in Silo, or its trailer opened in a new tab.

![The details of a movie and of a series, opened from the library card](images/card-library-details.webp)

**It can start a title on a TV, as an experiment.** Pair a TV in the options of
ha-silo first, as [Start a title on a TV](launch.md) describes. The details then
have a button "Play on ..." with the name of the TV, or a choice when you paired
several. Without a paired TV there is no such button. "Open in Silo" opens the
title's page in Silo's web app, in a new tab.

### Before you start

- **`entity` is the Library entity of ha-silo**, `event.ha_silo_library`. You have
  it with every API key that can read the library, also with that of an account
  that is not an administrator. The card shows the profile that is chosen in the
  options of ha-silo, or the one you name as `profile`.
- **The player of a profile works as well**, for example
  `media_player.ha_silo_anna`. Such players need a key that may see who is
  watching. The player of a device has no library.
- The profile has to belong to the account whose API key ha-silo uses.
- **An administrator decides which profiles the card may show**, in the options
  of ha-silo under "Profiles for the dashboard". Until somebody chooses, these
  are the profiles without a PIN. For any other profile the card says that its
  library is not released.
- **Everybody who can open the dashboard sees the library of that profile**,
  what it has watched and its favorites. If the API key may write, they can
  change its watched marks and favorites as well. The PIN of a profile that was
  selected in the options does not protect it here. One that gets its PIN later
  is hidden until it is selected again.
- The buttons for watched and favorite only appear when the API key may write
  and the Home Assistant user may control the entity of the card. If the profile
  has a player, the user needs the right to that, too.

### Options

| Option | Default | What it does |
|---|---|---|
| `entity` | none, required | The **Library** entity of ha-silo, or the media player of a profile. |
| `profile` | as in the options of ha-silo | Whose library to show: the name of a profile, or its id, which the form uses. Only with the Library entity. A player says by itself whose it is. |
| `title` | none | A heading above the shelf. For a library and for search results the number of titles stands beside it, when Silo knows it exactly. |
| `source` | `recently_added` | What to show: `recently_added`, `continue_watching`, `next_up`, `trending`, `favorites` or `library`. |
| `library` | all | The id of one library. The form lists them by name. Leave it out for `trending`, see [below](#things-to-know). |
| `media_type` | all | Only `movie`, `series` or `episode`. Works for favorites, too: with `movie` the shelf holds the favorite movies only. What is trending are movies and series, never episodes. |
| `filter` | `all` | With `source: library`: `all`, `unwatched` or `watched`. |
| `sort` | `added` | With `source: library`: `added`, `title`, `year`, `rating` (that of TMDB) or `release`. |
| `order` | `default` | With `source: library`: `default`, `ascending` or `descending`. By default titles run from A to Z, everything else newest or highest first. |
| `limit` | `12` | How many titles to load at first, up to 100. More follow as you scroll, or with "Show more" in the grid. |
| `layout` | `carousel` | `carousel` is one row to scroll, `grid` shows posters in rows, `list` puts the text beside small posters, `featured` shows the first title large above a row with the rest. |
| `columns` | by width | The number of columns of the grid. |
| `show_title` | `true` | The title below the poster. |
| `show_year` | `true` | The year. Episodes always show their season and number. |
| `show_rating` | `false` | The rating, that of TMDB if there is one, otherwise IMDb's. |
| `show_runtime` | `false` | The runtime. |
| `show_genres` | `false` | The first two genres. |
| `show_progress` | `true` | How far a started title was watched. A title that is watched again shows this in place of its check mark. |
| `show_watched` | `true` | A check mark on watched titles, and the number of unwatched episodes on a series. |
| `new_badge_days` | `3` | For how many days after it was added an unwatched title is marked as new. `0` turns the mark off. |
| `show_now_playing` | `true` | Mark a title that somebody is watching, with the name of the profile. |
| `hide_spoilers` | `false` | For episodes that were not watched: no picture taken from the episode, only its poster, and no description until you ask for it. |
| `show_search` | `false` | A field for searching the library. |
| `tap_action` | `details` | What a tap on a title does: `details`, `open` (Silo's page of it in a new tab), `script` or `none`. |
| `script` | none | A script for `tap_action: script`. The details offer it as a button, too. |
| `empty` | `message` | What the card does when there is nothing to show: `message` says so, `hide` removes the card from the dashboard. With a search field it always stays. |

![Continue watching as a row, and a library with its search field](images/card-library-shelves.webp)

Movies nobody on this profile has watched yet, the best rated first, in a grid
with a search field:

```yaml
type: custom:ha-silo-library-card
entity: event.ha_silo_library
profile: Ines
title: What to watch
source: library
media_type: movie
filter: unwatched
sort: rating
layout: grid
show_rating: true
show_search: true
```

### Things to know

- **What is trending comes from the home page of Silo.** Its row "Trending This
  Week" holds what is popular on TMDB, as far as your server has it. The card
  shows the same titles in the same order. If that row is empty or an
  administrator removed it, the card takes the row with what is popular on the
  server itself, if there is one. The pages of single libraries have no such row
  unless an administrator adds it, so with a `library` the shelf usually stays
  empty. To see only movies or only series, use `media_type`.
- **The shelf keeps itself up to date.** ha-silo tells the card when the library
  or the profile's progress changes, and a card reads again at least every 12
  hours. Without a key that may see who is watching, ha-silo does not hear of
  progress, so an open card looks again every five minutes. While Silo does not
  answer, the titles already on show stay.
- **The mark for who is watching** appears on movies, on episodes, and on a
  series while one of its episodes plays. Silo names the series of a stream only
  by its title, so another series with the same title is marked as well. The mark
  needs a key that may see who is watching, and so does "Play on ...".
- **A script receives the title as variables:** `content_id`, `media_type`,
  `title`, `year`, `series_id`, `series_title`, `season_number`,
  `episode_number`, `open_url` and others. `player` is the entity of a card that
  shows the player of a profile, and `profile` is the profile that a card names.
  What the card or Silo does not know is not set, so give such variables a
  default. The script runs with the rights of the user who taps.
- **"Play on ..." for a series** starts the next episode of the profile that
  watched on that TV last, not of the profile the card shows. If nothing starts,
  the details say why.
- **"Open in Silo" leads to the server address** that ha-silo uses, unless an
  administrator enters another one in the options under "Address for Open in
  Silo". That address must be reachable from the device you tap on.
- **Titles and descriptions are shown as Silo sends them.** They are not
  translated.

What the card says when something is wrong:

| Message | What to do |
|---|---|
| This profile's library is not released for you | Release the profile in the options of ha-silo, or ask an administrator. The Home Assistant user also needs the right to see the entity of the card, and the player of the profile if it has one. |
| This profile's library can't be read | The profile belongs to another account than the API key, or the key lacks a permission. |
| ha-silo finds no library here | Choose the Library entity or the player of a profile. A device has no library. If the card names a `profile`, check its name. A profile that is new in Silo or has a new name there is known after a reload of ha-silo. Right after a restart the message goes away by itself. |
| Silo has nothing here for this profile | The library that the card names is gone, or the profile may not open it. Choose another one, or leave `library` out. |

## Stream details in the dialog of a player

A tap on a player anywhere in Home Assistant opens a dialog with its picture and
buttons. While a player of ha-silo plays something, ha-silo adds below the buttons
how the stream gets there:

- played directly or converted, resolution, codecs, bitrate, and whether the stream
  stays in the local network. Of what changes on the way, you see both ends, for
  example "2160p → 1080p"
- why Silo converts or repackages the file
- the device, the app and who is watching

There is nothing to switch on, and it works on every dashboard, also without the
cards. What Silo does not say is left out.

Things to know:

- **After an update, reload the pages that are open**, and close Home Assistant's
  app and open it again. Until then they have the old version of ha-silo.
- **The reason takes a version of Silo that gives it.** All reasons are listed in
  [Why a stream is converted](entities.md#why-a-stream-is-converted).
- **A player with several streams** shows one of them, and the dialog says so.
- **The dialog belongs to Home Assistant**, which can change it with any version.
  Then the details may be missing, and the rest of the dialog works as before.

> Tried in Home Assistant 2026.12.4, and with real streams only for direct play. What
> a converted stream shows has only been seen with made-up data. If something is
> missing or wrong, please
> [report it](https://github.com/vednolacni/home-assistant-silo/issues).

## Loading the cards by hand

Home Assistant loads the cards on every page by itself. If you would rather
manage them as a dashboard resource, or a dashboard does not find them, add
this address under **Settings → Dashboards → Resources** with the type
**JavaScript module**:

```text
/ha_silo_frontend/ha-silo-cards.js
```

It always leads to the files of the installed version.

## Languages

English and Slovenian, following the language of your Home Assistant profile.
Other languages fall back to English.
