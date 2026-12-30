/** A pretended home: media players that play, pause, stop and tick. */

const PAUSE = 1;
const VOLUME_SET = 4;
const VOLUME_MUTE = 8;
const STOP = 4096;
const PLAY = 16384;
const PLAY_MEDIA = 512;
const BROWSE_MEDIA = 131072;
export const FULL_CONTROL = PAUSE | PLAY | STOP;

export const wait = (time) => new Promise((resolve) => setTimeout(resolve, time));

/** Invented posters, drawn here so that the page needs no picture files. */
function poster(background, shapes) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 450" preserveAspectRatio="xMidYMid slice"><rect width="300" height="450" fill="${background}"/>${shapes}</svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

export const POSTERS = {
  dark: poster(
    "#10243a",
    '<path d="M0 150Q80 60 160 140T300 90V210Q200 260 120 200T0 260Z" fill="#2f8f83"/><path d="M0 210Q90 150 170 210T300 170V230Q220 290 130 240T0 300Z" fill="#7cc6a4" opacity=".7"/><path d="M0 330L70 270 120 320 190 240 300 340V450H0Z" fill="#070f19"/><circle cx="230" cy="60" r="16" fill="#f3ead2"/>',
  ),
  // Nearly white all over, which is the hard case for text on a poster.
  bright: poster(
    "#fbf8f1",
    '<circle cx="150" cy="170" r="88" fill="#f2b632"/><rect y="250" width="300" height="200" fill="#ffffff"/><path d="M40 250h220l-30 42H70z" fill="#c8482e"/><path d="M148 110h6v140h-6z" fill="#5b4636"/><path d="M160 120l60 110h-60z" fill="#fff"/>',
  ),
  red: poster(
    "#7c1f2c",
    '<path d="M60 450V150l90-80 90 80v300z" fill="#b8404a"/><path d="M100 450V210l50-44 50 44v240z" fill="#f0c9a0"/><path d="M130 450V300h40v150z" fill="#3a0d16"/>',
  ),
  green: poster(
    "#dfe5d3",
    '<path d="M0 300Q150 180 300 300V450H0Z" fill="#5d7f4b"/><path d="M0 360Q150 280 300 360V450H0Z" fill="#33512c"/><circle cx="90" cy="110" r="40" fill="#e08a4f"/>',
  ),
};

export const MOVIE = {
  media_title: "Northern Lights",
  media_content_type: "movie",
  media_duration: 7260,
  picture: POSTERS.dark,
};
export const EPISODE = {
  media_title: "Low Tide",
  media_series_title: "The Harbour",
  media_season: "1",
  media_episode: "2",
  media_content_type: "tvshow",
  media_duration: 3120,
  picture: POSTERS.bright,
};
export const LONG_EPISODE = {
  ...EPISODE,
  media_title: "The One in Which Nobody Can Agree Who Left the Lighthouse Door Open All Winter",
  media_series_title: "The Extraordinarily Long Chronicles of the Lighthouse Keeper's Daughters",
  media_season: "12",
  media_episode: "104",
  picture: POSTERS.red,
};
export const TECHNICAL = {
  play_method: "transcode",
  resolution: "2160p",
  transcode_resolution: "1080p",
  video_codec: "hevc",
  transcode_video_codec: "h264",
  audio_codec: "eac3",
  audio_channels: 6,
  bitrate_kbps: 8200,
  stream_location: "remote",
};

const ago = (seconds) => new Date(Date.now() - seconds * 1000).toISOString();

export class Home {
  /**
   * `answer` decides what `ha_silo.send_message` returns: shown, partly,
   * unconfirmed, no_session, failed, unknown (a reason the card has no text
   * for), refused or waiting.
   */
  constructor({ language = "en", answer = "shown", library, log = () => {} } = {}) {
    this.answer = answer;
    this.log = log;
    this._listeners = new Set();
    this.hass = {
      language,
      locale: { language, number_format: "language" },
      states: {},
      entities: {},
      devices: { server: { id: "server", name: "Silo", entry_type: "service" } },
      // Pictures of the library come from the pretended backend.
      hassUrl: (path) => library?.picture(path) ?? new URL(path, location.href).href,
      connection: library,
      callService: (...call) => this._callService(...call),
      loadBackendTranslation: async () => (key, values) =>
        key.endsWith("start_not_confirmed.message")
          ? {
              en: `The TV was told to play the title, but Silo saw nothing start there within ${values.seconds} seconds.`,
              sl: `Televizor je dobil ukaz za predvajanje, vendar Silo v ${values.seconds} sekundah tam ni zaznal predvajanja.`,
            }[language]
          : "",
    };
  }

  subscribe(listener) {
    this._listeners.add(listener);
    listener(this.hass);
  }

  set(entityId, state, attributes) {
    const now = new Date().toISOString();
    const known = this.hass.states[entityId];
    const stateObj = {
      entity_id: entityId,
      state,
      attributes,
      last_changed: known?.state === state ? known.last_changed : now,
      last_updated: now,
    };
    this.hass = { ...this.hass, states: { ...this.hass.states, [entityId]: stateObj } };
    for (const listener of this._listeners) listener(this.hass);
  }

