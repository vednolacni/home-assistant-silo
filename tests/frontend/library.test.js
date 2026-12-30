import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import { onPressBeside } from "../../custom_components/ha_silo/frontend/dom.js";
import { TABLES, translator } from "../../custom_components/ha_silo/frontend/i18n.js";
import {
  appendItems,
  canRetry,
  detailsErrorText,
  emptyText,
  errorCode,
  errorText,
  factsLine,
  hidesOverview,
  hidesBackdrop,
  imageWidth,
  isNew,
  itemLines,
  itemsRequest,
  LIBRARY_CHOICES,
  libraryConfig,
  MEDIA_TYPES,
  qualityBadges,
  readDetails,
  readEpisodes,
  readItem,
  readOverview,
  readPage,
  readProfiles,
  scriptVariables,
  haSiloPlayers,
  playTargets,
  suggestLibrary,
  tapAction,
  watchedFraction,
  watchedNow,
  watchersOf,
  withMark,
  webAddress,
} from "../../custom_components/ha_silo/frontend/library.js";

const ENTITY = "media_player.ha_silo_ana";
/** Stands for the library itself, with every key and for every profile. */
const LIBRARY = "event.ha_silo_library";
const en = translator("en");
const sl = translator("sl");
const plain = (text) => text.replace(/[\u00a0\u202f]/g, " ");
const item = (fields) => readItem({ content_id: "1", ...fields });
const config = (fields) => libraryConfig({ entity: ENTITY, ...fields });

/* ---------- Options ---------- */

test("defaults and limits of the options", () => {
  const plainConfig = config();
  assert.equal(plainConfig.source, "recently_added");
  assert.equal(plainConfig.layout, "carousel");
  assert.equal(plainConfig.limit, 12);
  assert.equal(plainConfig.library, undefined);
  assert.equal(plainConfig.columns, undefined);
  assert.equal(plainConfig.order, "default");
  assert.equal(config({ order: null }).order, "default");
  assert.equal(config({ limit: 1000 }).limit, 100);
  assert.equal(config({ limit: 0 }).limit, 12);
  assert.equal(config({ limit: "8" }).limit, 8);
  assert.equal(config({ columns: "auto" }).columns, undefined);
  assert.equal(config({ columns: 4 }).columns, 4);
  assert.equal(config({ library: 7 }).library, "7");
  assert.equal(config({ library: "all" }).library, undefined);
  assert.equal(config({ media_type: "all" }).media_type, undefined);
  assert.equal(config({ new_badge_days: 0 }).new_badge_days, 0);
  assert.equal(config({ new_badge_days: null }).new_badge_days, 3);
  assert.doesNotThrow(() => libraryConfig({ entity: "" }));
});

test("options that make no sense are refused", () => {
  assert.throws(() => libraryConfig({ entity: "light.a" }), /entity/);
  // The search has a field of its own.
  assert.throws(() => config({ source: "search" }), /source/);
  assert.throws(() => config({ layout: "cover" }), /layout/);
  assert.throws(() => config({ media_type: "song" }), /media_type/);
  assert.throws(() => config({ script: "light.a" }), /script/);
  assert.throws(() => config({ tap_action: "play" }), /tap_action/);
  assert.throws(() => config({ order: true }), /order/);
  assert.throws(() => libraryConfig(undefined));
});

test("a profile is chosen next to the entity of the library only", () => {
  const profile = (value, entity = LIBRARY) => libraryConfig({ entity, profile: value }).profile;
  assert.equal(profile(undefined), undefined);
  assert.equal(profile(null), undefined);
  assert.equal(profile("  "), undefined);
  assert.equal(profile(" Ines "), "Ines");
  // A name in YAML can look like a number.
  assert.equal(profile(7), "7");
  assert.equal(profile("Ines", ENTITY), undefined);
  assert.throws(() => profile(["Ines"]), /profile/);
  // As long as ha-silo takes one.
  assert.equal(profile("a".repeat(200)).length, 200);
  assert.throws(() => profile("a".repeat(201)), /profile/);
});

