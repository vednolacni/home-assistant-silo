# Changelog

All notable changes to ha-silo are listed here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

In version 0.1.0 it was called Silomatic. The entry of that version keeps the names it had.

## [Unreleased]

## [0.4.1] - 2027-01-01

### Changed

- **Ready for Home Assistant 2027.1.** In its beta ha-silo was set up with a simulated Silo server,
  and its options, the three cards with their forms and the stream details in the dialog of a player
  were operated in Chromium, Firefox and WebKit, the engine of Safari. Version 0.4.0 came through
  the update as well, so it does not matter which of the two you update first.
- Home Assistant 2027.1 makes room for more in a message than a text and a title. Silo shows those
  two, so the message targets leave out the rest and still deliver the message.

### Fixed

- A dialog that was already open when ha-silo arrived on the page now gets its stream details, too.
  That could happen on a slow connection, with a link that opens the dialog of a player. Until now
  you had to close it and open it again.
- Text that you select in the stream details stays selected when only the bitrate or the number of
  streams changes.
- The sound of a direct stream now counts as converted when Silo says nothing else about it.

## [0.4.0] - 2026-12-31

The dialog of a player now shows how the stream gets there: played directly or converted, and why.

### Added

- **Stream details in the dialog of a player.** Tap a row of the who is watching card, or a player
  anywhere else in Home Assistant. Below the buttons you see whether it is played directly or
  converted, resolution, codecs, bitrate, device, app and user. If your version of Silo gives the
  reason for a conversion, that is there as well. There is nothing to switch on. A page that was
  open during the update shows it after a reload, and Home Assistant's app after a restart.
- Three attributes of the media players: `play_method_reasons`, `video_height` and
  `transcode_audio_channels`.

### Changed

- In the forms of the cards, "Technical details" is now called **Stream details** and says what it
  shows. The option is still `show_technical`, and still off until you switch it on.

### Fixed

- **A stream that Silo only repackages no longer looks converted.** The cards could show
  "2160p → 1080p" and "HEVC → COPY" for a picture that nobody touched. The attributes that start
  with `transcode_` are now only there for what is really converted.
- The resolution of a converted wide movie no longer misleads. One that keeps its size looked
  smaller, as in "2160p → 1606p", and Full HD was called "804p". This takes a version of Silo that
  gives the height of the file.
- When the sound is converted, the channels of the file stand beside its own codec and not beside
  the new one.

## [0.3.0] - 2026-12-30

The library card is now for everybody with an account on the server, not only for administrators.
It can show what is trending, and its details can be closed on an iPhone.

### Added

- **The library card works with every key that can read the library.** Choose the **Library** entity
  of ha-silo in it, for example `event.ha_silo_library`. Until now the card needed the player of a
  profile, and only an administrator's key brings those. The new option `profile` shows the library
  of another profile than the one in the options of ha-silo. A key that may not see who is watching
  does not hear of progress either, so an open card then looks for changes every five minutes.
- **Trending**, a new source of the library card: the row "Trending This Week" of Silo's home page,
  with what is popular right now, as far as your server has it.

### Changed

- A new library card starts with the **Library** entity. The cards you have stay as they are.
- The form of the library card offers only the entities that have a library, not every media player.
- **"Profiles for the dashboard" in the options of ha-silo alone decides whose library a dashboard
  may show.** Until now, disabling the player of a profile hid its library as well. If you relied on
  that, take the profile off the list there.
- When the library card finds no library, its message says what to check.

### Fixed

- **The details of a title can be closed on an iPhone.** Home Assistant's app draws a dashboard
  behind the clock of the phone too, and that is where the buttons to close and to go back were. The
  details now keep clear of the clock and of the bar at the bottom.
- The README said that the library card works with the key of an account that is not an
  administrator. It did not, and now it does.
- When a title or a library is gone from Silo, the library card says so. It used to blame the player.
- The form of the library card lists the names of the libraries as soon as it has them. Until now
  they stayed away until the next change of a state in Home Assistant.
- A picture that was asked for while ha-silo reloads no longer causes an error in the log.

## [0.2.0] - 2026-12-29

Silomatic is now called **ha-silo**. What it does has not changed.

### Changed

