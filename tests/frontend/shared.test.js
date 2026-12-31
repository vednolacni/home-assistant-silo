import assert from "node:assert/strict";
import test from "node:test";

import { translator } from "../../custom_components/ha_silo/frontend/i18n.js";
import {
  activePlayers,
  canShowMessages,
  ClockOffset,
  deviceLabel,
  FEATURE,
  findPlayers,
  formatClock,
  formatDuration,
  isOn,
  isHaSiloLibrary,
  isHaSiloPlayer,
  isHaSiloProfile,
  isThere,
  messageOutcome,
  nowConfig,
  oneRowPerStream,
  personLabel,
  playback,
  resolutionBadge,
  streamRows,
  suggestPlayer,
  technicalBadges,
  titleLines,
  transportControls,
  volumeControls,
  whoConfig,
} from "../../custom_components/ha_silo/frontend/shared.js";

const NOW = Date.parse("2026-12-26T20:00:00Z");
const ago = (seconds) => new Date(NOW - seconds * 1000).toISOString();
const plain = (text) => text.replace(/[\u00a0\u202f]/g, " ");

function player(state, attributes = {}, entityId = "media_player.ha_silo_test") {
  return { entity_id: entityId, state, attributes };
}

/* ---------- Position ---------- */

function timed(state, position, duration, measuredAgo) {
  return player(state, {
    media_position: position,
    media_duration: duration,
    media_position_updated_at: ago(measuredAgo),
  });
}

test("the position runs on while playing", () => {
  assert.deepEqual(playback(timed("playing", 100, 1000, 50), NOW), {
    position: 150,
    duration: 1000,
    remaining: 850,
    fraction: 0.15,
  });
});

test("the position stands still while paused", () => {
  assert.equal(playback(timed("paused", 100, 1000, 500), NOW).position, 100);
});

test("the position stops at the end", () => {
  const times = playback(timed("playing", 900, 1000, 500), NOW);
  assert.equal(times.position, 1000);
  assert.equal(times.remaining, 0);
  assert.equal(times.fraction, 1);
});

test("missing values", () => {
  assert.equal(playback(undefined, NOW), null);
  assert.equal(playback(player("playing", { media_duration: 1000 }), NOW), null);
  assert.equal(playback(player("playing", { media_position: null }), NOW), null);
  assert.deepEqual(playback(player("playing", { media_position: 0 }), NOW), {
    position: 0,
    duration: null,
    remaining: null,
    fraction: null,
  });
  assert.equal(
    playback(player("playing", { media_position: 7, media_duration: 0 }), NOW).duration,
    null,
  );
  // Without a time of measurement the position is all there is.
  assert.equal(playback(player("playing", { media_position: 7, media_duration: 9 }), NOW).position, 7);
});

test("a time of measurement in the future does not turn the position back", () => {
  assert.equal(playback(timed("playing", 100, 1000, -30), NOW).position, 100);
});

/* ---------- Two clocks ---------- */

test("a browser that runs ahead is corrected by a state that just arrived", () => {
  const clock = new ClockOffset();
  const browser = NOW + 600_000;
  assert.equal(clock.offset, 0);
  clock.observe(ago(0), browser, true);
  assert.equal(clock.offset, 600_000);
  assert.equal(playback(timed("playing", 100, 1000, 10), browser - clock.offset).position, 110);
});

test("a browser that runs behind is corrected by any state", () => {
  const clock = new ClockOffset();
  const browser = NOW - 600_000;
  clock.observe(ago(5), browser, false);
  assert.equal(clock.offset, -595_000);
  clock.observe(ago(0), browser, true);
  assert.equal(clock.offset, -600_000);
});

test("an old state does not prove that the clock is wrong", () => {
  const clock = new ClockOffset();
  clock.observe(ago(3600), NOW, false);
  assert.equal(clock.offset, 0);
});

test("a late state does not spoil a good measurement", () => {
  const clock = new ClockOffset();
  clock.observe(ago(0), NOW + 100, true);
  clock.observe(ago(900), NOW, true);
  assert.equal(clock.offset, 0);
});