test("a tap runs a script only when there is one", () => {
  assert.equal(tapAction(config({ tap_action: "script" })), "details");
  assert.equal(tapAction(config({ tap_action: "script", script: "script.a" })), "script");
  assert.equal(tapAction(config()), "details");
});

/* ---------- Requests ---------- */

test("what is asked for which options", () => {
  assert.deepEqual(itemsRequest(config()), { entity_id: ENTITY, source: "recently_added" });
  // Filter and order belong to the library alone.
  assert.deepEqual(itemsRequest(config({ source: "favorites", filter: "watched", sort: "title" })), {
    entity_id: ENTITY,
    source: "favorites",
  });
  assert.deepEqual(
    itemsRequest(
      config({ source: "library", library: 2, media_type: "movie", filter: "unwatched", sort: "title", order: "ascending" }),
    ),
    {
      entity_id: ENTITY,
      source: "library",
      library_id: "2",
      media_type: "movie",
      filter: "unwatched",
      sort: "title",
      descending: false,
    },
  );
});

test("a request names the profile, if the card does", () => {
  const request = (fields, query) =>
    itemsRequest(libraryConfig({ entity: LIBRARY, source: "trending", ...fields }), query);
  assert.deepEqual(request(), { entity_id: LIBRARY, source: "trending" });
  assert.deepEqual(request({ profile: "Ines", media_type: "movie", sort: "title" }), {
    entity_id: LIBRARY,
    profile: "Ines",
    source: "trending",
    media_type: "movie",
  });
  assert.deepEqual(request({ profile: "Ines" }, "tide"), {
    entity_id: LIBRARY,
    profile: "Ines",
    source: "search",
    query: "tide",
  });
});

test("a direction is sent only when somebody chose one", () => {
  const direction = (fields) => itemsRequest(config({ source: "library", sort: "title", ...fields }));
  assert.equal("descending" in direction(), false);
  assert.equal("descending" in direction({ order: "default" }), false);
  assert.equal(direction({ order: "descending" }).descending, true);
  assert.equal(direction({ order: "ascending" }).descending, false);
  assert.equal("descending" in direction({ source: "favorites", order: "descending" }), false);
});

test("a search replaces the source and keeps the library", () => {
  const request = itemsRequest(config({ source: "library", library: "2" }), "tide".repeat(100));
  assert.deepEqual(Object.keys(request).sort(), ["entity_id", "library_id", "query", "source"]);
  assert.equal(request.source, "search");
  assert.equal(request.query.length, 200);
});

test("the width of pictures goes in steps", () => {
  assert.equal(imageWidth(144, 1), 200);
  assert.equal(imageWidth(140, 1), 200);
  assert.equal(imageWidth(144, 2), 300);
  assert.equal(imageWidth(56, 1), 100);
  assert.equal(imageWidth(5000, 3), 2000);
  assert.equal(imageWidth(56, undefined), 100);
});

/* ---------- Reading ---------- */

test("a title with nothing but an id", () => {
  const bare = item();
  assert.equal(bare.watched, undefined);
  assert.equal(bare.progress, undefined);
  assert.deepEqual(bare.genres, []);
  assert.deepEqual(bare.images, { poster: undefined, backdrop: undefined });
  assert.deepEqual(itemLines(bare, en), { title: "Unknown title", subtitle: null });
  assert.equal(factsLine(bare, config({ show_rating: true, show_runtime: true, show_genres: true }), en, "en"), "");
  assert.deepEqual(qualityBadges(bare, en), []);
  assert.equal(readItem({ title: "No id" }), null);
  assert.equal(readItem(null), null);
  assert.equal(readItem({ content_id: 12 }).content_id, "12");
});

