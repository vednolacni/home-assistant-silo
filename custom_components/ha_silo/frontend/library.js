/**
 * What the library card makes of its options and of the titles it is sent.
 * Pure functions without access to the page, so that Node can test them.
 */

import {
  channelName,
  episodeNumber,
  FEATURE,
  finite,
  formatDuration,
  formatNumber,
  hasFeature,
  isActive,
  isAvailable,
  isHaSiloLibrary,
  isHaSiloProfile,
  isLibraryEntity,
  isMediaPlayer,
  playerKind,
  withDefaults,
} from "./shared.js";

export const MAX_LIMIT = 100;
export const MAX_QUERY_LENGTH = 200;
/** Longest id or name of a profile that ha-silo takes. */
const MAX_PROFILE_LENGTH = 200;

/* ---------- Options ---------- */

export const LIBRARY_DEFAULTS = {
  source: "recently_added",
  layout: "carousel",
  filter: "all",
  sort: "added",
  order: "default",
  limit: 12,
  show_title: true,
  show_year: true,
  show_progress: true,
  show_watched: true,
  show_rating: false,
  show_runtime: false,
  show_genres: false,
  show_now_playing: true,
  show_search: false,
  hide_spoilers: false,
  new_badge_days: 3,
  tap_action: "details",
  empty: "message",
};

export const LIBRARY_CHOICES = {
  source: ["recently_added", "continue_watching", "next_up", "trending", "favorites", "library"],
  layout: ["carousel", "grid", "list", "featured"],
  filter: ["all", "unwatched", "watched"],
  sort: ["added", "title", "year", "rating", "release"],
  order: ["default", "ascending", "descending"],
  tap_action: ["details", "open", "script", "none"],
  empty: ["message", "hide"],
};

export const MEDIA_TYPES = ["movie", "series", "episode"];

const between = (value, low, high) => Math.min(high, Math.max(low, value));

/**
 * The profile, by its id or name, or undefined for the one in the options of ha-silo.
 *
 * Only the library entity leaves a choice. A player says by itself whose it is.
 */
export function chosenProfile({ entity, profile }) {
  if (!isLibraryEntity(entity)) return undefined;
  const written = profile ?? "";
  const wanted = String(written).trim();
  if (typeof written === "object" || wanted.length > MAX_PROFILE_LENGTH) {
    throw new Error('Option "profile" must be the name or the id of a profile');
  }
  return wanted || undefined;
}

/** Check the options of the library card and fill in the defaults. */
export function libraryConfig(config) {
  const merged = withDefaults(config, LIBRARY_DEFAULTS, LIBRARY_CHOICES);
  // Empty while none is chosen yet, as in the card picker.
  if (config.entity && !isMediaPlayer(config.entity) && !isLibraryEntity(config.entity)) {
    throw new Error('Option "entity" must be the library entity of ha-silo or a media player');
  }
  merged.profile = chosenProfile(merged);
  if (merged.script && !(typeof merged.script === "string" && merged.script.startsWith("script."))) {
    throw new Error('Option "script" must be a script');
  }
  if (!merged.media_type || merged.media_type === "all") merged.media_type = undefined;
  else if (!MEDIA_TYPES.includes(merged.media_type)) {
    throw new Error(`Option "media_type" must be one of: ${MEDIA_TYPES.join(", ")}`);
  }
  merged.library =
    merged.library === undefined || merged.library === "" || merged.library === "all"
      ? undefined
      : String(merged.library);
  const limit = Math.floor(Number(merged.limit));
  merged.limit = limit >= 1 ? Math.min(limit, MAX_LIMIT) : LIBRARY_DEFAULTS.limit;
  const columns = Math.floor(Number(merged.columns));
  merged.columns = columns >= 1 ? Math.min(columns, 20) : undefined;
  const days = Number(merged.new_badge_days);
  merged.new_badge_days = Number.isFinite(days) ? Math.max(0, days) : LIBRARY_DEFAULTS.new_badge_days;
  return merged;
}