- **Breaking:** the domain is `ha_silo` instead of `silomatic`, so Home Assistant takes ha-silo
  for a new integration, and the Marketplace does not update Silomatic to it. If you installed
  version 0.1.0, remove it and install ha-silo.
  [Coming from Silomatic](docs/setup.md#coming-from-silomatic) has the steps.
- **Breaking:** the cards are now `custom:ha-silo-now-playing-card`,
  `custom:ha-silo-who-is-watching-card` and `custom:ha-silo-library-card`.
- **Breaking:** the actions start with `ha_silo.`, the event is `ha_silo_event`, and the IDs of
  the entities start with `ha_silo_`.
- The README describes the installation from the Marketplace and from HACS, where ha-silo can be
  found by searching.

## [0.1.0] - 2026-12-28

The first version. It needs Home Assistant 2026.6.0 or newer and a Silo server with version 2 of
the native API. This is an early preview: entity names and actions can still change.

### Added

**Setup**

- Connect a Silo server in the interface with its address and an API key. Silomatic finds out what
  the key can do and creates only the entities it can serve.
- Use two keys together, because no single key covers everything. Silomatic can create the second
  one for live updates, also when you reconfigure it later, and deletes it again when it is no
  longer used: when you remove the integration, replace the key or do not finish the setup.
- Choose the profile whose library Silomatic uses.
- Renew the keys when Silo refuses one, and change the address or the keys at any time.
- Options for the update interval, for the entities of profiles and playback devices, for the
  profiles whose library dashboards and the media browser may show, for the profiles whose
  release calendar is shown when it is read from another account, and for the address that
  opens Silo in a browser. They open with a menu, which also leads to the pairing of TVs.
- A profile that gets a PIN in Silo after it was released is hidden until an administrator
  releases it again, and a choice of profiles counts only for the account it was made in.
- Texts in English and Slovenian.

**Who is watching**

- See what each profile watches and what plays on each device, as media players with title,
  artwork, position and stream details.
- See how many streams are active, converted or remote, and their total bitrate.
- Start automations when playback starts, pauses, resumes or stops, with `silomatic_event` or an
  event entity. The entity leaves out the login name and Silo's IDs of people, devices and
  sessions.
- Start an automation when a playback reaches the end credits, for titles for which Silo knows
  where they begin. When the last report of the player is more than a minute old, Silomatic asks
  Silo before it announces them, so a pause between two updates does not cause a false event.
- See how long and how often was watched today, on the whole server and for each profile.
- Get changes at once over a live connection, and by asking at intervals without one.

**Control and messages**

- Pause, resume and stop playback, and end a session for good with a reason.
- Write a message to one device, one profile or all screens that are playing, with Home
  Assistant's `notify.send_message` or with `silomatic.send_message`, which can tell you whether
  the message arrived and, with `error_code`, why it did not.
- See on each media player whether a message would arrive, with the attribute
  `can_show_messages`.

**On the dashboard**

- Three dashboard cards that are installed with the integration: "Silomatic: now playing" for one
  profile or device, with controls, stream details, a message box and the power and volume
  of another entity, "Silomatic: who is watching" for everyone at once, and "Silomatic: library"
  for a shelf of titles as one profile sees them.
- The library card shows what was recently added, what to continue, what is next, the favorites
  or a whole library, as a carousel, a grid, a list or with one large title. It can search, and
  a tap opens the details of a title with cast, versions, seasons and episodes, watched marks
  and favorites.
- A calendar for each profile that is released in the options, with the coming episodes and
  movies among the titles it follows.

**The library**

- See the number of movies, series and episodes, the latest arrivals, and the storage they use.
- Start automations when movies and episodes are added and when items are removed. Large
  changes come as one event. Events name only what the chosen profile can see.
- Scan all libraries, one library or all of one type, and refresh their metadata. This is for
  administrators of Home Assistant and for automations.
- Search the library, read the details of an item, mark it as watched and make it a favorite,
  as any profile of the key's account. Users who are not administrators of Home Assistant can
  do this only as a profile that is released for dashboards. With two keys of one account, the
  one that may write is used.

**The server**

- See CPU, memory, disk and network use, errors and warnings, the last start, a pending restart,
  the version, the number of users and the state of media requests.
- See when the last backup succeeded and whether the backups need attention, and start a backup
  with a button, as an administrator of Home Assistant or from an automation.
- See how many problem reports of viewers are open.
- Download diagnostics for a bug report without keys, addresses, names or titles.
- When the server cannot be reached, the errors on screen and in the log do not name its
  address. It is written to the debug log only.

**Media requests**

- Start automations when somebody asks for a title and when a request is approved, declined,
  fulfilled or fails, with `silomatic_event` or the event entity "Media requests".
- List the open requests, and approve or decline one, for example from a notification on your
  phone. This is for administrators of Home Assistant and for automations.

**Start a title on a TV (experimental)**

- Pair a playback device with the media player that Android TV Remote, Android Debug Bridge,
  Apple TV or Roku made for the same TV. Then start a movie, an episode or a series with
  `media_player.play_media`, from Home Assistant's media browser, or with "Play on ..." in the
  library card. It has worked on one Android TV so far. A title that plays there already is left
  alone, and a paused one goes on.

**Documentation**

- An icon for the integration, and a README with pictures of every card and feature. The
  reference is in the pages of the folder `docs`.

### Fixed

Found when the reading side first ran against a real Silo server.

- The library card can order a library by rating. Silo refused the word Silomatic sent for it.
- The day an episode airs is known in lists too. Silo gives it another name there than in the
  details of the episode.
- The poster of what plays is handed to Home Assistant only when it is a picture.

Found when Silomatic first ran in a real Home Assistant.

- A title that is watched again shows how far it was watched. Silo keeps it marked as watched
  meanwhile, and the library card showed only the check mark.
- A row of the library card that stands at its start shows a title that arrives in front of the
  first one. The row used to move on with the old first title and hide the new one.
- The poster of what plays is a large one if Silomatic can read the library. The small one that
  Silo gives with a stream was too coarse for a card that it fills.
- The library card marks a series, too, while one of its episodes plays.
- The large picture above the details of a title, and the one of the layout `featured`, keep
  their upper part when they do not fit.
- The card picker suggests the library card for the player of a profile.
- The library card no longer flashes a thick frame when a dashboard opens.

Found when Silomatic first controlled a real TV.

- A title that the TV plays already is not sent to it again. Silo's app for Android TV froze when
  it was. Tapping twice sends a title once.
- The position of what plays stays where it was when it is paused or resumed from Home Assistant.
  It used to jump back by up to 20 seconds, to the last report of the player.

[Unreleased]: https://github.com/vednolacni/home-assistant-silo/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/vednolacni/home-assistant-silo/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/vednolacni/home-assistant-silo/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/vednolacni/home-assistant-silo/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/vednolacni/home-assistant-silo/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/vednolacni/home-assistant-silo/releases/tag/v0.1.0