test("fields of an unexpected type count as missing", () => {
  const odd = item({
    title: { toString: () => "x" },
    year: "soon",
    genres: "Drama",
    cast: [null, "Ana", { name: "Bor", role: 3 }],
    images: "poster",
    quality: null,
    progress: 12,
    watched: "yes",
    spoiler: "yes",
  });
  assert.equal(odd.title, undefined);
  assert.equal(odd.year, undefined);
  assert.deepEqual(odd.genres, []);
  assert.deepEqual(odd.cast, [{ name: "Bor", role: undefined }]);
  assert.equal(odd.watched, undefined);
  assert.equal(odd.spoiler, false);
});

test("pictures are paths of Home Assistant and nothing else", () => {
  const poster = (value) => item({ images: { poster: value } }).images.poster;
  assert.equal(poster("/api/ha_silo/image/a?authSig=b"), "/api/ha_silo/image/a?authSig=b");
  for (const elsewhere of ["https://cdn.example/a.jpg", "//cdn.example/a.jpg", "/\\cdn.example/a", "javascript:1", ""]) {
    assert.equal(poster(elsewhere), undefined, elsewhere);
  }
});

test("only web addresses are links, and a trailer only over https", () => {
  assert.equal(webAddress("http://silo.local:8070/item/a%2Fb"), "http://silo.local:8070/item/a%2Fb");
  for (const bad of ["javascript:alert(1)", "data:text/html,x", "/item/1", "silo", "", null, 4]) {
    assert.equal(webAddress(bad), undefined);
  }
  assert.equal(item({ trailer_url: "http://video.example/1" }).trailer_url, undefined);
  assert.equal(item({ trailer_url: "https://video.example/1" }).trailer_url, "https://video.example/1");
});

test("pages", () => {
  const page = readPage({
    items: [{ content_id: "a" }, { title: "no id" }],
    next_cursor: "n",
    total: 31,
    total_exact: true,
  });
  assert.equal(page.items.length, 1);
  assert.equal(page.cursor, "n");
  assert.equal(page.total, 31);
  assert.equal(readPage({ items: [], total: 31, total_exact: false }).total, null);
  assert.deepEqual(readPage(undefined), { items: [], cursor: null, total: null });
});

test("a further page brings no title twice", () => {
  const ids = (list) => list.map((entry) => entry.content_id).join("");
  const titles = (text) => [...text].map((content_id) => ({ content_id }));
  assert.equal(ids(appendItems(titles("abc"), titles("cdde"))), "abcde");
});

test("details, seasons and overview", () => {
  const { item: series, seasons } = readDetails({
    item: { content_id: "s", media_type: "series" },
    seasons: [{ season_number: 0, title: "Specials", episode_count: 2 }, { title: "no number" }],
  });
  assert.equal(series.media_type, "series");
  assert.deepEqual(seasons, [
    { season_number: 0, title: "Specials", episode_count: 2, watched_count: undefined },
  ]);
  assert.deepEqual(readDetails({}), { item: null, seasons: [] });
  assert.deepEqual(readOverview({ libraries: [{ id: 1, name: "Movies" }, { id: "2" }, {}] }), {
    profile: undefined,
    canWrite: false,
    libraries: [{ id: "1", name: "Movies" }, { id: "2", name: "2" }],
  });
});

test("profiles to choose from", () => {
  const answer = {
    profiles: [{ id: "p1", name: "Marta", default: true }, { id: 2, default: "yes" }, { name: "x" }, null],
  };
  assert.deepEqual(readProfiles(answer), [
    { id: "p1", name: "Marta", isDefault: true },
    { id: "2", name: "2", isDefault: false },
  ]);
  assert.deepEqual(readProfiles(undefined), []);
});

/* ---------- Errors ---------- */

