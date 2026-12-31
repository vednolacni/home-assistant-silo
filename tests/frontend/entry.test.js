import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

const FRONTEND = new URL("../../custom_components/ha_silo/frontend/", import.meta.url);
const ENTRY = new URL("ha-silo-cards.js", FRONTEND);

/** As much of a registry as the entry module uses. */
class Registry {
  constructor() {
    this.cards = new Map();
    this.waiting = new Map();
  }

  get(name) {
    return this.cards.get(name);
  }

  define(name, card) {
    assert.ok(!this.cards.has(name), `${name} defined twice`);
    this.cards.set(name, card);
    this.waiting.get(name)?.resolve();
  }

  whenDefined(name) {
    if (!this.waiting.has(name)) this.waiting.set(name, Promise.withResolvers());
    if (this.cards.has(name)) this.waiting.get(name).resolve();
    return this.waiting.get(name).promise;
  }
}

test("the cards are defined once, in the registry the app leaves behind", async () => {
  const early = new Registry();
  const final = new Registry();
  globalThis.HTMLElement = class {};
  globalThis.document = { querySelector: () => null };
  globalThis.window = { customElements: early };

  const first = import(`${ENTRY.href}?first`);
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(early.cards.size, 0);
  assert.deepEqual(
    window.customCards.map((card) => [card.type, card.preview]),
    [
      ["ha-silo-now-playing-card", true],
      ["ha-silo-who-is-watching-card", true],
      ["ha-silo-library-card", true],
    ],
  );
  assert.equal(window.customCards[0].name, "ha-silo: now playing");

  // Offered for an entity of somebody's choice: a device has no library.
  const hass = {
    entities: {
      "media_player.ha_silo_ana": { platform: "ha_silo", name: "Ana" },
      "media_player.ha_silo_tv": { platform: "ha_silo" },
      "media_player.other": { platform: "cast" },
      "event.ha_silo_library": { platform: "ha_silo", translation_key: "library" },
      "event.ha_silo_playback": { platform: "ha_silo", translation_key: "playback" },
      "event.other": { platform: "other", translation_key: "library" },
    },
  };
  const offered = (entityId) =>
    window.customCards
      .map((card) => card.getEntitySuggestion?.(hass, entityId))
      .filter(Boolean)
      .map(({ config }) => {
        assert.equal(config.entity, entityId);
        return config.type;
      });
  assert.deepEqual(offered("media_player.ha_silo_ana"), [
    "custom:ha-silo-now-playing-card",
    "custom:ha-silo-library-card",
  ]);
  assert.deepEqual(offered("media_player.ha_silo_tv"), ["custom:ha-silo-now-playing-card"]);
  assert.deepEqual(offered("media_player.other"), []);
  assert.deepEqual(offered("event.ha_silo_library"), ["custom:ha-silo-library-card"]);
  assert.deepEqual(offered("event.ha_silo_playback"), []);
  assert.deepEqual(offered("event.other"), []);

  // What the app does on Home Assistant 2026.6: a new registry, whose elements
  // also become known to the one it replaces.
  window.customElements = final;
  final.define("home-assistant", class {});
  early.define("home-assistant", class {});
  await first;
  assert.deepEqual([...early.cards.keys()], ["home-assistant"]);
  assert.deepEqual(
    [...final.cards.keys()],
    [
      "home-assistant",
      "ha-silo-now-playing-card",
      "ha-silo-who-is-watching-card",
      "ha-silo-library-card",
      // No card, and not offered as one. It goes into a dialog of Home Assistant.
      "ha-silo-stream-details",
    ],
  );

  // The same file under a second address, as a resource added by hand.
  await import(`${ENTRY.href}?second`);
  assert.equal(final.cards.size, 5);
  assert.equal(window.customCards.length, 3);

  // Home Assistant loads its dialog for an entity when it needs it.
  const initializers = [];
  final.define("more-info-content", class {
    static addInitializer(initializer) {
      initializers.push(initializer);
    }
  });
  await new Promise((resolve) => setTimeout(resolve));
  assert.equal(initializers.length, 1);
});

test("no module writes markup, asks the network or loads foreign code", () => {
  for (const file of readdirSync(FRONTEND)) {
    const source = readFileSync(new URL(file, FRONTEND), "utf8");
    assert.doesNotMatch(source, /innerHTML|outerHTML|insertAdjacentHTML|document\.write/, file);
    assert.doesNotMatch(source, /\bfetch\(|XMLHttpRequest|WebSocket|https?:\/\//, file);
    for (const [, target] of source.matchAll(/(?:from|import\()\s*"([^"]+)"/g)) {
      assert.match(target, /^\.\//, file);
    }
  }
});
