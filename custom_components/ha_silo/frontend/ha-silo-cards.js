/**
 * Entry module of the ha-silo dashboard cards. It also adds the stream details to
 * the dialog that Home Assistant opens for a player of ha-silo.
 *
 * Home Assistant 2026.6 to 2026.10 starts this module alongside its own app,
 * which replaces the registry of custom elements while it loads. A card defined
 * before that is unknown to the dashboards. So the cards wait for the app, and
 * their modules are only loaded then: their classes have to extend the
 * HTMLElement that belongs to the new registry.
 */

import { hassLanguage, translator } from "./i18n.js";
import { followMoreInfo } from "./more-info.js";
import {
  isHaSiloLibrary,
  isHaSiloPlayer,
  isHaSiloProfile,
  LIBRARY_CARD,
  NOW_CARD,
  STREAM_DETAILS,
  WHO_CARD,
} from "./shared.js";

/** Milliseconds after which a page without the app gets the cards all the same. */
const APP_TIMEOUT = 15000;

const ELEMENTS = {
  [NOW_CARD]: async () => (await import("./now-playing-card.js")).NowPlayingCard,
  [WHO_CARD]: async () => (await import("./who-is-watching-card.js")).WhoIsWatchingCard,
  [LIBRARY_CARD]: async () => (await import("./library-card.js")).LibraryCard,
  [STREAM_DETAILS]: async () => (await import("./stream-details.js")).StreamDetails,
};

/** The card picker reads these texts when it opens, so they follow the language. */
function text(key) {
  return translator(hassLanguage(document.querySelector("home-assistant")?.hass))(key);
}

function announce(entry) {
  window.customCards = window.customCards || [];
  if (!window.customCards.some((card) => card.type === entry.type)) {
    window.customCards.push(entry);
  }
}

announce({
  type: NOW_CARD,
  preview: true,
  get name() {
    return text("now_name");
  },
  get description() {
    return text("now_description");
  },
  getEntitySuggestion: (hass, entityId) =>
    isHaSiloPlayer(hass, entityId)
      ? { config: { type: `custom:${NOW_CARD}`, entity: entityId } }
      : null,
});

announce({
  type: WHO_CARD,
  preview: true,
  get name() {
    return text("who_name");
  },
  get description() {
    return text("who_description");
  },
});

announce({
  type: LIBRARY_CARD,
  preview: true,
  get name() {
    return text("library_name");
  },
  get description() {
    return text("library_description");
  },
  getEntitySuggestion: (hass, entityId) =>
    isHaSiloProfile(hass, entityId) || isHaSiloLibrary(hass, entityId)
      ? { config: { type: `custom:${LIBRARY_CARD}`, entity: entityId } }
      : null,
});

async function start() {
  // Before anything is loaded, as a page can open with such a dialog.
  followMoreInfo(window.customElements);
  for (const [name, load] of Object.entries(ELEMENTS)) {
    if (window.customElements.get(name)) continue;
    const element = await load();
    // Looked up again: this file can run twice, under two addresses.
    if (!window.customElements.get(name)) window.customElements.define(name, element);
  }
}

const app = window.customElements.whenDefined("home-assistant");
let timer;
const timeout = new Promise((resolve) => {
  timer = setTimeout(resolve, APP_TIMEOUT);
});

await Promise.race([app, timeout]);
clearTimeout(timer);
await start();
// An app that needed longer than the timeout has a new registry by now.
app.then(start);