test("failures become words of the card, never those of the server", () => {
  assert.equal(errorCode({ code: "not_found", message: "secret" }), "not_found");
  assert.equal(errorCode({ code: 3, message: "Connection lost" }), "connection_lost");
  assert.equal(errorCode({ type: "result", success: false, error: { code: 3 } }), "connection_lost");
  assert.equal(errorCode(3), "connection_lost");
  assert.equal(errorCode(new Error("secret")), "unknown_error");
  assert.equal(errorCode("a whole sentence"), "unknown_error");
  assert.equal(errorCode(undefined), "unknown_error");
  const codes = [
    "not_found",
    "not_in_silo",
    "unauthorized",
    "not_supported",
    "invalid_format",
    "unknown_command",
    "connection_lost",
    "unknown_error",
  ];
  for (const t of [en, sl]) {
    assert.equal(new Set(codes.map((code) => errorText(code, t))).size, codes.length);
  }
  assert.equal(errorText("brand_new", en), errorText("unknown_error", en));
  assert.equal(canRetry("unknown_error"), true);
  assert.equal(canRetry("unauthorized"), false);
  assert.equal(canRetry("not_in_silo"), false);
});

test("whoever does not have it, the message sends to the right option", () => {
  assert.match(errorText("not_found", en), /entity and the profile/);
  assert.match(errorText("not_in_silo", en), /library is chosen/);
  // In the details it is a title that is gone, and no option helps.
  assert.match(detailsErrorText("not_in_silo", en), /no longer has this title/);
  assert.equal(detailsErrorText("unauthorized", en), errorText("unauthorized", en));
});

/* ---------- Texts of a title ---------- */

const EPISODE = {
  media_type: "episode",
  title: "Low Tide",
  series_id: "s",
  series_title: "The Harbour",
  season_number: 1,
  episode_number: 2,
  air_date: "2025-03-04",
};

test("title lines", () => {
  assert.deepEqual(itemLines(item({ title: "Orchard", year: 2024 }), en), {
    title: "Orchard",
    subtitle: "2024",
  });
  assert.equal(itemLines(item({ title: "Orchard", year: 2024 }), en, { year: false }).subtitle, null);
  assert.deepEqual(itemLines(item(EPISODE), en), {
    title: "The Harbour",
    subtitle: "S01E02 · Low Tide",
  });
  assert.equal(itemLines(item({ ...EPISODE, title: "The Harbour" }), en).subtitle, "S01E02");
  assert.equal(itemLines(item({ ...EPISODE, season_number: 0 }), en).subtitle, "S00E02 · Low Tide");
  // Some series number their episodes only to sort them.
  const daily = { ...EPISODE, episode_labels: "air_date" };
  assert.equal(itemLines(item(daily), en).subtitle, "Mar 4, 2025 · Low Tide");
  assert.equal(plain(itemLines(item(daily), sl).subtitle), "4. mar. 2025 · Low Tide");
  assert.equal(itemLines(item({ ...daily, air_date: "someday" }), en).subtitle, "S01E02 · Low Tide");
});

test("rating, runtime and genres", () => {
  const film = item({ rating_tmdb: 7.94, rating_imdb: 6, runtime: 101, genres: ["Drama", "Crime", "War"] });
  const all = config({ show_rating: true, show_runtime: true, show_genres: true });
  assert.equal(plain(factsLine(film, all, en, "en")), "★ 7.9 · 1 hr 41 min · Drama, Crime");
  assert.equal(plain(factsLine(film, all, sl, "sl")), "★ 7,9 · 1 h 41 min · Drama, Crime");
  assert.equal(factsLine(film, config(), en, "en"), "");
  assert.equal(factsLine(item({ rating_imdb: 6 }), config({ show_rating: true }), en, "en"), "★ 6.0");
});

test("quality", () => {
  const quality = { resolution: "2160p", hdr: "HDR10", audio: "E-AC-3", audio_channels: 6 };
  assert.deepEqual(qualityBadges(item({ quality }), en), ["2160p", "HDR10", "E-AC-3 5.1"]);
  assert.deepEqual(qualityBadges(item({ quality: { audio: "AAC", audio_channels: "7.1" } }), en), ["AAC 7.1"]);
});

