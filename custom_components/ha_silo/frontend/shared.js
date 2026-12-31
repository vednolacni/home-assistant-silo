/**
 * What the cards make of Home Assistant's states. Pure functions without
 * access to the page, so that Node can test them.
 */

export const NOW_CARD = "ha-silo-now-playing-card";
export const WHO_CARD = "ha-silo-who-is-watching-card";
export const LIBRARY_CARD = "ha-silo-library-card";
export const STREAM_DETAILS = "ha-silo-stream-details";

/** Bits of `supported_features` of a media player. */
export const FEATURE = {
  PAUSE: 1,
  VOLUME_SET: 4,
  VOLUME_MUTE: 8,
  PLAY_MEDIA: 512,
  VOLUME_STEP: 1024,
  STOP: 4096,
  PLAY: 16384,
};

/** Longest message Silo takes. */
export const MAX_MESSAGE_LENGTH = 2048;

const PLATFORM = "ha_silo";

export const isActive = (stateObj) =>
  stateObj?.state === "playing" || stateObj?.state === "paused";

/* ---------- Options ---------- */

export const NOW_DEFAULTS = {
  layout: "horizontal",
  show_poster: true,
  show_progress: true,
  show_controls: true,
  show_user: true,
  show_device: true,
  show_technical: false,
  show_message: false,
  idle: "compact",
};

export const WHO_DEFAULTS = {
  players: "auto",
  show_poster: true,
  show_progress: true,
  show_technical: false,
  show_controls: false,
  empty: "message",
};

const CHOICES = {
  layout: ["horizontal", "cover"],
  idle: ["compact", "hide"],
  players: ["auto", "devices", "profiles"],
  empty: ["message", "hide"],
};

export function withDefaults(config, defaults, choices = CHOICES) {
  if (!config || typeof config !== "object") throw new Error("Invalid configuration");
  const merged = { ...defaults };
  for (const [key, value] of Object.entries(config)) {
    // The editor leaves null or undefined behind for a field that was cleared.
    if (value !== undefined && value !== null) merged[key] = value;
  }
  for (const [key, allowed] of Object.entries(choices)) {
    if (key in defaults && !allowed.includes(merged[key])) {
      throw new Error(`Option "${key}" must be one of: ${allowed.join(", ")}`);
    }
  }
  return merged;
}

export const isMediaPlayer = (entityId) =>
  typeof entityId === "string" && entityId.startsWith("media_player.");

/** Whether an entity can be the one that stands for the library of a server. */
export const isLibraryEntity = (entityId) =>
  typeof entityId === "string" && entityId.startsWith("event.");

/** Check the options of the now playing card and fill in the defaults. */
export function nowConfig(config) {
  const merged = withDefaults(config, NOW_DEFAULTS);
  // Empty while no player is chosen yet, as in the card picker.
  if (config.entity && !isMediaPlayer(config.entity)) {
    throw new Error('Option "entity" must be a media player');
  }
  if (merged.volume_entity && !isMediaPlayer(merged.volume_entity)) {
    throw new Error('Option "volume_entity" must be a media player');
  }
  return merged;
}

/** Check the options of the who is watching card and fill in the defaults. */
export function whoConfig(config) {
  const merged = withDefaults(config, WHO_DEFAULTS);
  const entities = merged.entities === undefined ? [] : [merged.entities].flat();
  merged.entities = [
    ...new Set(entities.map((item) => (typeof item === "string" ? item : item?.entity))),
  ];
  if (!merged.entities.every(isMediaPlayer)) {
    throw new Error('Option "entities" must be a list of media players');
  }
  const rows = Math.floor(Number(merged.max_rows));
  merged.max_rows = rows >= 1 ? rows : undefined;
  return merged;
}

/* ---------- Titles and people ---------- */

const pad = (number) => String(number).padStart(2, "0");

export function episodeNumber(season, episode) {
  const part = (letter, value) =>
    value === undefined || value === null || value === "" ? "" : `${letter}${pad(value)}`;
  return part("S", season) + part("E", episode);
}

