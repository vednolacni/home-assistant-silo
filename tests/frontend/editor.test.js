import assert from "node:assert/strict";
import test from "node:test";

import { libraryForm } from "../../custom_components/ha_silo/frontend/editor.js";

const LIBRARY = "event.ha_silo_library";
const ANA = "media_player.ha_silo_ana";

/** Let everything that waits for a promise go on. */
const settle = async () => {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

/** A home with ha-silo in it. `answers` has what each command brings. */
function house(answers = {}) {
  const all = {
    profiles: () => ({
      profiles: [
        { id: "p1", name: "Marta", default: true },
        { id: "p2", name: "Ines", default: false },
      ],
    }),
    overview: ({ profile = "the default" }) => ({
      libraries: [{ id: "1", name: `Movies of ${profile}` }],
    }),
    ...answers,
  };
  const sent = [];
  const own = (more) => ({ platform: "ha_silo", device_id: "server", ...more });
  return {
    sent,
    language: "en",
    connection: {
      sendMessagePromise: async (message) => {
        sent.push(message);
        return all[message.type.replace("ha_silo/library/", "")](message);
      },
    },
    devices: { server: { entry_type: "service" }, tv: {} },
    entities: {
      [ANA]: own({ name: "Ana" }),
      "media_player.ha_silo_bor": own({ name: "Bor", hidden: true }),
      "media_player.ha_silo_tv": { platform: "ha_silo", device_id: "tv" },
      "event.ha_silo_playback": own({ translation_key: "playback" }),
      [LIBRARY]: own({ translation_key: "library" }),
      "media_player.other": { platform: "cast", device_id: "x" },
    },
  };
}

/** The fields of a form, also those within its grids and groups. */
const fields = (schema) =>
  schema.flatMap((entry) => (entry.schema ? fields(entry.schema) : [entry]));

/** Open the form as Home Assistant does, and hand over the configuration. */
async function withForm(hass, run) {
  const before = globalThis.document;
  globalThis.document = { querySelector: () => ({ hass }) };
  try {
    const form = libraryForm();
    const { schema } = form;
    const field = (name) => fields(schema).find((entry) => entry.name === name);
    await run({
      schema,
      field,
      options: (name) =>
        field(name).selector.select.options.map((option) => [option.value, option.label]),
      set: async (config) => {
        form.assertConfig(config);
        await settle();
      },
      form,
    });
  } finally {
    globalThis.document = before;
  }
}

test("only entities that have a library can be chosen", () =>
  withForm(house(), async ({ field, set }) => {
    const listed = () => field("entity").selector.entity.include_entities;
    assert.deepEqual(listed(), [LIBRARY, ANA]);
    const selector = field("entity").selector;
    await set({ entity: ANA });
    assert.equal(field("entity").selector, selector);
    // One that cannot be used stays in sight, or the field would look empty.
    await set({ entity: "media_player.ha_silo_tv" });
    assert.deepEqual(listed(), [LIBRARY, ANA, "media_player.ha_silo_tv"]);
  }));

test("a profile can be chosen for the entity of the library only", () =>
  withForm(house(), async ({ schema, field, form, set }) => {
    const names = () => fields(schema).map((entry) => entry.name);
    const places = [...schema];
    assert.equal(names().includes("profile"), false);
    await set({ entity: LIBRARY });
    assert.deepEqual(names().slice(0, 3), ["entity", "profile", "title"]);
    assert.equal(form.computeLabel(field("profile")), "Profile");
    assert.match(form.computeHelper(field("profile")), /^Leave empty/);
    // Home Assistant keeps a group open by its place in the form.
    assert.equal(schema.length, places.length);
    for (const [place, entry] of places.entries()) assert.equal(schema[place], entry);
    const count = names().length;
    await set({ entity: LIBRARY, title: "Movies" });
    assert.equal(names().length, count);
    await set({ entity: ANA });
    assert.equal(names().includes("profile"), false);
    assert.equal(names().length, count - 1);
    await set({});
    assert.equal(names().includes("profile"), false);
  }));

test("the profiles are named, and the one that applies without a choice is marked", () =>
  withForm(house(), async ({ options, set }) => {
    await set({ entity: LIBRARY });
    assert.deepEqual(options("profile"), [["p1", "Marta (default)"], ["p2", "Ines"]]);
    await set({ entity: LIBRARY, profile: "p2" });
    assert.deepEqual(options("profile"), [["p1", "Marta (default)"], ["p2", "Ines"]]);
    // Somebody wrote the name. It is the same profile and not one more.
    await set({ entity: LIBRARY, profile: "ines" });
    assert.deepEqual(options("profile"), [["p1", "Marta (default)"], ["ines", "Ines"]]);
    await set({ entity: LIBRARY, profile: "gone" });
    assert.deepEqual(options("profile").at(-1), ["gone", "gone"]);
    // Empty in YAML.
    await set({ entity: LIBRARY, profile: null });
    assert.deepEqual(options("profile"), [["p1", "Marta (default)"], ["p2", "Ines"]]);
    await assert.rejects(set({ entity: LIBRARY, profile: { id: 1 } }), /profile/);
  }));

test("the libraries are those of the chosen profile", () => {
  const hass = house();
  return withForm(hass, async ({ options, set }) => {
    const asked = (command) =>
      hass.sent.filter(({ type }) => type.endsWith(command)).map(({ type, ...rest }) => rest);
    await set({ entity: LIBRARY, library: "7" });
    // A choice is kept, even if nobody knows its name.
    assert.deepEqual(options("library"), [["1", "Movies of the default"], ["7", "7"]]);
    await set({ entity: LIBRARY, library: "1", profile: "p2" });
    assert.deepEqual(options("library"), [["1", "Movies of p2"]]);
    await set({ entity: LIBRARY, library: "1", profile: "p2", title: "Movies" });
    await set({ entity: ANA, library: "1", profile: "p2" });
    assert.deepEqual(asked("overview"), [
      { entity_id: LIBRARY },
      { entity_id: LIBRARY, profile: "p2" },
      { entity_id: ANA },
    ]);
    assert.deepEqual(asked("profiles"), [{ entity_id: LIBRARY }]);
  });
});

test("the libraries of one profile are not offered for another", () => {
  const overview = ({ profile }) => {
    if (profile) throw { code: "unauthorized" };
    return { libraries: [{ id: "1", name: "Movies" }] };
  };
  return withForm(house({ overview }), async ({ options, set }) => {
    await set({ entity: LIBRARY });
    assert.deepEqual(options("library"), [["1", "Movies"]]);
    await set({ entity: LIBRARY, profile: "p2" });
    assert.deepEqual(options("library"), []);
  });
});

test("an answer that comes late belongs to nobody, and a failure costs no choice", () => {
  const { promise, resolve } = Promise.withResolvers();
  const hass = house({
    overview: async ({ entity_id: entity }) => {
      if (entity === ANA) throw { code: "not_supported" };
      return promise;
    },
  });
  return withForm(hass, async ({ options, set }) => {
    await set({ entity: LIBRARY });
    await set({ entity: ANA, library: "2" });
    resolve({ libraries: [{ id: "1", name: "Movies" }] });
    await settle();
    assert.deepEqual(options("library"), [["2", "2"]]);
  });
});