test("progress of a started title", () => {
  const progress = { position: 30, duration: 120 };
  assert.equal(watchedFraction(item({ progress })), 0.25);
  // Somebody watches it again.
  assert.equal(watchedFraction(item({ progress, watched: true })), 0.25);
  assert.equal(watchedFraction(item({ watched: true })), null);
  assert.equal(watchedFraction(item({ progress: { position: 500, duration: 120 } })), 1);
  assert.equal(watchedFraction(item({ progress: { position: 30 } })), null);
});

test("a mark that was just set", () => {
  const started = item({ progress: { position: 30, duration: 120 }, watched: false });
  const done = withMark(started, { watched: true });
  assert.equal(done.watched, true);
  assert.equal(watchedFraction(done), null);
  assert.equal(watchedFraction(withMark(started, { watched: false })), null);
  // A favorite is no less started than before.
  const liked = withMark(started, { favorite: true });
  assert.deepEqual([liked.favorite, watchedFraction(liked)], [true, 0.25]);
  assert.equal(watchedFraction(started), 0.25);
});

/* ---------- New, spoilers, being watched ---------- */

test("the mark for new titles", () => {
  const now = Date.parse("2026-12-26T20:00:00Z");
  const added = (days, more) =>
    item({ added_at: new Date(now - days * 86400000).toISOString(), ...more });
  assert.equal(isNew(added(2.9), 3, now), true);
  assert.equal(isNew(added(3.1), 3, now), false);
  assert.equal(isNew(added(1), 0, now), false);
  assert.equal(isNew(added(1, { watched: true }), 3, now), false);
  // The server's clock may run a little ahead.
  assert.equal(isNew(added(-0.01), 3, now), true);
  assert.equal(isNew(item({ added_at: "yesterday" }), 3, now), false);
  assert.equal(isNew(item(), 3, now), false);
});

test("spoilers", () => {
  const still = item({ ...EPISODE, spoiler: true });
  assert.equal(hidesBackdrop(still, true), true);
  assert.equal(hidesBackdrop(still, false), false);
  assert.equal(hidesBackdrop(item({ ...EPISODE, spoiler: true, watched: true }), true), false);
  assert.equal(hidesBackdrop(item(EPISODE), true), false);
  // The description of an unwatched episode tells of it whatever its picture is.
  assert.equal(hidesOverview(item(EPISODE), true), true);
  assert.equal(hidesOverview(item({ ...EPISODE, watched: true }), true), false);
  assert.equal(hidesOverview(item(EPISODE), false), false);
  assert.equal(hidesOverview(item({ media_type: "movie" }), true), false);
});

function house() {
  const player = (id, state, attributes, device) => ({
    id: `media_player.ha_silo_${id}`,
    state: { entity_id: `media_player.ha_silo_${id}`, state, attributes },
    entry: { platform: "ha_silo", device_id: device, name: device === "server" ? id : undefined },
  });
  const all = [
    player("tv", "playing", { media_content_id: "7", profile: "Ana", user: "family" }, "tv"),
    player("ana", "playing", { media_content_id: "7", profile: "Ana" }, "server"),
    player("bor", "paused", { media_content_id: 7, profile: "Bor" }, "server"),
    player("eva", "idle", { media_content_id: "8", profile: "Eva" }, "server"),
    player("den", "playing", { media_content_id: "9" }, "den"),
    player("new", "playing", {}, "new"),
  ];
  return {
    states: Object.fromEntries(all.map((entry) => [entry.id, entry.state])),
    entities: {
      ...Object.fromEntries(all.map((entry) => [entry.id, entry.entry])),
      "media_player.other": { platform: "cast", device_id: "x" },
      "sensor.ha_silo_streams": { platform: "ha_silo", device_id: "server" },
    },
    devices: { server: { entry_type: "service" }, tv: {}, den: {}, new: {} },
  };
}