/**
 * The two title lines: series, then "S01E02 · episode", or just the title.
 *
 * The state carries no release year, so a movie has one line.
 */
export function titleLines(attributes) {
  const { media_title: title, media_series_title: series } = attributes;
  if (!series) return { title: title || null, subtitle: null };
  const number = episodeNumber(attributes.media_season, attributes.media_episode);
  // ha-silo repeats the series where an episode has no title of its own.
  const episode = title && title !== series ? title : "";
  return { title: series, subtitle: [number, episode].filter(Boolean).join(" · ") || null };
}

const same = (a, b) => a.toLowerCase() === b.toLowerCase();

/** The profile, with the account in brackets when that has another name. */
export function personLabel({ profile, user }) {
  if (profile && user && !same(profile, user)) return `${profile} (${user})`;
  return profile || user || null;
}

/** The device, then the app on it. */
export function deviceLabel({ device, app_name: app, client }, withApp = true) {
  const name = app || client;
  if (!device) return name || null;
  return withApp && name && !same(name, device) ? `${device} · ${name}` : device;
}

/* ---------- Time ---------- */

/** Below this many milliseconds two clocks count as equal. */
const CLOCK_TOLERANCE = 2000;
/** Measurements to keep. Older ones may be from before a clock was set right. */
const CLOCK_SAMPLES = 8;

/**
 * How far this browser's clock runs ahead of the server's.
 *
 * Positions come with a time of the server. On a tablet whose clock is off, the
 * position would jump by the difference. The server's clock can be read from
 * states that were just written: one that arrives now carries the server's now.
 */
export class ClockOffset {
  constructor() {
    this._samples = [];
  }

  /** Milliseconds to subtract from the browser's time to get the server's. */
  get offset() {
    if (!this._samples.length) return 0;
    // A state is never early, only late: the smallest value is the best one.
    const best = Math.min(...this._samples);
    return Math.abs(best) < CLOCK_TOLERANCE ? 0 : best;
  }

  /**
   * Learn from the time of a state.
   *
   * `fresh` says that the state arrived just now. Any other state can be old,
   * so it only proves something when it comes from this browser's future.
   */
  observe(stamp, now, fresh) {
    const written = Date.parse(stamp);
    if (Number.isNaN(written)) return;
    const measured = now - written;
    if (fresh || measured < Math.min(0, ...this._samples)) {
      this._samples = [...this._samples, measured].slice(-CLOCK_SAMPLES);
    }
  }
}

export const finite = (value) =>
  value !== null && value !== "" && Number.isFinite(Number(value)) ? Number(value) : null;

/**
 * Position, duration, remaining time in seconds and progress from 0 to 1.
 *
 * `now` is the server's time in milliseconds. Unknown values are null; the
 * result is null when not even the position is known.
 */
export function playback(stateObj, now) {
  const attributes = stateObj?.attributes ?? {};
  let position = finite(attributes.media_position);
  if (position === null) return null;
  if (stateObj.state === "playing") {
    const measured = Date.parse(attributes.media_position_updated_at);
    if (!Number.isNaN(measured)) position += Math.max(0, now - measured) / 1000;
  }
  position = Math.max(0, position);
  const duration = finite(attributes.media_duration);
  if (!duration || duration < 0) {
    return { position, duration: null, remaining: null, fraction: null };
  }
  position = Math.min(position, duration);
  return {
    position,
    duration,
    remaining: duration - position,
    fraction: position / duration,
  };
}

const formatters = new Map();

export function formatNumber(value, locale, options) {
  const key = `${locale}|${JSON.stringify(options)}`;
  let formatter = formatters.get(key);
  if (!formatter) {
    formatter = new Intl.NumberFormat(locale, options);
    formatters.set(key, formatter);
  }
  return formatter.format(value);
}

/** 0:07, 12:34 or 1:02:03. */
export function formatClock(seconds, locale) {
  const whole = Math.floor(seconds);
  const number = (value, digits) =>
    formatNumber(value, locale, { minimumIntegerDigits: digits, useGrouping: false });
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor(whole / 60) % 60;
  const parts = hours ? [number(hours, 1), number(minutes, 2)] : [number(minutes, 1)];
  return [...parts, number(whole % 60, 2)].join(":");
}