/** What a tap on a title does. Without a script there is none to start. */
export const tapAction = ({ tap_action: action, script }) =>
  action === "script" && !script ? "details" : action;

/** What to ask the server for, apart from the page. */
export function itemsRequest(config, query = "") {
  const request = { entity_id: config.entity, source: query ? "search" : config.source };
  if (config.profile) request.profile = config.profile;
  if (query) request.query = query.slice(0, MAX_QUERY_LENGTH);
  if (config.library) request.library_id = config.library;
  if (config.media_type) request.media_type = config.media_type;
  if (request.source === "library") {
    request.filter = config.filter;
    request.sort = config.sort;
    // By default the server decides: titles from A to Z, all else from the top.
    if (config.order !== "default") request.descending = config.order === "descending";
  }
  return request;
}

/** The text for a shelf without titles. */
export function emptyText({ source, library, media_type: kind }) {
  if (source === "trending") {
    // Two choices that always leave this shelf empty: a series trends as a whole,
    // and Silo has the row on its home page, not on the pages of its libraries.
    if (kind === "episode") return "library_empty_trending_episode";
    if (library) return "library_empty_trending_library";
  }
  return `library_empty_${source}`;
}

/** Width to ask pictures in. In steps, so that similar cards ask the same. */
export const imageWidth = (cssPixels, pixelRatio) =>
  between(Math.ceil((cssPixels * (pixelRatio || 1)) / 100) * 100, 100, 2000);

/* ---------- Reading answers ---------- */

const text = (value) => (typeof value === "string" && value.trim() ? value : undefined);
const id = (value) => (typeof value === "number" ? String(value) : text(value));
const number = (value) =>
  typeof value === "number" || typeof value === "string" ? (finite(value) ?? undefined) : undefined;
const flag = (value) => (typeof value === "boolean" ? value : undefined);
const list = (value) => (Array.isArray(value) ? value : []);
const texts = (value) => list(value).filter((entry) => text(entry));
const object = (value) => (value && typeof value === "object" ? value : {});
/** Those of a list that have an id, and a name to show for each. */
const named = (value) =>
  list(value)
    .filter((entry) => id(entry?.id))
    .map((entry) => ({ ...entry, id: id(entry.id), name: text(entry.name) ?? id(entry.id) }));

/** A path on Home Assistant. Anything that leads elsewhere is no picture. */
const path = (value) => (/^\/(?![/\\])/.test(text(value) ?? "") ? value : undefined);

/**
 * A title as the card uses it, or null when it cannot be told apart.
 *
 * Every field is optional but the id. One of an unexpected type counts as
 * missing, so that a single odd title cannot break the shelf.
 */
export function readItem(raw) {
  const contentId = id(raw?.content_id);
  if (!contentId) return null;
  const progress = object(raw.progress);
  const position = number(progress.position);
  const duration = number(progress.duration);
  const quality = object(raw.quality);
  const images = object(raw.images);
  return {
    content_id: contentId,
    media_type: text(raw.media_type),
    title: text(raw.title),
    year: number(raw.year),
    series_id: id(raw.series_id),
    series_title: text(raw.series_title),
    season_number: number(raw.season_number),
    episode_number: number(raw.episode_number),
    episode_labels: text(raw.episode_labels),
    air_date: text(raw.air_date),
    added_at: text(raw.added_at),
    runtime: number(raw.runtime),
    genres: texts(raw.genres),
    content_rating: text(raw.content_rating),
    rating_tmdb: number(raw.rating_tmdb),
    rating_imdb: number(raw.rating_imdb),
    overview: text(raw.overview),
    tagline: text(raw.tagline),
    progress: position > 0 && duration > 0 ? { position, duration } : undefined,
    watched: flag(raw.watched),
    favorite: flag(raw.favorite),
    unwatched_count: number(raw.unwatched_count),
    next_up: flag(raw.next_up),
    spoiler: raw.spoiler === true,
    quality: {
      resolution: id(quality.resolution),
      hdr: id(quality.hdr),
      audio: id(quality.audio),
      audio_channels: id(quality.audio_channels),
    },
    images: { poster: path(images.poster), backdrop: path(images.backdrop) },
    open_url: webAddress(raw.open_url),
    trailer_url: webAddress(raw.trailer_url, ["https:"]),
    cast: list(raw.cast)
      .filter((person) => text(person?.name))
      .map((person) => ({ name: person.name, role: text(person.role) })),
    studios: texts(raw.studios),
    versions: texts(raw.versions),
  };
}