test("titles that somebody is watching now", () => {
  const hass = house();
  const players = haSiloPlayers(hass);
  assert.equal(players.length, 6);
  const watching = watchedNow(hass, players);
  const watchers = (content_id) => watchersOf(item({ content_id, media_type: "movie" }), watching);
  // One stream has two players, but the name stands there once.
  assert.deepEqual(watchers("7"), ["Ana", "Bor"]);
  assert.equal(watchers("8"), undefined);
  assert.deepEqual(watchers("9"), []);
  assert.equal(watching.titles.size, 2);
  assert.equal(watchersOf(item({ content_id: "7" }), undefined), undefined);
});

test("a series is watched while one of its episodes is", () => {
  const hass = house();
  const episode = { media_content_id: "7", media_series_title: "The Harbour" };
  Object.assign(hass.states["media_player.ha_silo_ana"].attributes, episode);
  Object.assign(hass.states["media_player.ha_silo_eva"].attributes, { media_series_title: "Idle" });
  const watching = watchedNow(hass, haSiloPlayers(hass));
  const watchers = (more) => watchersOf(item({ content_id: "1", ...more }), watching);
  assert.deepEqual(watchers({ media_type: "series", title: "The Harbour" }), ["Ana"]);
  assert.equal(watchers({ media_type: "series", title: "Idle" }), undefined);
  assert.equal(watchers({ media_type: "series", title: "Another" }), undefined);
  // Neither a film of that name nor the other episodes.
  assert.equal(watchers({ media_type: "movie", title: "The Harbour" }), undefined);
  assert.equal(watchers({ media_type: "episode", series_title: "The Harbour" }), undefined);
});

test("a new card starts with the library, or else with the player of a profile", () => {
  const hass = house();
  assert.equal(suggestLibrary(hass), "media_player.ha_silo_ana");
  hass.entities["media_player.ha_silo_ana"].hidden = true;
  assert.equal(suggestLibrary(hass), "media_player.ha_silo_bor");
  hass.entities["event.ha_silo_playback"] = { platform: "ha_silo", translation_key: "playback" };
  hass.states["event.ha_silo_playback"] = { state: "unknown" };
  hass.entities[LIBRARY] = { platform: "ha_silo", translation_key: "library" };
  // Known to the registry, but not running.
  assert.equal(suggestLibrary(hass), "media_player.ha_silo_bor");
  hass.states[LIBRARY] = { state: "unknown" };
  assert.equal(suggestLibrary(hass), LIBRARY);
  assert.equal(suggestLibrary({ states: {}, entities: {} }), "");
  assert.equal(suggestLibrary(undefined), "");
});

test("a title plays on paired devices only", () => {
  const hass = house();
  const movie = item({ media_type: "movie" });
  assert.deepEqual(playTargets(hass, movie, "en"), []);

  const pair = (id, name, extra) => {
    Object.assign(hass.states[id], extra);
    Object.assign(hass.states[id].attributes, { friendly_name: name, supported_features: 512 | 131072 });
  };
  pair("media_player.ha_silo_tv", "Living room TV (Silo)");
  pair("media_player.ha_silo_den", "Den TV");
  // One that is away, one that somebody hid, and a TV of another integration.
  pair("media_player.ha_silo_new", "Attic TV", { state: "unavailable" });
  pair("media_player.ha_silo_eva", "Hidden TV");
  hass.entities["media_player.ha_silo_eva"].hidden = true;
  hass.states["media_player.other"] = { state: "idle", attributes: { supported_features: 512 } };

  const names = (media_type) => playTargets(hass, item({ media_type }), "en").map(({ name }) => name);
  assert.deepEqual(playTargets(hass, movie, "en"), [
    { entityId: "media_player.ha_silo_den", name: "Den TV" },
    { entityId: "media_player.ha_silo_tv", name: "Living room TV" },
  ]);
  assert.equal(names("episode").length, 2);
  assert.equal(names("series").length, 2);
  assert.deepEqual(names("book"), []);
});