/** 45 sec, 31 min or 1 hr 5 min. Minutes are rounded up, so none is promised too few. */
export function formatDuration(seconds, language) {
  const unit = (value, name) =>
    formatNumber(value, language, { style: "unit", unit: name, unitDisplay: "short" });
  if (seconds < 60) return unit(Math.floor(seconds), "second");
  const total = Math.ceil(seconds / 60);
  const hours = Math.floor(total / 60);
  const minutes = total % 60;
  if (!hours) return unit(minutes, "minute");
  return minutes ? `${unit(hours, "hour")} ${unit(minutes, "minute")}` : unit(hours, "hour");
}

/* ---------- Controls ---------- */

export const hasFeature = (stateObj, bit) =>
  (Number(stateObj?.attributes?.supported_features ?? 0) & bit) !== 0;

/** Which transport controls the player really has at this moment. */
export function transportControls(stateObj) {
  let toggle = null;
  if (stateObj?.state === "playing" && hasFeature(stateObj, FEATURE.PAUSE)) toggle = "pause";
  if (stateObj?.state === "paused" && hasFeature(stateObj, FEATURE.PLAY)) toggle = "resume";
  return { toggle, stop: isActive(stateObj) && hasFeature(stateObj, FEATURE.STOP) };
}

/** Which volume controls the chosen speaker has, and where it stands. */
export function volumeControls(stateObj) {
  const set = hasFeature(stateObj, FEATURE.VOLUME_SET);
  const level = finite(stateObj?.attributes?.volume_level ?? null);
  return {
    mute: hasFeature(stateObj, FEATURE.VOLUME_MUTE),
    // Without a level, as while the TV is off, a slider would show a made-up one.
    slider: set && level !== null,
    // Home Assistant steps a player that can only be set as well.
    step: set || hasFeature(stateObj, FEATURE.VOLUME_STEP),
    level: level === null ? 0 : Math.round(level * 100),
    muted: stateObj?.attributes?.is_volume_muted === true,
  };
}

export const isAvailable = (stateObj) =>
  Boolean(stateObj) && stateObj.state !== "unavailable" && stateObj.state !== "unknown";

/**
 * Whether the integration behind an entity runs. The state may still be unknown:
 * that of an event entity is, until its first event.
 */
export const isThere = (stateObj) => Boolean(stateObj) && stateObj.state !== "unavailable";

export const isOn = (stateObj) =>
  isAvailable(stateObj) && stateObj.state !== "off" && stateObj.state !== "standby";

/* ---------- Technical details ---------- */

const CODECS = {
  h264: "H.264",
  avc: "H.264",
  h265: "HEVC",
  hevc: "HEVC",
  mpeg2video: "MPEG-2",
  eac3: "E-AC-3",
  ac3: "AC-3",
  truehd: "TrueHD",
  opus: "Opus",
  vorbis: "Vorbis",
};

const codecName = (codec) => (codec ? CODECS[codec.toLowerCase()] ?? codec.toUpperCase() : "");

export function channelName(channels, t) {
  if (!channels) return "";
  if (channels === 1) return t("audio_mono");
  if (channels === 2) return t("audio_stereo");
  // The last channel of the usual layouts is the subwoofer.
  return channels >= 6 ? `${channels - 1}.1` : `${channels}.0`;
}

const change = (from, to) => (from && to && from !== to ? `${from} → ${to}` : from || to);

/** The classes that name a resolution, by the lines of a picture that fills the screen. */
const CLASSES = [4320, 2160, 1440, 1080, 720, 576, 540, 480, 360, 240];

/**
 * The resolution of the file and, where Silo makes the picture smaller, of the stream.
 *
 * A file is named by its class, a stream by its lines. A wide movie in 4K is "2160p"
 * and has 1606 lines. Converted at that size it is "1606p", and in Full HD "804p".
 * Both read like a loss that nobody has, so the class of the stream is shown.
 */
