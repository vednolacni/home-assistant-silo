# Changelog

All notable changes to SiloHA are listed here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

Version 0.1.0, the first version. It needs Home Assistant 2026.6.0 or newer and a Silo server
with version 2 of the native API. Entity names and actions can still change before the release.

### Added

**Setup**

- Connect a Silo server in the interface with its address and an API key. SiloHA finds out what
  the key can do and creates only the entities it can serve.
- Use two keys together, because no single key covers everything. SiloHA can create the second
  one for live updates, also when you reconfigure it later, and deletes it again when it is no
  longer used: when you remove the integration, replace the key or do not finish the setup.
- Choose the profile whose library SiloHA uses.
- Renew the keys when Silo refuses one, and change the address or the keys at any time.
- Options for the update interval, for the entities of profiles and playback devices, for the
  profiles whose library dashboards may show, and for the address that opens Silo in a browser.
- Texts in English and Slovenian.

**Who is watching**

- See what each profile watches and what plays on each device, as media players with title,
  artwork, position and stream details.
- See how many streams are active, converted or remote, and their total bitrate.
- Start automations when playback starts, pauses, resumes or stops, with `siloha_event` or an
  event entity.
- Get changes at once over a live connection, and by asking at intervals without one.

**Control and messages**

- Pause, resume and stop playback, and end a session for good with a reason.
- Write a message to one device, one profile or all screens that are playing, with Home
  Assistant's `notify.send_message` or with `siloha.send_message`, which can tell you whether
  the message arrived and, with `error_code`, why it did not.
- See on each media player whether a message would arrive, with the attribute
  `can_show_messages`.

**On the dashboard**

- Two dashboard cards that are installed with the integration: "Silo: now playing" for one
  profile or device, with controls, stream details, a message box and the power and volume
  of another entity, and "Silo: who is watching" for everyone at once.

**The library**

- See the number of movies, series and episodes, the latest arrivals, and the storage they use.
- Start automations when movies and episodes are added and when items are removed. Large
  changes come as one event. Events name only what the chosen profile can see.
- Scan all libraries, one library or all of one type, and refresh their metadata.
- Search the library, read the details of an item, mark it as watched and make it a favorite,
  as any profile of the key's account. With two keys of one account, the one that may write is
  used.

**The server**

- See CPU, memory, disk and network use, errors and warnings, the last start, a pending restart,
  the version, the number of users and the state of media requests.
- Download diagnostics for a bug report without keys, addresses, names or titles.

[Unreleased]: https://github.com/vednolacni/SiloHA/commits/main