const readItems = (value) => list(value).map(readItem).filter(Boolean);

/** Answer of `ha_silo/library/items`. */
export function readPage(answer) {
  return {
    items: readItems(answer?.items),
    cursor: text(answer?.next_cursor) ?? null,
    // A number that is only an estimate is not worth showing.
    total: answer?.total_exact === true ? (number(answer.total) ?? null) : null,
  };
}

/** Answer of `ha_silo/library/item`: the title and, for a series, its seasons. */
export function readDetails(answer) {
  const seasons = list(answer?.seasons ?? answer?.item?.seasons)
    .map((season) => ({
      season_number: number(season?.season_number),
      title: text(season?.title),
      episode_count: number(season?.episode_count),
      watched_count: number(season?.watched_count),
    }))
    .filter((season) => season.season_number !== undefined);
  return { item: readItem(answer?.item), seasons };
}

/** Answer of `ha_silo/library/episodes`. */
export const readEpisodes = (answer) => readItems(answer?.items);

/** Answer of `ha_silo/library/overview`. */
export function readOverview(answer) {
  return {
    profile: text(answer?.profile?.name),
    canWrite: answer?.can_write === true,
    libraries: named(answer?.libraries).map(({ id, name }) => ({ id, name })),
  };
}

/** Answer of `ha_silo/library/profiles`. */
export const readProfiles = (answer) =>
  named(answer?.profiles).map((entry) => ({
    id: entry.id,
    name: entry.name,
    isDefault: entry.default === true,
  }));

/** The titles of a further page behind the known ones, none of them twice. */
export function appendItems(known, more) {
  const seen = new Set(known.map((item) => item.content_id));
  return [
    ...known,
    ...more.filter((item) => !seen.has(item.content_id) && seen.add(item.content_id)),
  ];
}

/** An address that may be opened, or undefined. Links are foreign text too. */
export function webAddress(value, protocols = ["http:", "https:"]) {
  if (!text(value)) return undefined;
  try {
    const url = new URL(value);
    return protocols.includes(url.protocol) ? url.href : undefined;
  } catch {
    return undefined;
  }
}

/** The kind of a failure, from whatever Home Assistant's connection throws. */
export function errorCode(error) {
  const reason = error?.error?.code ?? error?.code ?? error;
  // The connection reports its own failures as numbers. 3 is a lost connection.
  if (reason === 3) return "connection_lost";
  return typeof reason === "string" && /^\w+$/.test(reason) ? reason : "unknown_error";
}

const ERROR_TEXTS = {
  // The first is said by ha-silo of the entity or the profile, the second by Silo
  // of the library that is chosen.
  not_found: "library_error_not_found",
  not_in_silo: "library_error_not_in_silo",
  unauthorized: "library_error_unauthorized",
  not_supported: "library_error_not_supported",
  invalid_format: "library_error_invalid_format",
  unknown_command: "library_error_unknown_command",
  connection_lost: "library_error_connection_lost",
};

/** Why nothing is shown, in the user's language and never in the server's words. */
export const errorText = (code, t) => t(ERROR_TEXTS[code] ?? "library_error_unknown");