test("a title whose id no TV can be sent has no button", () => {
  const hass = house();
  Object.assign(hass.states["media_player.ha_silo_tv"].attributes, { supported_features: 512 });
  const targets = (content_id) => playTargets(hass, item({ content_id, media_type: "movie" }), "en").length;
  for (const id of ["7", "movie-heat", "tmdb:movie_1.a", "a".repeat(128)]) assert.equal(targets(id), 1, id);
  for (const id of ["a~b", "a".repeat(129), "-a", "a b", "a\n", "a/b"]) assert.equal(targets(id), 0, id);

  // The backend decides. The card must neither offer more nor less.
  const launch = readFileSync(new URL("../../custom_components/ha_silo/launch.py", import.meta.url), "utf8");
  const card = readFileSync(new URL("../../custom_components/ha_silo/frontend/library.js", import.meta.url), "utf8");
  const [, rule] = launch.match(/_CONTENT_ID: Final = re\.compile\(r"(.+)"\)/);
  assert.ok(card.includes(`/^${rule}$/`));
});

test("a script hears of the title, but gets no pictures", () => {
  const variables = scriptVariables(
    item({ ...EPISODE, images: { poster: "/api/a" }, open_url: "https://silo.example/item/1", watched: false }),
    config(),
  );
  assert.deepEqual(variables, {
    player: ENTITY,
    content_id: "1",
    ...EPISODE,
    watched: false,
    open_url: "https://silo.example/item/1",
  });
});

test("a script hears of a player and a profile only from a card that names them", () => {
  const variables = (options) => scriptVariables(item(), libraryConfig(options));
  assert.deepEqual(variables({ entity: ENTITY, profile: "Ines" }), { player: ENTITY, content_id: "1" });
  // The entity of the library is not a player.
  assert.deepEqual(variables({ entity: LIBRARY }), { content_id: "1" });
  assert.deepEqual(variables({ entity: LIBRARY, profile: "Ines" }), { profile: "Ines", content_id: "1" });
});

/* ---------- The dialog ---------- */

test("only a press that begins and ends beside the dialog closes it", () => {
  const dialog = new EventTarget();
  dialog.getBoundingClientRect = () => ({ left: 100, top: 50, right: 740, bottom: 900 });
  let closed = 0;
  onPressBeside(dialog, () => (closed += 1));
  const press = (from, to = from, more = {}) => {
    closed = 0;
    for (const [type, [clientX, clientY]] of [["pointerdown", from], ["click", to]]) {
      const event = Object.assign(new Event(type), { clientX, clientY });
      for (const [name, value] of Object.entries(more)) Object.defineProperty(event, name, { value });
      dialog.dispatchEvent(event);
    }
    return closed;
  };
  for (const beside of [[99, 400], [741, 400], [400, 49], [400, 901]]) {
    assert.equal(press(beside), 1, String(beside));
    // Somebody marks a text and lets go of the mouse outside, or the other way around.
    assert.equal(press([400, 400], beside), 0, String(beside));
    assert.equal(press(beside, [400, 400]), 0, String(beside));
    // The keyboard presses a button at no place at all.
    assert.equal(press(beside, beside, { target: {} }), 0, String(beside));
  }
  // The edge that stays free below the clock of a phone belongs to the dialog.
  for (const inside of [[100, 50], [400, 60], [740, 900]]) assert.equal(press(inside), 0, String(inside));
});