test("a clock that was set right is noticed", () => {
  const clock = new ClockOffset();
  clock.observe(ago(0), NOW - 600_000, true);
  for (let i = 0; i < 8; i += 1) clock.observe(ago(0), NOW, true);
  assert.equal(clock.offset, 0);
});

test("a broken time is ignored", () => {
  const clock = new ClockOffset();
  clock.observe(undefined, NOW, true);
  assert.equal(clock.offset, 0);
});

/* ---------- Formats ---------- */

test("clock format", () => {
  assert.equal(formatClock(0, "en"), "0:00");
  assert.equal(formatClock(67.9, "en"), "1:07");
  assert.equal(formatClock(754, "sl"), "12:34");
  assert.equal(formatClock(3723, "en"), "1:02:03");
});

test("remaining time", () => {
  const en = (seconds) => plain(formatDuration(seconds, "en"));
  assert.equal(en(0), "0 sec");
  assert.equal(en(59.9), "59 sec");
  assert.equal(en(60), "1 min");
  assert.equal(en(61), "2 min");
  assert.equal(en(3600), "1 hr");
  assert.equal(en(3599), "1 hr");
  assert.equal(en(3900), "1 hr 5 min");
  assert.equal(plain(formatDuration(3900, "sl")), "1 h 5 min");
});

/* ---------- Titles and people ---------- */

test("title lines of a movie", () => {
  assert.deepEqual(titleLines({ media_title: "Northern Lights" }), {
    title: "Northern Lights",
    subtitle: null,
  });
  assert.deepEqual(titleLines({}), { title: null, subtitle: null });
});

test("title lines of an episode", () => {
  const episode = { media_series_title: "Harbour", media_season: "1", media_episode: "2" };
  assert.deepEqual(titleLines({ ...episode, media_title: "Low Tide" }), {
    title: "Harbour",
    subtitle: "S01E02 · Low Tide",
  });
  // ha-silo repeats the series when the episode has no title.
  assert.equal(titleLines({ ...episode, media_title: "Harbour" }).subtitle, "S01E02");
  assert.equal(
    titleLines({ media_series_title: "Harbour", media_title: "Low Tide" }).subtitle,
    "Low Tide",
  );
  assert.equal(
    titleLines({ media_series_title: "Harbour", media_season: "0", media_episode: "12" }).subtitle,
    "S00E12",
  );
  assert.equal(titleLines({ media_series_title: "Harbour" }).subtitle, null);
});

test("the account is named only when it differs", () => {
  assert.equal(personLabel({ profile: "Ana", user: "family" }), "Ana (family)");
  assert.equal(personLabel({ profile: "Ana", user: "ana" }), "Ana");
  assert.equal(personLabel({ user: "family" }), "family");
  assert.equal(personLabel({}), null);
});

test("device and app", () => {
  const attributes = { device: "Living room", app_name: "Silo for TV", client: "Silo for TV 1.4" };
  assert.equal(deviceLabel(attributes), "Living room · Silo for TV");
  assert.equal(deviceLabel(attributes, false), "Living room");
  assert.equal(deviceLabel({ client: "Silo for TV 1.4" }), "Silo for TV 1.4");
  assert.equal(deviceLabel({ device: "Firefox", app_name: "firefox" }), "Firefox");
  assert.equal(deviceLabel({}), null);
});

/* ---------- Controls ---------- */

test("feature bits become controls", () => {
  const all = { supported_features: FEATURE.PAUSE | FEATURE.PLAY | FEATURE.STOP };
  assert.deepEqual(transportControls(player("playing", all)), { toggle: "pause", stop: true });
  assert.deepEqual(transportControls(player("paused", all)), { toggle: "resume", stop: true });
  assert.deepEqual(transportControls(player("idle", all)), { toggle: null, stop: false });
  assert.deepEqual(transportControls(player("playing", { supported_features: FEATURE.STOP })), {
    toggle: null,
    stop: true,
  });
  // A player that can only pause has nothing to offer once it is paused.
  assert.equal(transportControls(player("paused", { supported_features: 1 })).toggle, null);
  assert.deepEqual(transportControls(player("playing")), { toggle: null, stop: false });
  assert.deepEqual(transportControls(undefined), { toggle: null, stop: false });
});

