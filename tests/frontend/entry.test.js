import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

const FRONTEND = new URL("../../custom_components/silomatic/frontend/", import.meta.url);
const ENTRY = new URL("silomatic-cards.js", FRONTEND);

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
      ["silomatic-now-playing-card", true],
      ["silomatic-who-is-watching-card", true],
      ["silomatic-library-card", true],
    ],
  );
  assert.equal(window.customCards[0].name, "Silomatic: now playing");

  // Offered for an entity of somebody's choice: a library belongs to a profile.
  const hass = {
    entities: {
      "media_player.silomatic_ana": { platform: "silomatic", name: "Ana" },
      "media_player.silomatic_tv": { platform: "silomatic" },
      "media_player.other": { platform: "cast" },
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
  assert.deepEqual(offered("media_player.silomatic_ana"), [
    "custom:silomatic-now-playing-card",
    "custom:silomatic-library-card",
  ]);
  assert.deepEqual(offered("media_player.silomatic_tv"), ["custom:silomatic-now-playing-card"]);
  assert.deepEqual(offered("media_player.other"), []);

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
      "silomatic-now-playing-card",
      "silomatic-who-is-watching-card",
      "silomatic-library-card",
    ],
  );

  // The same file under a second address, as a resource added by hand.
  await import(`${ENTRY.href}?second`);
  assert.equal(final.cards.size, 4);
  assert.equal(window.customCards.length, 3);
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