export function resolutionBadge(attributes) {
  const { resolution, transcode_resolution: target, video_height: height } = attributes;
  const [size, lines] = [resolution, target].map((name) => Number(/^(\d+)p$/i.exec(name)?.[1]));
  if (!size || !lines || !height) return change(resolution, target);
  // Silo sends an even number of lines, so one can be missing.
  if (lines >= height - 1) return resolution;
  // Silo calls a file "1080p" up to 1440 lines. "1080p → 1080p" would hide the loss.
  if (height > size * 1.02) return change(`${height}p`, target);
  if (CLASSES.includes(lines)) return change(resolution, target);
  const scaled = (size * lines) / height;
  const near = CLASSES.find((known) => Math.abs(known - scaled) < known / 50);
  return change(resolution, near ? `${near}p` : target);
}

/** The sound of the file and of the stream. A layout that both have is named once. */
function audioBadge(attributes, t) {
  const from = codecName(attributes.audio_codec);
  const to = codecName(attributes.transcode_audio_codec);
  if (!from && !to) return "";
  const source = channelName(attributes.audio_channels, t);
  const target = channelName(attributes.transcode_audio_channels, t);
  const words = (...parts) => parts.filter(Boolean).join(" ");
  if (!to || source === target || (from === to && !target)) return words(change(from, to), source);
  return change(words(from, source), words(to, target));
}

/** Short facts about the stream, the most telling first. */
export function technicalBadges(attributes, t, locale) {
  const known = (prefix, value) => {
    const key = `${prefix}_${value}`;
    const text = t(key);
    return text === key ? value : text;
  };
  const bitrate = finite(attributes.bitrate_kbps ?? null);
  return [
    attributes.play_method && known("method", attributes.play_method),
    resolutionBadge(attributes),
    change(codecName(attributes.video_codec), codecName(attributes.transcode_video_codec)),
    audioBadge(attributes, t),
    bitrate &&
      formatNumber(bitrate / 1000, locale, {
        style: "unit",
        unit: "megabit-per-second",
        maximumFractionDigits: bitrate < 10000 ? 1 : 0,
      }),
    attributes.stream_location && known("location", attributes.stream_location),
  ].filter(Boolean);
}

/** What else is worth knowing about a stream, as a label with one or more values. */
export function streamRows(attributes, t) {
  const reasons = Array.isArray(attributes.play_method_reasons)
    ? attributes.play_method_reasons.map((reason) => {
        const text = t(`reason_${reason}`);
        // A newer ha-silo can know more reasons than a page that is still open.
        return text === `reason_${reason}` ? null : text;
      })
    : [];
  return [
    [t("stream_reason"), reasons],
    [t("stream_device"), [attributes.device]],
    [t("stream_app"), [attributes.client || attributes.app_name]],
    [t("stream_user"), [personLabel(attributes)]],
  ]
    .map(([label, values]) => [label, values.filter(Boolean)])
    .filter(([, values]) => values.length);
}

/* ---------- Finding players ---------- */

/** "device", "profile", or null when the entity is not a player of ha-silo. */
export function playerKind(hass, entry) {
  if (entry?.platform !== PLATFORM || !isMediaPlayer(entry.entity_id)) return null;
  const device = hass.devices?.[entry.device_id];
  if (device) return device.entry_type === "service" ? "profile" : "device";
  // Only a device player goes without a name of its own.
  return entry.name ? "profile" : "device";
}

/** Players of ha-silo in the entity registry, by kind. Hidden ones stay out. */
function registeredPlayers(hass) {
  const found = { device: [], profile: [] };
  for (const [entityId, entry] of Object.entries(hass?.entities ?? {})) {
    const kind = entry?.hidden ? null : playerKind(hass, { entity_id: entityId, ...entry });
    if (kind) found[kind].push(entityId);
  }
  return found;
}

/** Ids of the players the who is watching card follows. */
export function findPlayers(hass, mode = "auto") {
  const { device, profile } = registeredPlayers(hass);
  if (mode === "devices") return device;
  if (mode === "profiles") return profile;
  // Devices first: `oneRowPerStream` keeps the first player of a stream.
  return [...device, ...profile];
}