test("the dialog leaves room for the clock and the edges of a phone", () => {
  const styles = new URL("../../custom_components/ha_silo/frontend/library-styles.js", import.meta.url);
  const source = readFileSync(styles, "utf8");
  for (const side of ["top", "right", "bottom", "left"]) {
    const inset = `--inset-${side}: var(--safe-area-inset-${side}, env(safe-area-inset-${side}, 0px));`;
    assert.ok(source.includes(inset), side);
  }
  const [wide, phone] = source.split("@media (max-width: 520px)");
  /** The value of a property in the rule of a selector. */
  const value = (css, selector, property) => {
    const [, rule] = css.split(`\n${selector.padStart(selector.length + (css === phone ? 2 : 0))} {`);
    return rule.slice(0, rule.indexOf("}")).match(new RegExp(`\\s${property}: ([^;]+);`))[1];
  };
  const uses = (text, ...sides) => {
    for (const side of sides) assert.ok(text.includes(`var(--inset-${side})`), `${side} in ${text}`);
  };
  uses(value(wide, ".details-dialog", "inset"), "top", "right", "bottom", "left");
  uses(value(wide, ".details-dialog", "width"), "right", "left");
  uses(value(wide, ".details-dialog", "max-height"), "top", "bottom");
  // On a phone the dialog fills the screen, so what is in it has to move by itself.
  uses(value(phone, ".details-dialog", "padding"), "top", "right", "left");
  uses(value(phone, ".details-buttons", "inset-block-start"), "top");
  uses(value(phone, ".details-buttons", "inset-inline"), "right", "left");
  uses(value(phone, ".details-body", "padding-bottom"), "bottom");
});

/* ---------- Texts ---------- */

test("Slovenian has four forms for titles, results and episodes", () => {
  const forms = (key) => [1, 2, 3, 5].map((count) => sl(key, { count }));
  assert.deepEqual(forms("library_titles"), ["1 naslov", "2 naslova", "3 naslovi", "5 naslovov"]);
  assert.deepEqual(forms("library_results"), ["1 zadetek", "2 zadetka", "3 zadetki", "5 zadetkov"]);
  assert.deepEqual(forms("details_episodes"), ["1 epizoda", "2 epizodi", "3 epizode", "5 epizod"]);
  assert.deepEqual(forms("library_unwatched"), [
    "1 neogledana epizoda",
    "2 neogledani epizodi",
    "3 neogledane epizode",
    "5 neogledanih epizod",
  ]);
});

test("every choice and every empty shelf has a text", () => {
  const { empty, ...choices } = LIBRARY_CHOICES;
  assert.deepEqual(empty, ["message", "hide"]);
  for (const [name, values] of Object.entries({ ...choices, media_type: ["all", ...MEDIA_TYPES] })) {
    for (const value of values) assert.ok(`edit_${name}_${value}` in TABLES.en, `${name}: ${value}`);
  }
  for (const source of [...choices.source, "search"]) {
    for (const library of [undefined, "1"]) assert.ok(emptyText({ source, library }) in TABLES.en, source);
  }
  // The pages of single libraries have no such row, no such row has episodes, and a card should say so.
  const trending = [{}, { library: "1" }, { media_type: "episode" }].map((options) =>
    emptyText({ source: "trending", ...options }),
  );
  assert.equal(new Set(trending).size, 3);
  for (const key of trending) assert.ok(key in TABLES.en, key);
  assert.equal(emptyText({ source: "trending", media_type: "movie" }), trending[0]);
  const favorites = { source: "favorites", library: "1", media_type: "episode" };
  assert.equal(emptyText(favorites), emptyText({ source: "favorites" }));
});

/* ---------- Answers of the real backend ---------- */

const SAMPLES = new URL("../fixtures/library/", import.meta.url);

test("the sample answers of the backend are understood", { skip: !existsSync(SAMPLES) }, () => {
  const readers = {
    overview: (answer) => assert.ok(readOverview(answer).libraries.length),
    items: (answer) => assert.equal(readPage(answer).items.length, answer.items.length),
    item: (answer) => assert.ok(readDetails(answer).item.title),
    episodes: (answer) => assert.equal(readEpisodes(answer).length, answer.items.length),
    error: (answer) => assert.notEqual(errorCode(answer), "unknown_error"),
  };
  for (const file of readdirSync(SAMPLES).filter((name) => name.endsWith(".json"))) {
    const answer = JSON.parse(readFileSync(new URL(file, SAMPLES), "utf8"));
    const read = readers[file.replace(/\.json$/, "")] ?? readers[file.split(/[_.]/)[0]];
    assert.ok(read, `${file}: no reader`);
    read(answer);
  }
});