/** The same in the details, where it is the title that Silo does not have. */
export const detailsErrorText = (code, t) =>
  code === "not_in_silo" ? t("details_error_not_in_silo") : errorText(code, t);

/** Trying again on the spot only helps against some failures. */
export const canRetry = (code) =>
  !["unauthorized", "not_supported", "invalid_format", "not_in_silo"].includes(code);

/* ---------- What a title says ---------- */

function formatDate(value, language) {
  const day = /^\d{4}-\d{2}-\d{2}/.exec(value ?? "")?.[0];
  const time = Date.parse(day);
  if (!day || Number.isNaN(time)) return undefined;
  return new Intl.DateTimeFormat(language, { dateStyle: "medium", timeZone: "UTC" }).format(time);
}

/** "S01E02", or the date for a series that numbers its episodes only to sort them. */
export function episodeLabel(item, language) {
  if (item.episode_labels === "air_date") {
    const date = formatDate(item.air_date, language);
    if (date) return date;
  }
  return episodeNumber(item.season_number, item.episode_number);
}

/** Title and second line: the series and its episode, or the title and its year. */
export function itemLines(item, t, { year = true } = {}) {
  if (item.series_title && item.media_type !== "series") {
    const episode = item.title !== item.series_title ? item.title : undefined;
    return {
      title: item.series_title,
      subtitle: [episodeLabel(item, t.language), episode].filter(Boolean).join(" · ") || null,
    };
  }
  return {
    title: item.title ?? t("unknown_title"),
    subtitle: year && item.year ? String(item.year) : null,
  };
}