  _register(entityId, device, name, translationKey) {
    const deviceId = device ? `device_${entityId}` : "server";
    this.hass.entities = {
      ...this.hass.entities,
      [entityId]: {
        entity_id: entityId,
        platform: "ha_silo",
        device_id: deviceId,
        name,
        ...(translationKey && { translation_key: translationKey }),
      },
    };
    if (device) {
      this.hass.devices = { ...this.hass.devices, [deviceId]: { id: deviceId, entry_type: null } };
    }
  }

  /** Add a player with the attributes that ha-silo's media_player.py gives it. */
  addPlayer(id, state, media = {}, session = {}, { device = true, name, control = FULL_CONTROL, paired = false } = {}) {
    const entityId = `media_player.ha_silo_${id}`;
    const friendly = name ?? session.device ?? "Living room TV";
    this._register(entityId, device, device ? undefined : friendly);
    // What a device can do that is paired with the entity of the same TV.
    const starts = paired ? PLAY_MEDIA | BROWSE_MEDIA : 0;
    const base = { device_class: "tv", friendly_name: device ? `${friendly} (Silo)` : friendly };
    if (state !== "playing" && state !== "paused") {
      this.set(entityId, state, { ...base, supported_features: starts });
      return entityId;
    }
    const { picture, at = 0.38, ...item } = media;
    this.set(entityId, state, {
      ...base,
      ...item,
      ...(item.media_duration && { media_position: Math.floor(item.media_duration * at) }),
      ...(item.media_duration && { media_position_updated_at: ago(20) }),
      ...(picture && { entity_picture: picture }),
      app_name: "Silo for Android TV",
      session_id: `session-${id}`,
      user: "family",
      profile: "Ana",
      device: friendly,
      client: "Silo for Android TV 1.4.0 (1400)",
      session_count: 1,
      ...session,
      supported_features: control | starts,
    });
    return entityId;
  }

  /** The event entity that stands for the library. It is there with every key. */
  addLibrary(state = "unknown") {
    const entityId = "event.ha_silo_library";
    this._register(entityId, false, "Library", "library");
    this.set(entityId, state, { friendly_name: "Silo Library" });
    return entityId;
  }

  addTv(on = true) {
    this.set("switch.tv_plug", on ? "on" : "off", { friendly_name: "Living room TV" });
    this.set("media_player.receiver", "on", {
      friendly_name: "AV receiver",
      supported_features: VOLUME_SET | VOLUME_MUTE,
      volume_level: 0.42,
      is_volume_muted: false,
    });
  }

  async _callService(domain, service, data, target, notifyOnError, returnResponse) {
    this.log(`${domain}.${service}`, { ...data, ...target });
    const entityId = target.entity_id;
    if (domain === "script") {
      await wait(200);
      return { context: { id: "demo" } };
    }
    if (service === "send_message") return this._message(entityId, returnResponse);
    if (service === "play_media") {
      await wait(this.answer === "waiting" ? 60000 : 1200);
      if (this.answer !== "refused") return { context: { id: "demo" } };
      throw {
        translation_domain: "ha_silo",
        translation_key: "start_not_confirmed",
        translation_placeholders: { seconds: "20" },
      };
    }
    await wait(700);
    const { state, attributes } = this.hass.states[entityId];
    const position = () => {
      const run = state === "playing" ? (Date.now() - Date.parse(attributes.media_position_updated_at)) / 1000 : 0;
      return {
        media_position: Math.floor(attributes.media_position + run),
        media_position_updated_at: ago(0),
      };
    };
    const change = {
      media_pause: () => ["paused", { ...attributes, ...position() }],
      media_play: () => ["playing", { ...attributes, ...position() }],
      media_stop: () => [
        "idle",
        {
          friendly_name: attributes.friendly_name,
          device_class: attributes.device_class,
          supported_features: 0,
        },
      ],
      turn_on: () => ["on", attributes],
      turn_off: () => ["off", attributes],
      volume_set: () => [state, { ...attributes, volume_level: data.volume_level }],
      volume_mute: () => [state, { ...attributes, is_volume_muted: data.is_volume_muted }],
      volume_up: () => [state, { ...attributes, volume_level: Math.min(1, attributes.volume_level + 0.05) }],
      volume_down: () => [state, { ...attributes, volume_level: Math.max(0, attributes.volume_level - 0.05) }],
    }[service];
    this.set(entityId, ...change());
    return { context: { id: "demo" } };
  }

  async _message(entityId, returnResponse) {
    if (this.answer === "waiting") return new Promise(() => {});
    await wait(300);
    if (this.answer === "refused") {
      this.log("Home Assistant shows a toast", "the reason, translated");
      throw new Error("refused");
    }
    const result = {
      shown: { status: "sent", sessions: 1, accepted: 1, acknowledged: 1 },
      partly: { status: "sent", sessions: 3, accepted: 3, acknowledged: 2 },
      unconfirmed: { status: "sent", sessions: 1, accepted: 1, acknowledged: 0 },
      no_session: { status: "no_session", sessions: 0, accepted: 0, acknowledged: 0 },
      failed: {
        status: "failed",
        sessions: 1,
        accepted: 0,
        acknowledged: 0,
        error: "The player has no live connection to the server.",
        error_code: "no_live_control",
      },
      unknown: {
        status: "failed",
        sessions: 1,
        accepted: 0,
        acknowledged: 0,
        error: "The server is closed for the holidays.",
        error_code: "holidays",
      },
    }[this.answer];
    return { context: { id: "demo" }, ...(returnResponse && { response: { [entityId]: result } }) };
  }
}