/**
 * Leave out players that show a stream another one in the list shows already.
 *
 * A stream has a profile's player and, when Silo names the device, that of the
 * device as well. Players that do nothing stay, because they are no rows.
 */
export function oneRowPerStream(hass, entityIds) {
  const seen = new Set();
  return entityIds.filter((entityId) => {
    const stateObj = hass.states[entityId];
    const session = isActive(stateObj) ? stateObj.attributes.session_id : undefined;
    if (!session) return true;
    if (seen.has(session)) return false;
    seen.add(session);
    return true;
  });
}

const playerName = (stateObj) => stateObj.attributes.friendly_name || stateObj.entity_id;

/** States of the players that play or pause: playing ones first, then by name. */
export function activePlayers(hass, entityIds, language) {
  return entityIds
    .map((entityId) => hass.states[entityId])
    .filter(isActive)
    .sort(
      (a, b) =>
        Number(b.state === "playing") - Number(a.state === "playing") ||
        playerName(a).localeCompare(playerName(b), language, { numeric: true }) ||
        a.entity_id.localeCompare(b.entity_id),
    );
}

/** A player to show in a new card: one that plays, else any. */
export function suggestPlayer(hass) {
  const { device, profile } = registeredPlayers(hass);
  const all = [...device, ...profile].filter((entityId) => hass.states?.[entityId]);
  return (
    all.find((entityId) => hass.states[entityId].state === "playing") ??
    all.find((entityId) => isActive(hass.states[entityId])) ??
    all[0] ??
    ""
  );
}

const kindOf = (hass, entityId) =>
  playerKind(hass, { entity_id: entityId, ...hass?.entities?.[entityId] });

/** Whether an entity is a player of ha-silo. */
export const isHaSiloPlayer = (hass, entityId) => kindOf(hass, entityId) !== null;

/** Whether it is the player of a profile. No device has a library. */
export const isHaSiloProfile = (hass, entityId) => kindOf(hass, entityId) === "profile";

/** Whether it is the entity that stands for the library of a server. */
export function isHaSiloLibrary(hass, entityId) {
  const entry = hass?.entities?.[entityId];
  return (
    isLibraryEntity(entityId) && entry?.platform === PLATFORM && entry.translation_key === "library"
  );
}

/* ---------- Messages ---------- */

/** Reasons with a text of their own. Any other comes with Silo's English one. */
const MESSAGE_ERRORS = {
  no_live_control: "message_error_no_live_control",
  command_superseded: "message_error_command_superseded",
  session_gone: "message_error_session_gone",
  control_denied: "message_error_control_denied",
  command_failed: "message_error_command_failed",
};

/** False only when ha-silo says so. An older one says nothing. */
export const canShowMessages = (stateObj) =>
  !(isActive(stateObj) && stateObj.attributes.can_show_messages === false);

/**
 * What became of a message, from the answer of `ha_silo.send_message`.
 *
 * `tone` is success, neutral or error; `sent` says whether the text did its job
 * and can be cleared.
 */
export function messageOutcome(answer, entityId, t) {
  const result = answer?.response?.[entityId];
  if (result?.status === "no_session") {
    return { tone: "neutral", sent: false, text: t("message_no_session") };
  }
  if (result?.status === "failed") {
    const known = Object.hasOwn(MESSAGE_ERRORS, result.error_code ?? "");
    const error = known ? t(MESSAGE_ERRORS[result.error_code]) : result.error;
    const text = error ? t("message_failed_reason", { error }) : t("message_failed");
    return { tone: "error", sent: false, text };
  }
  const total = result?.sessions ?? 0;
  const shown = result?.acknowledged ?? 0;
  if (!shown) return { tone: "neutral", sent: true, text: t("message_unconfirmed") };
  if (shown < total) {
    return { tone: "neutral", sent: true, text: t("message_partly_shown", { shown, total }) };
  }
  return { tone: "success", sent: true, text: t("message_shown") };
}