test("volume controls", () => {
  const receiver = player("on", {
    supported_features: FEATURE.VOLUME_SET | FEATURE.VOLUME_MUTE,
    volume_level: 0.355,
    is_volume_muted: true,
  });
  assert.deepEqual(volumeControls(receiver), {
    mute: true,
    slider: true,
    step: true,
    level: 36,
    muted: true,
  });
  const steps = volumeControls(player("on", { supported_features: FEATURE.VOLUME_STEP }));
  assert.deepEqual([steps.mute, steps.slider, steps.step], [false, false, true]);
  // A TV that is off reports no level.
  assert.equal(volumeControls(player("off", { supported_features: 4 })).slider, false);
});

test("what counts as switched on", () => {
  for (const state of ["on", "idle", "playing", "heat"]) assert.equal(isOn(player(state)), true);
  for (const state of ["off", "standby", "unavailable", "unknown"]) {
    assert.equal(isOn(player(state)), false);
  }
  assert.equal(isOn(undefined), false);
});

/* ---------- Technical details ---------- */

test("technical badges", () => {
  const attributes = {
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
  const badges = (tag, more = {}) =>
    technicalBadges({ ...attributes, ...more }, translator(tag), tag).map(plain);
  assert.deepEqual(badges("en"), [
    "Transcoding",
    "2160p → 1080p",
    "HEVC → H.264",
    "E-AC-3 5.1",
    "8.2 Mb/s",
    "Remote",
  ]);
  assert.deepEqual(badges("sl").slice(4), ["8,2 Mb/s", "Na daljavo"]);
  // A value this card does not know is still a fact.
  assert.equal(badges("en", { play_method: "teleport" })[0], "teleport");
  assert.deepEqual(technicalBadges({}, translator("en"), "en"), []);
});

test("a resolution that Silo keeps is no change", () => {
  const badge = (resolution, target, height) =>
    resolutionBadge({ resolution, transcode_resolution: target, video_height: height });
  assert.equal(badge("2160p"), "2160p");
  assert.equal(badge("2160p", undefined, 1606), "2160p");
  assert.equal(badge("1080p", "1080p", 1080), "1080p");
  assert.equal(badge("1080p", "720p", 1080), "1080p → 720p");
  // A wide movie has fewer lines than its class says, and so has its stream.
  assert.equal(badge("2160p", "1606p", 1606), "2160p");
  assert.equal(badge("2160p", "804p", 1606), "2160p → 1080p");
  assert.equal(badge("2160p", "536p", 1606), "2160p → 720p");
  assert.equal(badge("2160p", "400p", 1600), "2160p → 540p");
  assert.equal(badge("2160p", "358p", 1606), "2160p → 480p");
  assert.equal(badge("1080p", "536p", 804), "1080p → 720p");
  // An odd number of lines becomes an even one.
  assert.equal(badge("1080p", "802p", 803), "1080p");
  assert.equal(badge("1080p", "804p", 803), "1080p");
  assert.equal(badge("1080p", "1200p", 1201), "1080p");
  // A class also holds files with more lines than its name says.
  assert.equal(badge("1080p", undefined, 1440), "1080p");
  assert.equal(badge("1080p", "1080p", 1440), "1440p → 1080p");
  assert.equal(badge("1080p", "720p", 1440), "1440p → 720p");
  assert.equal(badge("1080p", "600p", 1200), "1200p → 600p");
  // Some files count 8 lines more than anybody sees.
  assert.equal(badge("1080p", "720p", 1088), "1080p → 720p");
  // The name of a class is one already, also where the lines would say another.
  assert.equal(badge("2160p", "1080p", 1606), "2160p → 1080p");
  // Nothing is made up: what cannot be told is shown as Silo has it.
  assert.equal(badge("2160p", "1606p"), "2160p → 1606p");
  assert.equal(badge("2160p", "1040p", 2160), "2160p → 1040p");
  assert.equal(badge("4K", "804p", 1606), "4K → 804p");
  assert.equal(badge("2160p", "original", 1606), "2160p → original");
  assert.equal(badge(undefined, "720p", 1080), "720p");
  assert.equal(badge(), undefined);
});

test("a layout of the sound stands with the codec it belongs to", () => {
  const badge = (from, channels, to, target) =>
    technicalBadges(
      {
        audio_codec: from,
        audio_channels: channels,
        transcode_audio_codec: to,
        transcode_audio_channels: target,
      },
      translator("en"),
      "en",
    )[0];
  assert.equal(badge("eac3", 6), "E-AC-3 5.1");
  assert.equal(badge("eac3", 6, "aac", 2), "E-AC-3 5.1 → AAC stereo");
  assert.equal(badge("eac3", 6, "aac", 6), "E-AC-3 → AAC 5.1");
  assert.equal(badge("aac", 6, "aac", 2), "AAC 5.1 → AAC stereo");
  assert.equal(badge("aac", 2, "aac", 2), "AAC stereo");
  // An older server does not say what the stream has.
  assert.equal(badge("truehd", 8, "aac"), "TrueHD 7.1 → AAC");
  assert.equal(badge("aac", 6, "aac"), "AAC 5.1");
  assert.equal(badge("eac3", undefined, "aac", 2), "E-AC-3 → AAC stereo");
  assert.equal(badge(undefined, undefined, "aac", 2), "AAC stereo");
  assert.equal(badge(undefined, 6), undefined);
});

test("what the dialog says about a stream besides the badges", () => {
  const attributes = {
    play_method_reasons: ["resolution_limit", "moon_phase", "audio_codec_unsupported"],
    device: "Bedroom TV",
    client: "Silo for TV 3.4",
    app_name: "Silo for TV",
    profile: "Marta",
    user: "ines",
  };
  assert.deepEqual(streamRows(attributes, translator("en")), [
    [
      "Reason",
      [
        "The resolution is too high for the device",
        "The device does not support this audio format",
      ],
    ],
    ["Device", ["Bedroom TV"]],
    ["App", ["Silo for TV 3.4"]],
    ["User", ["Marta (ines)"]],
  ]);
  // A row without a value is left out.
  const rows = (more) => streamRows(more, translator("sl"));
  assert.deepEqual(rows({ app_name: "Silo for TV", user: "ines" }), [
    ["Aplikacija", ["Silo for TV"]],
    ["Uporabnik", ["ines"]],
  ]);
  assert.deepEqual(rows({ play_method_reasons: ["moon_phase"] }), []);
  assert.deepEqual(rows({ play_method_reasons: "resolution_limit" }), []);
  assert.deepEqual(rows({}), []);
});

/* ---------- Finding players ---------- */

function house({ devices = true, registry = true } = {}) {
  const entity = (entityId, deviceId, more = {}) => ({
    entity_id: entityId,
    platform: "ha_silo",
    device_id: deviceId,
    ...more,
  });
  const entities = [
    entity("media_player.ha_silo_ana", "server", { name: "Ana" }),
    entity("media_player.ha_silo_bor", "server", { name: "Bor" }),
    entity("sensor.ha_silo_streams", "server", { name: "Streams" }),
    entity("media_player.other", "other", { platform: "cast" }),
    ...(devices
      ? [
          entity("media_player.ha_silo_tv", "tv"),
          entity("media_player.ha_silo_tablet", "tablet"),
          entity("media_player.ha_silo_old", "old", { hidden: true }),
        ]
      : []),
  ];
  const states = [
    player("playing", { friendly_name: "Tablet 10" }, "media_player.ha_silo_tablet"),
    player("paused", { friendly_name: "Attic" }, "media_player.ha_silo_tv"),
    player("playing", { friendly_name: "Tablet 9" }, "media_player.ha_silo_ana"),
    player("idle", { friendly_name: "Bor" }, "media_player.ha_silo_bor"),
  ];
  return {
    states: Object.fromEntries(states.map((item) => [item.entity_id, item])),
    entities: Object.fromEntries(entities.map((item) => [item.entity_id, item])),
    devices: registry
      ? { server: { entry_type: "service" }, tv: { entry_type: null }, tablet: {}, old: {} }
      : undefined,
  };
}

const DEVICES = ["media_player.ha_silo_tv", "media_player.ha_silo_tablet"];
const PROFILES = ["media_player.ha_silo_ana", "media_player.ha_silo_bor"];

test("devices and profiles are told apart", () => {
  const hass = house();
  assert.deepEqual(findPlayers(hass, "devices"), DEVICES);
  assert.deepEqual(findPlayers(hass, "profiles"), PROFILES);
  assert.deepEqual(findPlayers(hass, "auto"), [...DEVICES, ...PROFILES]);
  assert.deepEqual(findPlayers(house({ devices: false }), "auto"), PROFILES);
});

test("players are found without the device registry, and none without entities", () => {
  assert.deepEqual(findPlayers(house({ registry: false }), "devices"), DEVICES);
  assert.deepEqual(findPlayers(house({ registry: false }), "profiles"), PROFILES);
  assert.deepEqual(findPlayers({ states: {} }), []);
});

test("auto shows every stream once, by its device where Silo names one", () => {
  const states = {};
  const add = (id, state, session) => {
    states[id] = player(state, { session_id: session }, id);
  };
  add("media_player.ha_silo_tv", "playing", "one");
  add("media_player.ha_silo_tablet", "idle");
  add("media_player.ha_silo_ana", "playing", "one");
  add("media_player.ha_silo_bor", "paused", "two");
  const hass = { ...house(), states };
  const shown = () =>
    activePlayers(hass, oneRowPerStream(hass, findPlayers(hass, "auto")), "en").map(
      (item) => item.entity_id,
    );
  assert.deepEqual(shown(), ["media_player.ha_silo_tv", "media_player.ha_silo_bor"]);
  // The TV has gone on to a stream of its own: now there are two.
  add("media_player.ha_silo_tv", "playing", "three");
  assert.equal(shown().length, 3);
  // Without the id of a session nothing says that two streams are one.
  add("media_player.ha_silo_tv", "playing");
  add("media_player.ha_silo_ana", "playing");
  assert.equal(shown().length, 3);
});

test("rows: playing first, then by name", () => {
  const hass = house();
  const ids = (list) => activePlayers(hass, list, "en").map((item) => item.entity_id);
  assert.deepEqual(ids([...DEVICES, ...PROFILES, "media_player.gone"]), [
    "media_player.ha_silo_ana",
    "media_player.ha_silo_tablet",
    "media_player.ha_silo_tv",
  ]);
});

test("a new card starts with a player that plays", () => {
  assert.equal(suggestPlayer(house()), "media_player.ha_silo_tablet");
  assert.equal(suggestPlayer({ states: {}, entities: {} }), "");
  assert.equal(isHaSiloPlayer(house(), "media_player.ha_silo_ana"), true);
  assert.equal(isHaSiloPlayer(house(), "media_player.other"), false);
  assert.equal(isHaSiloPlayer(house(), "media_player.unknown"), false);
  assert.equal(isHaSiloProfile(house(), "media_player.ha_silo_ana"), true);
  assert.equal(isHaSiloProfile(house(), "media_player.ha_silo_tv"), false);
  assert.equal(isHaSiloProfile(house(), "media_player.other"), false);
});

test("the entity of the library is known by what it is, not by its name", () => {
  const hass = {
    entities: {
      "event.renamed": { platform: "ha_silo", translation_key: "library" },
      "event.ha_silo_playback": { platform: "ha_silo", translation_key: "playback" },
      "sensor.ha_silo_movies": { platform: "ha_silo", translation_key: "library" },
      "event.other_library": { platform: "other", translation_key: "library" },
    },
  };
  const libraries = Object.keys(hass.entities).filter((entityId) => isHaSiloLibrary(hass, entityId));
  assert.deepEqual(libraries, ["event.renamed"]);
  assert.equal(isHaSiloLibrary(hass, "event.unknown"), false);
  assert.equal(isHaSiloLibrary(undefined, "event.renamed"), false);
  assert.equal(isHaSiloLibrary(hass, undefined), false);
});

test("an entity without a value is there, one that is unavailable is not", () => {
  // That of an event entity is unknown until its first event.
  assert.equal(isThere({ state: "unknown" }), true);
  assert.equal(isThere({ state: "2026-12-26T20:00:00.000+00:00" }), true);
  assert.equal(isThere({ state: "unavailable" }), false);
  assert.equal(isThere(undefined), false);
});

/* ---------- Options ---------- */

test("options of the now playing card", () => {
  assert.equal(nowConfig({ entity: "media_player.a" }).layout, "horizontal");
  assert.equal(nowConfig({ entity: "media_player.a", show_poster: false }).show_poster, false);
  assert.equal(nowConfig({ entity: "media_player.a", show_poster: null }).show_poster, true);
  assert.doesNotThrow(() => nowConfig({ entity: "" }));
  assert.throws(() => nowConfig({ entity: "light.a" }), /entity/);
  assert.throws(() => nowConfig({ entity: "media_player.a", layout: "round" }), /layout/);
  assert.throws(() => nowConfig({ entity: "media_player.a", volume_entity: "light.a" }), /volume/);
  assert.throws(() => nowConfig(undefined));
});

test("options of the who is watching card", () => {
  const config = whoConfig({
    entities: ["media_player.a", { entity: "media_player.b" }, "media_player.a"],
    max_rows: "3",
  });
  assert.deepEqual(config.entities, ["media_player.a", "media_player.b"]);
  assert.equal(config.max_rows, 3);
  assert.deepEqual(whoConfig({}).entities, []);
  assert.equal(whoConfig({ max_rows: 0 }).max_rows, undefined);
  assert.throws(() => whoConfig({ entities: ["sensor.a"] }), /entities/);
  assert.throws(() => whoConfig({ players: "all" }), /players/);
});

/* ---------- Messages ---------- */

test("the answer to a message in words", () => {
  const id = "media_player.ha_silo_tv";
  const outcome = (result, tag = "en") =>
    messageOutcome({ response: result && { [id]: result } }, id, translator(tag));
  const sent = (sessions, acknowledged) => ({ status: "sent", sessions, accepted: 1, acknowledged });

  assert.deepEqual(outcome(sent(1, 1)), {
    tone: "success",
    sent: true,
    text: "Shown on the screen",
  });
  assert.equal(outcome(sent(1, 0)).text, "Sent, but the player did not confirm it");
  assert.equal(outcome(sent(3, 2)).text, "Shown on 2 of 3 screens");
  assert.deepEqual(outcome({ status: "no_session", sessions: 0 }), {
    tone: "neutral",
    sent: false,
    text: "Not sent: nothing is playing",
  });
  const failed = outcome({ status: "failed", sessions: 1, error: "The session ended." }, "sl");
  assert.deepEqual(failed, {
    tone: "error",
    sent: false,
    text: "Ni poslano: The session ended.",
  });
  assert.equal(outcome({ status: "failed" }).text, "Not sent");
  // An answer without details proves that it was sent and no more than that.
  assert.equal(outcome(undefined).text, "Sent, but the player did not confirm it");
});

test("a known reason for a failed message is worded in the user's language", () => {
  const id = "media_player.ha_silo_tv";
  const text = (result, tag) =>
    messageOutcome({ response: { [id]: { status: "failed", ...result } } }, id, translator(tag)).text;
  const codes = [
    "no_live_control",
    "command_superseded",
    "session_gone",
    "control_denied",
    "command_failed",
  ];
  for (const tag of ["en", "sl"]) {
    const texts = codes.map((code) => text({ error_code: code, error: "Raw." }, tag));
    assert.equal(new Set(texts).size, codes.length);
    for (const each of texts) assert.doesNotMatch(each, /Raw|_/);
  }
  assert.equal(text({ error_code: "session_gone" }, "en"), "Not sent: playback has ended");
  // A newer ha-silo may know reasons this card does not.
  assert.equal(text({ error_code: "holidays", error: "Closed." }, "sl"), "Ni poslano: Closed.");
  assert.equal(text({ error_code: "toString", error: "Closed." }, "en"), "Not sent: Closed.");
  assert.equal(text({ error_code: "holidays" }, "en"), "Not sent");
});

test("the message box is closed only when ha-silo says that nothing would arrive", () => {
  assert.equal(canShowMessages(player("playing", { can_show_messages: false })), false);
  assert.equal(canShowMessages(player("paused", { can_show_messages: true })), true);
  assert.equal(canShowMessages(player("playing")), true);
  assert.equal(canShowMessages(player("idle", { can_show_messages: false })), true);
  assert.equal(canShowMessages(undefined), true);
});
