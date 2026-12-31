/** Every state of the cards worth a look, side by side and without a click. */

import "./elements.js";
import {
  EPISODE,
  Home,
  LONG_EPISODE,
  MOVIE,
  POSTERS,
  TECHNICAL,
} from "./home.js";
import { LibraryBackend, WATCHED_ID } from "./library.js";
import "../../custom_components/ha_silo/frontend/ha-silo-cards.js";

const NOW = "ha-silo-now-playing-card";
const WHO = "ha-silo-who-is-watching-card";
const LIBRARY = "ha-silo-library-card";
const STREAM = "ha-silo-stream-details";
const ONLY = new URLSearchParams(location.search).get("only");

const stages = document.querySelector("#stages");
const contents = document.querySelector("#contents");
const logList = document.querySelector("#log ol");

await Promise.all([NOW, WHO, LIBRARY, STREAM].map((name) => customElements.whenDefined(name)));

function log(action, data) {
  const line = document.createElement("li");
  line.textContent = `${action} ${typeof data === "string" ? data : JSON.stringify(data)}`;
  logList.prepend(line);
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function section(id, title, text) {
  if (ONLY && ONLY !== id) return null;
  const node = element("section");
  node.id = id;
  const row = element("div", "stages");
  node.append(element("h2", "", title), element("p", "", text), row);
  stages.append(node);
  const link = element("a", "", title);
  link.href = `#${id}`;
  contents.append(link);
  return row;
}

const params = new URLSearchParams(location.search);

/** A piece of dashboard: one theme, one language, one card width. */
function stage(row, { theme = "light", width = 360, dir = "ltr", language: own = "en" }, cases) {
  const language = params.get("language") ?? own;
  const node = element("div", `stage ${theme}`);
  node.dir = dir;
  node.style.setProperty("--card-width", `${width}px`);
  const cards = element("div", "stage-cards");
  node.append(element("p", "stage-name", `${theme}, ${language}, ${width} px, ${dir}`), cards);
  // Several cards side by side where there is room.
  node.style.maxWidth = width > 500 ? `${width}px` : "calc(100vw - 80px)";
  if (width <= 500) node.style.width = `${(width + 16) * Math.min(cases.length, 4) - 16}px`;
  row.append(node);
  for (const item of cases) cards.append(place(item, language));
}

function place({ label, type = NOW, config, home, then }, language) {
  const box = element("div", "case");
  box.append(element("p", "label", label));
  const library = home.library && new LibraryBackend(home.library);
  const house = new Home({ language, log, answer: home.answer, library });
  const entity = home.fill(house);
  const card = document.createElement(type);
  card.setConfig?.({ type: `custom:${type}`, ...(entity && { entity }), ...config });
  house.subscribe((hass) => {
    card.hass = hass;
    // No card. A dialog of Home Assistant holds it, and hands it the state.
    if (type === STREAM) card.stateObj = hass.states[entity];
  });
  card.addEventListener("hass-more-info", (event) => log("more-info", event.detail));
  box.append(card);
  if (card.hidden) box.append(element("p", "hidden-note", "(the card has hidden itself)"));
  // Once the card is on the page: a form outside of it cannot be sent.
  if (then) queueMicrotask(() => then(card));
  if (library) {
    // Whether it hides is only known once the answer is there.
    card.addEventListener("card-visibility-changed", () => {
      box.querySelector(".hidden-note")?.remove();
      if (card.hidden) box.append(element("p", "hidden-note", "(the card has hidden itself)"));
    });
  }
  return box;
}

const shows = (state, media, session, options) => ({
  fill: (home) => {
    home.addTv();
    return home.addPlayer("tv", state, media, session, options);
  },
});

/** Type a message and send it. Repeated, because an answer fades after a while. */
const sendsMessage = (card) => {
  const send = () => {
    const input = card.shadowRoot.querySelector(".message-input");
    input.value = "Dinner is ready.";
    input.dispatchEvent(new Event("input"));
    card.shadowRoot.querySelector("form").requestSubmit();
  };
  send();
  setInterval(send, 20000);
};

/** Show the question before stopping, for as long as the page is open. */
const armsStop = (card) => {
  const arm = () => {
    const button = card.shadowRoot.querySelector(".stop:not(.armed)");
    button?.click();
  };
  arm();
  setInterval(arm, 500);
};

const STATES = [
  { label: "Movie, playing", home: shows("playing", MOVIE) },
  { label: "Episode, paused", home: shows("paused", EPISODE) },
  { label: "Episode with a long title", home: shows("playing", LONG_EPISODE, { device: "Upstairs guest bedroom television" }) },
  { label: "Movie without a poster", home: shows("playing", { ...MOVIE, picture: undefined }) },
  { label: "A player that cannot be controlled", home: shows("playing", EPISODE, { user: "Ana" }, { control: 0 }) },
  { label: "Stop, after the first tap", home: shows("playing", MOVIE), then: armsStop },
  { label: "No duration, no profile", home: shows("playing", { media_title: "Home video", media_position: 754, media_position_updated_at: new Date().toISOString() }, { user: undefined, profile: undefined }) },
  { label: "Nothing plays", home: shows("idle") },
  { label: "Nothing plays, with power button", config: { power_entity: "switch.tv_plug", title: "Living room" }, home: shows("idle") },
  { label: "Unavailable", home: shows("unavailable") },
  { label: "The entity does not exist", config: { entity: "media_player.gone" }, home: { fill: () => null } },
  { label: "idle: hide", config: { idle: "hide" }, home: shows("idle") },
];

const EVERYTHING = {
  title: "Living room",
  show_technical: true,
  show_message: true,
  power_entity: "switch.tv_plug",
  volume_entity: "media_player.receiver",
};

const FULL = [
  { label: "Every option", config: EVERYTHING, home: shows("playing", EPISODE, TECHNICAL) },
  { label: "Only titles", config: { show_poster: false, show_progress: false, show_controls: false, show_user: false, show_device: false }, home: shows("playing", EPISODE) },
  { label: "Volume and power, no controls", config: { power_entity: "switch.tv_plug", volume_entity: "media_player.receiver" }, home: shows("paused", MOVIE, {}, { control: 0 }) },
];

const COVER = [
  { label: "Dark poster", config: { layout: "cover" }, home: shows("playing", MOVIE) },
  { label: "Bright poster, paused", config: { layout: "cover" }, home: shows("paused", EPISODE) },
  { label: "Every option", config: { ...EVERYTHING, layout: "cover" }, home: shows("playing", { ...LONG_EPISODE, picture: POSTERS.bright }, TECHNICAL) },
  { label: "No poster", config: { layout: "cover" }, home: shows("playing", { ...MOVIE, picture: undefined }) },
  { label: "Nothing plays", config: { layout: "cover" }, home: shows("idle") },
];

const ANSWERS = [
  ["Shown", "shown"],
  ["Shown on some screens", "partly"],
  ["Not confirmed", "unconfirmed"],
  ["Nothing is playing", "no_session"],
  ["Failed, for a reason the card knows", "failed"],
  ["Failed, for a reason it does not know", "unknown"],
  ["Refused by Home Assistant (with its toast)", "refused"],
  ["On its way", "waiting"],
].map(([label, answer]) => ({
  label,
  config: { show_message: true, show_poster: false, show_device: false, show_controls: false },
  home: { ...shows("playing", MOVIE), answer },
  then: sendsMessage,
}));
ANSWERS.push({
  label: "A screen that cannot show messages",
  config: { show_message: true, show_poster: false, show_device: false, show_controls: false },
  home: shows("playing", MOVIE, { can_show_messages: false }),
});

function household(count) {
  return {
    fill: (home) => {
      const people = [
        ["tv", "playing", EPISODE, { profile: "Ana", device: "Living room TV", ...TECHNICAL }],
        ["tablet", "playing", { ...MOVIE, at: 0.81 }, { profile: "Bor", user: "bor", device: "Kitchen tablet", play_method: "direct", stream_location: "local", resolution: "1080p", bitrate_kbps: 12400 }],
        ["attic", "paused", LONG_EPISODE, { profile: "Maximiliana Konstantina", user: "grandparents", device: "Upstairs guest bedroom television" }],
        ["phone", "playing", { ...MOVIE, media_title: "Orchard", picture: POSTERS.green, media_duration: 5400, at: 0.1 }, { profile: "Eva", device: "Phone" }],
        ["old", "playing", { ...MOVIE, media_title: "Salt and Paper", picture: undefined, at: 0.5 }, { profile: undefined, user: undefined, device: "Projector" }, { control: 0 }],
        ["den", "idle", {}, { device: "Den" }],
      ];
      people.slice(0, count).forEach(([id, ...rest]) => home.addPlayer(id, ...rest));
      return null;
    },
  };
}

const WATCHERS = [
  { type: WHO, label: "Nobody", config: { title: "Who is watching" }, home: household(0) },
  { type: WHO, label: "One", config: { title: "Who is watching" }, home: household(1) },
  { type: WHO, label: "Many", config: { title: "Who is watching" }, home: household(6) },
  { type: WHO, label: "Controls, badges, at most two rows", config: { show_controls: true, show_technical: true, max_rows: 2 }, home: household(6) },
  { type: WHO, label: "No posters, no progress, no title", config: { show_poster: false, show_progress: false }, home: household(6) },
  { type: WHO, label: "Stop, after the first tap", config: { show_controls: true }, home: household(1), then: armsStop },
  { type: WHO, label: "empty: hide", config: { empty: "hide" }, home: household(0) },
];

/** Streams with two players, with one, and one of a device that Silo does not name. */
const twoPlayers = {
  fill: (home) => {
    const profile = { device: false };
    home.addPlayer("tv", "playing", EPISODE, { session_id: "one", device: "Living room TV" });
    home.addPlayer("ana", "playing", EPISODE, { session_id: "one", device: "Living room TV" }, { ...profile, name: "Ana" });
    home.addPlayer("eva", "paused", MOVIE, { session_id: "two", profile: "Eva", device: undefined }, { ...profile, name: "Eva" });
    home.addPlayer("bor", "idle", {}, {}, { ...profile, name: "Bor" });
    return null;
  },
};
WATCHERS.push({ type: WHO, label: "auto: the TV once, and a stream without a device", config: { title: "Who is watching" }, home: twoPlayers });

/** What stands below the controls in the dialog of a player. */
const stream = (label, session, state = "playing") => ({
  type: STREAM,
  label,
  home: shows(state, MOVIE, session),
});
const ORIGINAL = {
  play_method: "direct",
  resolution: "2160p",
  video_height: 1606,
  video_codec: "hevc",
  audio_codec: "truehd",
  audio_channels: 8,
  bitrate_kbps: 62000,
  stream_location: "local",
};
const STREAMS = [
  stream("Direct play", ORIGINAL),
  stream("Converted, for three reasons", {
    ...TECHNICAL,
    video_height: 1606,
    transcode_resolution: "804p",
    transcode_audio_codec: "aac",
    transcode_audio_channels: 2,
    play_method_reasons: ["resolution_limit", "subtitle_burn_in", "audio_codec_unsupported"],
  }),
  stream("Only the sound is converted", {
    ...ORIGINAL,
    play_method: "direct_stream",
    transcode_audio_codec: "eac3",
    transcode_audio_channels: 6,
    play_method_reasons: ["audio_codec_unsupported"],
  }),
  stream("Repackaged", {
    ...ORIGINAL,
    play_method: "remux",
    play_method_reasons: ["container_unsupported"],
  }),
  stream("An older server, paused", TECHNICAL, "paused"),
  stream("One of two streams, long names", {
    ...ORIGINAL,
    device: "Upstairs guest bedroom television",
    client: "Silo for Extraordinarily Large Televisions 12.104.0-beta.3+20261226.f00dcafe",
    profile: "Maximiliana Konstantina",
    user: "grandparents",
    session_count: 2,
  }),
  stream("A reason that only a newer server knows", {
    play_method: "remux",
    play_method_reasons: ["moon_phase"],
    client: undefined,
    profile: undefined,
  }),
];

/* The library card */
const shelf = ({ tvs = 1, ...options } = {}) => ({
  library: options,
  answer: options.answer,
  fill: (home) => {
    home.addPlayer("tv", "playing", { ...MOVIE, media_content_id: WATCHED_ID }, { profile: "Bor" }, { paired: tvs > 0 });
    if (tvs > 1) home.addPlayer("den", "idle", {}, { device: "Den" }, { paired: true });
    if (tvs > 2) home.addPlayer("guest", "idle", {}, { device: "Upstairs guest bedroom television" }, { paired: true });
    home.set("script.movie_night", "off", { friendly_name: "Movie night" });
    return home.addPlayer("ana", "idle", {}, {}, { device: false, name: "Ana" });
  },
});
const library = (label, config, options, then) => ({
  type: LIBRARY,
  label,
  config,
  home: shelf(options),
  then,
});

/** What a key without any right to watch brings: the library, and no player. */
const everyone = (label, config, options) => ({
  type: LIBRARY,
  label,
  config,
  home: { library: options ?? {}, fill: (home) => home.addLibrary() },
});

const EVERYONE = [
  everyone("The profile in the options of ha-silo", { title: "Recently added" }),
  everyone("Another profile", { title: "For Ines", profile: "Ines" }),
  everyone("A profile that does not exist", { title: "For nobody", profile: "Nobody" }),
];
const TRENDING = [
  everyone("Everything", { title: "Trending", source: "trending" }),
  everyone("Movies", { title: "Trending movies", source: "trending", media_type: "movie", layout: "grid" }),
  everyone("One library", { title: "Trending", source: "trending", library: "1" }),
  everyone("Episodes", { title: "Trending", source: "trending", media_type: "episode" }),
  everyone("Nothing there", { title: "Trending", source: "trending" }, { titles: [] }),
];

const LAYOUTS = [
  library("Carousel", { title: "Recently added" }),
  library("Featured", { title: "New on Silo", layout: "featured", show_rating: true, show_runtime: true }),
  library("Grid", { title: "All movies", layout: "grid", source: "library", library: "1", limit: 9 }),
  library("List", { title: "Library", layout: "list", source: "library", sort: "title", show_rating: true, show_genres: true, show_runtime: true }),
];

const SHELVES = [
  library("Continue watching", { title: "Continue watching", source: "continue_watching" }),
  library("The same, without spoilers", { title: "Continue watching", source: "continue_watching", hide_spoilers: true }),
  library("One title", { source: "next_up", title: "Up next" }),
  library("One title, featured", { source: "next_up", layout: "featured" }),
  library("Featured, spoilers hidden", { source: "next_up", layout: "featured", hide_spoilers: true }),
  library("Only posters", { show_title: false, new_badge_days: 0, show_watched: false, show_progress: false }),
  library("Every fact", { show_rating: true, show_runtime: true, show_genres: true }),
  library("Three columns, a tap does nothing", { layout: "grid", columns: 3, limit: 6, tap_action: "none" }),
  library("Search field", { show_search: true, title: "Library", source: "favorites" }),
];

/** Type into the search field. */
const searches = (query) => (card) => {
  const input = card.shadowRoot.querySelector(".search-input");
  input.value = query;
  input.dispatchEvent(new Event("input"));
};

const LIBRARY_STATES = [
  library("Loading", {}, { delay: Infinity }),
  library("Loading, featured", { layout: "featured" }, { delay: Infinity }),
  library("Loading, list", { layout: "list" }, { delay: Infinity }),
  library("Nothing there", { title: "Favorites", source: "favorites" }, { titles: [] }),
  library("empty: hide", { empty: "hide" }, { titles: [] }),
  library("Found", { show_search: true, title: "Library" }, {}, searches("the")),
  library("Not found", { show_search: true }, {}, searches("zeppelin")),
  library("Pictures that do not load", {}, { brokenPictures: true }),
  library("A further page failed", { layout: "grid", limit: 6 }, { failMore: true }, (card) =>
    setTimeout(() => card.shadowRoot.querySelector(".foot .text-button").click(), 600),
  ),
  { ...library("No entity chosen", { entity: "" }) },
  ...["not_found", "unauthorized", "not_in_silo", "not_supported", "invalid_format", "unknown_error", "unknown_command"].map((error) =>
    library(`Error: ${error}`, { title: "Library" }, { error }),
  ),
];

/**
 * Open the details of the title at `index`. A dialog lies over the whole page,
 * so the page shows it in place of the cards.
 */
const opensDetails = (index, after) => (card) =>
  setTimeout(() => {
    card.shadowRoot.querySelectorAll(".tile, .hero")[index].click();
    if (after) setTimeout(() => after(card), 600);
  }, 500);

const BOTH = [
  { theme: "light", language: "en" },
  { theme: "dark", language: "sl" },
];

function show(id, title, text, cases, looks = BOTH) {
  const row = section(id, title, text);
  if (row) for (const look of looks) stage(row, look, cases);
}

show("states", "Now playing: states", "The card with its default options.", STATES);
show("options", "Now playing: options", "Every row at once, and hardly any.", FULL);
show("cover", "Now playing: cover", "The poster fills the card.", COVER);
show("messages", "Now playing: answers to a message", "The page sends a message on every card.", ANSWERS);
show("watching", "Who is watching", "One row per screen.", WATCHERS);
show(
  "stream-details",
  "Stream details",
  "What the dialog of a player shows below its controls. The dialog is Home Assistant's own.",
  STREAMS,
  [...BOTH.map((look) => ({ ...look, width: 392 })), { width: 532 }, { width: 280, dir: "rtl" }],
);
show(
  "wide",
  "On a wall tablet",
  "The same cards 1024 px wide.",
  [
    STATES[0],
    { ...FULL[0], home: shows("playing", LONG_EPISODE, TECHNICAL) },
    STATES[3],
    { ...COVER[0], config: { ...EVERYTHING, layout: "cover", show_message: false } },
    COVER[1],
    WATCHERS[2],
    { ...WATCHERS[3], config: { title: "Who is watching", show_controls: true } },
    WATCHERS[1],
    STATES[8],
  ],
  BOTH.map((look) => ({ ...look, width: 1024 })),
);
show(
  "medium",
  "Half a dashboard",
  "Two columns of a section, 520 px.",
  [STATES[0], FULL[0], COVER[0], WATCHERS[3]],
  BOTH.map((look) => ({ ...look, width: 520 })),
);
show(
  "narrow",
  "A very narrow column",
  "240 px, less than any default dashboard gives a card.",
  [STATES[2], { ...FULL[0] }, STATES[5], { ...WATCHERS[2] }, WATCHERS[3], WATCHERS[5]],
  BOTH.map((look) => ({ ...look, width: 240 })),
);
show(
  "rtl",
  "Right to left",
  "The page runs from right to left, with a Hebrew and an English title.",
  [
    { label: "Hebrew title", home: shows("playing", { ...EPISODE, media_series_title: "הנמל", media_title: "שפל" }), config: EVERYTHING },
    STATES[2],
    WATCHERS[2],
    WATCHERS[3],
  ],
  [{ theme: "light", language: "en", dir: "rtl" }],
);

show("library", "Library: layouts", "A shelf of titles, as one profile sees them.", LAYOUTS);
show("library-options", "Library: options", "What can be on a shelf and on a title.", SHELVES);
show(
  "library-everyone",
  "Library: with any key",
  "The entity of the library in place of a player, which only a key with more rights brings.",
  EVERYONE,
);
show("library-trending", "Library: trending", "In the order of the list, without a filter.", TRENDING);
show("library-states", "Library: states", "Waiting, nothing there, and every way to fail.", LIBRARY_STATES);
show(
  "library-wide",
  "Library on a wall tablet",
  "The layouts 1024 px wide.",
  LAYOUTS,
  BOTH.map((look) => ({ ...look, width: 1024 })),
);
show(
  "library-medium",
  "Library, half a dashboard",
  "520 px.",
  [...LAYOUTS, SHELVES[3]],
  BOTH.map((look) => ({ ...look, width: 520 })),
);
show(
  "library-narrow",
  "Library in a very narrow column",
  "240 px.",
  [...LAYOUTS, LIBRARY_STATES[11], SHELVES[8]],
  BOTH.map((look) => ({ ...look, width: 240 })),
);
show(
  "library-rtl",
  "Library, right to left",
  "The page runs from right to left.",
  [...LAYOUTS, SHELVES[0], SHELVES[8]],
  [{ theme: "light", language: "en", dir: "rtl" }],
);

/** Press "Play on ...", the first button of the details. */
const plays = (card) => card.shadowRoot.querySelector(".action").click();

/* Dialogs cover the page, so each has an address of its own: ?details=movie&look=dark */
const DETAILS = {
  movie: library("Details of a movie", { script: "script.movie_night" }, {}, opensDetails(0)),
  series: library("Details of a series", {}, {}, opensDetails(1, (card) =>
    card.shadowRoot.querySelectorAll(".season-head")[0].click(),
  )),
  episode: library("Details of an episode", { source: "continue_watching" }, {}, opensDetails(0)),
  spoiler: library("Details without spoilers", { source: "continue_watching", hide_spoilers: true }, {}, opensDetails(0)),
  readonly: library("A key that may not write", {}, { writes: false, tvs: 0 }, opensDetails(4)),
  tvs: library("A choice of TVs", { script: "script.movie_night" }, { tvs: 3 }, opensDetails(0, plays)),
  starting: library("Starting on a TV", {}, { answer: "waiting" }, opensDetails(0, plays)),
  refused: library("A TV that did not start", {}, { answer: "refused" }, opensDetails(0, plays)),
  denied: library("A user who may not write", {}, { failWrites: "unauthorized", tvs: 0 }, opensDetails(3, (card) =>
    card.shadowRoot.querySelector(".action:not([hidden])").click(),
  )),
};
const details = params.get("details");
/* What a phone keeps for its clock and its edges, as Home Assistant tells it: &insets=59,0,34,0 */
(params.get("insets") ?? "").split(",").forEach((size, index) => {
  const side = ["top", "right", "bottom", "left"][index];
  if (size) document.documentElement.style.setProperty(`--safe-area-inset-${side}`, `${size}px`);
});
if (!ONLY || details) {
  const row = section(
    details ? (ONLY ?? "details") : "library-details",
    "Library: details",
    "A dialog covers the page. Each opens one.",
  );
  const links = element("p");
  for (const name of Object.keys(DETAILS)) {
    for (const look of ["light", "dark"]) {
      const link = element("a", "", `${name}, ${look}`);
      link.href = `?only=library-details&details=${name}&look=${look}`;
      links.append(link, " · ");
    }
  }
  row.before(links);
  if (details) {
    const theme = params.get("look") ?? "light";
    const look = { theme, language: theme === "dark" ? "sl" : "en", dir: params.get("dir") ?? "ltr" };
    stage(row, look, [DETAILS[details]]);
  }
}

/* The editor, connected to a card. */
function editor(row, language, type, theme) {
  const node = element("div", `stage ${theme}`);
  node.style.width = "440px";
  const home = new Home({ language, log, library: new LibraryBackend() });
  household(4).fill(home);
  home.addPlayer("ana", "idle", {}, {}, { device: false, name: "Ana" });
  home.addLibrary();
  home.set("script.movie_night", "off", { friendly_name: "Movie night" });
  home.addTv();
  const app = document.createElement("home-assistant");
  app.hass = home.hass;
  // The form asks the app on the page for the language, as in Home Assistant.
  document.querySelector("home-assistant")?.remove();
  document.body.append(app);
  const CardClass = customElements.get(type);
  const form = document.createElement("ha-form");
  const card = document.createElement(type);
  const config = { type: `custom:${type}`, ...CardClass.getStubConfig(home.hass) };
  form.update({ ...CardClass.getConfigForm(), data: config, hass: home.hass });
  card.setConfig(config);
  home.subscribe((hass) => {
    card.hass = hass;
  });
  form.addEventListener("value-changed", (event) => {
    log("config-changed", event.detail.value);
    card.setConfig(event.detail.value);
  });
  const picker = window.customCards.find((entry) => entry.type === type);
  const preview = element("div");
  preview.style.marginBottom = "16px";
  preview.append(card);
  node.append(
    element("p", "stage-name", `${picker.name} · ${picker.description}`),
    preview,
    form,
  );
  row.append(node);
}

const editors = section(
  "editor",
  "Editor and card picker",
  "Drawn with a plain stand-in for Home Assistant's form. Names and descriptions are those of the card picker.",
);
if (editors) {
  for (const { theme, language } of BOTH) {
    editor(editors, language, NOW, theme);
    editor(editors, language, WHO, theme);
    editor(editors, language, LIBRARY, theme);
  }
}

/* The library, to try with a backend that can be made to misbehave. */
const lending = section(
  "library-try",
  "Try the library",
  "Requests appear in the list below. The buttons do what a server might do.",
);
if (lending) {
  const node = element("div", "stage light");
  node.style.width = "min(720px, 100%)";
  const backend = new LibraryBackend({ log, delay: 500 });
  const home = new Home({ log, library: backend });
  const entity = shelf().fill(home);
  const card = document.createElement(LIBRARY);
  card.id = "try-library";
  card.setConfig({ entity, title: "Library", show_search: true, script: "script.movie_night" });
  home.subscribe((hass) => {
    card.hass = hass;
  });
  for (const type of ["hass-notification", "hass-more-info"]) {
    card.addEventListener(type, (event) => log(type, event.detail));
  }
  Object.assign(window, { demoBackend: backend, demoHome: home });
  const buttons = element("p");
  for (const [name, act] of [
    ["The catalog changed", () => backend.change()],
    ["Home Assistant restarted", () => backend.restart()],
    ["Silo stops answering", () => { backend.error = "unknown_error"; }],
    ["Silo answers again", () => { backend.error = undefined; }],
    ["The profile is withdrawn", () => { backend.error = "unauthorized"; backend.change(); }],
  ]) {
    const button = element("button", "", name);
    button.type = "button";
    button.addEventListener("click", act);
    buttons.append(button, " ");
  }
  node.append(card, buttons);
  lending.append(node);
}

/* One home that both cards share, to try the controls. */
const playground = section(
  "try",
  "Try it",
  "Both cards follow the same pretended home. Actions take 0.7 seconds and appear in the list below.",
);
if (playground) {
  const node = element("div", "stage light");
  node.style.setProperty("--card-width", "400px");
  const cards = element("div", "stage-cards");
  cards.style.gridTemplateColumns = "repeat(2, 400px)";
  const home = new Home({ log });
  household(3).fill(home);
  home.addTv();
  for (const [type, config] of [
    [NOW, { ...EVERYTHING, entity: "media_player.ha_silo_tv" }],
    [WHO, { title: "Who is watching", show_controls: true }],
  ]) {
    const card = document.createElement(type);
    card.setConfig(config);
    home.subscribe((hass) => {
      card.hass = hass;
    });
    card.addEventListener("hass-more-info", (event) => log("more-info", event.detail));
    cards.append(card);
  }
  const again = element("button", "", "Start playback again");
  again.type = "button";
  again.addEventListener("click", () => household(3).fill(home));
  node.append(cards, again);
  playground.append(node);
}

document.documentElement.dataset.ready = "true";
