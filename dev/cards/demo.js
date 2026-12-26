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
import "../../custom_components/siloha/frontend/siloha-cards.js";

const NOW = "siloha-now-playing-card";
const WHO = "siloha-who-is-watching-card";
const ONLY = new URLSearchParams(location.search).get("only");

const stages = document.querySelector("#stages");
const contents = document.querySelector("#contents");
const logList = document.querySelector("#log ol");

await Promise.all([customElements.whenDefined(NOW), customElements.whenDefined(WHO)]);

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

/** A piece of dashboard: one theme, one language, one card width. */
function stage(row, { theme = "light", width = 360, dir = "ltr", language = "en" }, cases) {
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
  const house = new Home({ language, log, answer: home.answer });
  const entity = home.fill(house);
  const card = document.createElement(type);
  card.setConfig({ type: `custom:${type}`, ...(entity && { entity }), ...config });
  house.subscribe((hass) => {
    card.hass = hass;
  });
  card.addEventListener("hass-more-info", (event) => log("more-info", event.detail));
  box.append(card);
  if (card.hidden) box.append(element("p", "hidden-note", "(the card has hidden itself)"));
  // Once the card is on the page: a form outside of it cannot be sent.
  if (then) queueMicrotask(() => then(card));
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
  ["Failed, with the reason", "failed"],
  ["Refused by Home Assistant (with its toast)", "refused"],
  ["On its way", "waiting"],
].map(([label, answer]) => ({
  label,
  config: { show_message: true, show_poster: false, show_device: false, show_controls: false },
  home: { ...shows("playing", MOVIE), answer },
  then: sendsMessage,
}));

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

/* The editor, connected to a card. */
function editor(row, language, type, theme) {
  const node = element("div", `stage ${theme}`);
  node.style.width = "440px";
  const home = new Home({ language, log });
  household(4).fill(home);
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
  const { schema, computeLabel, computeHelper } = CardClass.getConfigForm();
  form.update({ schema, computeLabel, computeHelper, data: config, hass: home.hass });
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
  }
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
    [NOW, { ...EVERYTHING, entity: "media_player.siloha_tv" }],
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
