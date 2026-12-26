# SiloHA

A Home Assistant integration for [Silo](https://github.com/Silo-Server/silo-server),
the self-hosted media server.

> **Unofficial.** SiloHA is a community project. It is not affiliated with or
> endorsed by Silo Media L.L.C. "Silo" is a trademark of Silo Media L.L.C.

> **Early development.** Version 0.1 is not released yet. Entity names and
> actions can still change.

## What it does

SiloHA connects to a Silo server with an API key and keeps Home Assistant up to
date through the server's live event stream, with polling as the fallback.

- **Media players** for what is playing: one per profile, and one per playback
  device from the moment that device first plays something. They show the
  title, artwork and position. Pause, resume and stop work when the key may
  control sessions.
- **Sensors** for active, transcoding and remote streams, streaming bitrate,
  CPU and memory use, errors and warnings in the last 24 hours, media requests,
  and the size of the libraries.
- **Binary sensors** for the live connection and for a pending server restart.
- **Buttons** to scan all libraries or one library.
- **Events** for playback and library changes, as event entities and as
  `siloha_event` on the event bus, to trigger automations.
- **Actions** to send a message to a screen, end a session, scan a library,
  refresh metadata, mark a title watched, set a favorite, search the catalog
  and read one item.

Only the entities your API key can serve are created. A key that may not read
server health gets no health sensors, for example.

## Requirements

- Home Assistant 2026.6 or newer.
- A Silo server that offers the `/api/v2` API.
- An API key. An administrator creates one in Silo's web app at
  `/admin/api-keys`.

For monitoring and playback control, a key with these scopes is enough:
`admin:monitor:read`, `admin:sessions:control`, `catalog:read`, `watch:read`
and `watch:write`. If you give SiloHA an unscoped administrator key instead, it
can create that scoped key for you during setup and delete it again when you
remove the integration.

## Installation

SiloHA is not in the HACS default list. Add it as a custom repository:

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/vednolacni/SiloHA` with the type **Integration**.
3. Install **SiloHA** and restart Home Assistant.
4. Go to **Settings > Devices & services > Add integration** and pick
   **SiloHA**. Enter the server address and the API key.

## Development

The client, the models and the live event handling do not import Home
Assistant, so their tests run anywhere:

```bash
python -m pip install -r requirements_core.txt
pytest tests/core
```

The tests in `tests/ha` need Home Assistant itself and run in GitHub Actions:

```bash
python -m pip install -r requirements_test.txt
pytest tests/ha
```

## License

[MIT](LICENSE). SiloHA contains no Silo source code and none of Silo's brand
assets.
