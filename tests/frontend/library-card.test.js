import assert from "node:assert/strict";
import test from "node:test";

import { libraryConfig } from "../../custom_components/ha_silo/frontend/library.js";
import { libraryFor } from "../../custom_components/ha_silo/frontend/library-api.js";

// A card is an element of the page. What is tested here of it needs no page.
globalThis.HTMLElement ??= class {};
const { LibraryCard } = await import("../../custom_components/ha_silo/frontend/library-card.js");

const LIBRARY = "event.ha_silo_library";
const ANA = "media_player.ha_silo_ana";
/** Let everything that waits for a promise go on. */
const settle = async () => {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

/** Home Assistant with the entity of the library, and what it is told. */
function house() {
  const subscribed = [];
  const connection = {
    sendMessagePromise: async () => ({}),
    subscribeMessage: async (_listener, message) => {
      subscribed.push(message);
      return () => {};
    },
    addEventListener() {},
    removeEventListener() {},
  };
  return { subscribed, connection, states: { [LIBRARY]: { state: "unknown" }, [ANA]: { state: "idle" } } };
}

/** A card with its options and its behavior, but nothing to draw on, for the length of a test. */
function cardFor(t, options, hass) {
  const asked = [];
  const card = Object.assign(Object.create(LibraryCard.prototype), {
    asked,
    _config: libraryConfig(options),
    _hass: hass,
    _query: "",
    _list: {},
    _details: { close() {}, refresh() {} },
    _shelf: { ask: (request) => asked.push(request), refresh() {} },
    _measure: () => 200,
    _onChange() {},
  });
  // A card that follows a library holds a timer for hours.
  t.after(() => card._leave());
  return card;
}

test("a card follows the library of the profile that it names", async (t) => {
  const hass = house();
  const card = cardFor(t, { entity: LIBRARY, profile: "Ines" }, hass);
  card._follow();
  assert.equal(card._library, libraryFor(hass.connection, LIBRARY, "Ines"));
  await settle();
  card._config = libraryConfig({ entity: LIBRARY });
  card._follow();
  assert.equal(card._library, libraryFor(hass.connection, LIBRARY));
  await settle();
  // A player stands for its own profile, whatever else is written.
  card._config = libraryConfig({ entity: ANA, profile: "Ines" });
  card._follow();
  assert.equal(card._library, libraryFor(hass.connection, ANA));
  await settle();
  const type = "ha_silo/library/subscribe";
  assert.deepEqual(hass.subscribed, [
    { type, entity_id: LIBRARY, profile: "Ines" },
    { type, entity_id: LIBRARY },
    { type, entity_id: ANA },
  ]);
  assert.deepEqual(
    card.asked.map(({ entity_id: entity, profile }) => [entity, profile]),
    [[LIBRARY, "Ines"], [LIBRARY, undefined], [ANA, undefined]],
  );
});

test("a card subscribes again when ha-silo was away, and only then", async (t) => {
  const hass = house();
  const card = cardFor(t, { entity: LIBRARY }, hass);
  const follow = async (state) => {
    hass.states = { [LIBRARY]: state && { state } };
    card._follow();
    await settle();
    return hass.subscribed.length;
  };
  // The entity has no state until something is added to the library.
  assert.equal(await follow("unknown"), 1);
  assert.equal(await follow("2026-12-30T12:00:00+00:00"), 1);
  assert.equal(await follow("unavailable"), 1);
  assert.equal(await follow("unknown"), 2);
  assert.equal(await follow("unknown"), 2);
});

test("a script is told what the card shows", async (t) => {
  const run = async (options) => {
    const card = cardFor(t, { ...options, script: "script.movie_night" }, house());
    const calls = [];
    card._call = async (...call) => {
      calls.push(call);
      return false;
    };
    await card._runScript({ content_id: "1", title: "Dune" });
    assert.deepEqual(calls[0].slice(0, 3), ["script", "turn_on", "script.movie_night"]);
    return calls[0][3].variables;
  };
  const title = { content_id: "1", title: "Dune" };
  assert.deepEqual(await run({ entity: ANA }), { player: ANA, ...title });
  assert.deepEqual(await run({ entity: LIBRARY, profile: "Ines" }), { profile: "Ines", ...title });
});