export function ratingText(item, locale) {
  const rating = item.rating_tmdb || item.rating_imdb;
  if (!rating) return undefined;
  return `★ ${formatNumber(rating, locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
}

export const runtimeText = (item, t) =>
  item.runtime > 0 ? formatDuration(item.runtime * 60, t.language) : undefined;

/** Rating, runtime and genres, as far as the options want them. */
export function factsLine(item, config, t, locale) {
  return [
    config.show_rating && ratingText(item, locale),
    config.show_runtime && runtimeText(item, t),
    config.show_genres && item.genres.slice(0, 2).join(", "),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Resolution, dynamic range and sound of the file. */
export function qualityBadges({ quality }, t) {
  const channels = /^\d+$/.test(quality.audio_channels ?? "")
    ? channelName(Number(quality.audio_channels), t)
    : quality.audio_channels;
  return [
    quality.resolution,
    quality.hdr,
    [quality.audio, channels].filter(Boolean).join(" "),
  ].filter(Boolean);
}

/**
 * How much of a started title was watched, from 0 to 1, or null.
 *
 * A watched title has a position too while somebody watches it again.
 */
export function watchedFraction(item) {
  if (!item.progress) return null;
  return between(item.progress.position / item.progress.duration, 0, 1);
}

/**
 * A title after somebody set a mark. With the watched mark its position goes,
 * whichever way it changed: only the next reading tells what Silo made of it.
 */
export const withMark = (item, change) => ({
  ...item,
  ...change,
  ...("watched" in change && { progress: null }),
});

/** Whether a title came within the last `days` and still waits to be watched. */
export function isNew(item, days, now) {
  if (!(days > 0) || item.watched) return false;
  const added = Date.parse(item.added_at);
  return !Number.isNaN(added) && now - added < days * 86400000;
}

const isUnwatchedEpisode = (item) => item.media_type === "episode" && item.watched !== true;

/**
 * Whether the backdrop of a title gives away what somebody has yet to see.
 *
 * The poster never does: ha-silo promises that it is no frame of the episode.
 */
export const hidesBackdrop = (item, hide) => Boolean(hide) && item.spoiler && item.watched !== true;

/** Whether its description does. */
export const hidesOverview = (item, hide) => Boolean(hide) && isUnwatchedEpisode(item);

/* ---------- What is being watched ---------- */

/** All players of ha-silo. Their list only changes with the registries. */
export function haSiloPlayers(hass) {
  return Object.entries(hass?.entities ?? {})
    .filter(([entityId, entry]) => playerKind(hass, { ...entry, entity_id: entityId }))
    .map(([entityId]) => entityId);
}

/** For every title and series that somebody is watching now: who, each once. */
export function watchedNow(hass, players) {
  const watching = { titles: new Map(), series: new Map() };
  const note = (known, key, name) => {
    if (!key) return;
    const names = known.get(String(key)) ?? [];
    if (name && !names.includes(name)) names.push(name);
    known.set(String(key), names);
  };
  for (const entityId of players) {
    const stateObj = hass.states[entityId];
    if (!isActive(stateObj)) continue;
    const { attributes } = stateObj;
    const name = attributes.profile || attributes.user || attributes.device || "";
    note(watching.titles, attributes.media_content_id, name);
    // Silo names the series of an episode that plays, but not its id.
    note(watching.series, attributes.media_series_title, name);
  }
  return watching;
}

/** Who is watching a title now, or an episode of it. Undefined when nobody is. */
export const watchersOf = (item, watching) =>
  watching?.titles.get(item.content_id) ??
  (item.media_type === "series" ? watching?.series.get(item.title) : undefined);

/**
 * The entities that a card can show the library of: those of the libraries
 * themselves, then the players of profiles. Hidden ones stay out.
 */
export function libraryEntities(hass) {
  const shown = Object.keys(hass?.entities ?? {}).filter(
    (entityId) => !hass.entities[entityId].hidden,
  );
  return [
    ...shown.filter((entityId) => isHaSiloLibrary(hass, entityId)),
    ...shown.filter((entityId) => isHaSiloProfile(hass, entityId)),
  ];
}

/** The one to show in a new card. */
export const suggestLibrary = (hass) =>
  libraryEntities(hass).find((entityId) => hass.states?.[entityId]) ?? "";

/* ---------- Playing on a TV ---------- */

const PLAYABLE = ["movie", "series", "episode"];

/** What a TV can be sent as an id. ``launch.py`` refuses every other one. */
const CONTENT_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

/**
 * The players that can start a title: id and name, sorted by name.
 *
 * ha-silo gives this ability only to a device that somebody paired with the
 * entity that controls the same TV.
 */
export function playTargets(hass, item, language) {
  if (!PLAYABLE.includes(item.media_type) || !CONTENT_ID.test(item.content_id)) return [];
  return haSiloPlayers(hass)
    .filter((entityId) => {
      const stateObj = hass.states?.[entityId];
      const { hidden } = hass.entities[entityId];
      return !hidden && isAvailable(stateObj) && hasFeature(stateObj, FEATURE.PLAY_MEDIA);
    })
    .map((entityId) => {
      const name = hass.states[entityId].attributes.friendly_name || entityId;
      // ha-silo's devices bear this mark, to tell them from others of the same TV.
      return { entityId, name: name.replace(/ \(Silo\)$/, "") };
    })
    .sort((a, b) => a.name.localeCompare(b.name, language, { numeric: true }));
}

/* ---------- Scripts ---------- */

/**
 * What a script is told about a title: plain values, and no picture links. The
 * player and the profile are those in the options of the card, as far as it names
 * them. The entity of the library is not a player.
 */
export function scriptVariables(item, { entity, profile }) {
  const keys = [
    "content_id",
    "media_type",
    "title",
    "year",
    "series_id",
    "series_title",
    "season_number",
    "episode_number",
    "air_date",
    "runtime",
    "genres",
    "content_rating",
    "overview",
    "watched",
    "favorite",
    "open_url",
  ];
  const known = keys.filter((key) => item[key] !== undefined && item[key]?.length !== 0);
  return {
    ...(isMediaPlayer(entity) && { player: entity }),
    ...(profile && { profile }),
    ...Object.fromEntries(known.map((key) => [key, item[key]])),
  };
}
