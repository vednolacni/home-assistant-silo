import assert from "node:assert/strict";
import test from "node:test";

const MODULE = new URL(
  "../../custom_components/ha_silo/frontend/more-info.js",
  import.meta.url,
).href;
const PLAYER = "media_player.ha_silo_tv";
const DETAILS = "ha-silo-stream-details";

/** As much of a shadow root as the module uses. */
class Root {
  constructor() {
    this.children = [];
  }

  get lastElementChild() {
    return this.children.at(-1) ?? null;
  }

  append(child) {
    child.remove?.();
    this.children.push(child);
    child.remove = () => {
      this.children = this.children.filter((other) => other !== child);
    };
  }

  get names() {
    return this.children.map((child) => child.name);
  }
}

/** As much of Lit as the module uses, in a dialog that draws the controls. */
function contentClass() {
  return class Content {
    static addInitializer(initializer) {
      (this.initializers ??= []).push(initializer);
    }

    constructor() {
      this.renderRoot = new Root();
      this.controllers = new Set();
      this.constructor.initializers?.forEach((initializer) => initializer(this));
    }

    addController(controller) {
      this.controllers.add(controller);
    }

    requestUpdate() {
      if (this.renderRoot.children.length) this.update({});
    }

    removeController(controller) {
      this.controllers.delete(controller);
    }

    /** Take new properties. `redraw` is a change that makes Lit start over. */
    update({ redraw = false, ...properties }) {
      Object.assign(this, properties);
      if (redraw || !this.renderRoot.children.length) {
        for (const child of [...this.renderRoot.children]) child.remove();
        this.renderRoot.append({ name: "controls" });
      }
      this.controllers.forEach((controller) => controller.hostUpdated());
    }
  };
}

/** A registry that has the dialog's element, and that of the details from the start. */
function registryWith(Content, details = Promise.resolve()) {
  return {
    whenDefined: (name) => (name === DETAILS ? details : Promise.resolve()),
    get: () => Content,
  };
}

const settled = () => new Promise((resolve) => setTimeout(resolve));

const player = (state, more = {}) => ({ entity_id: PLAYER, state, attributes: {}, ...more });
const HASS = {
  states: {},
  entities: { [PLAYER]: { platform: "ha_silo", device_id: "tv" } },
  devices: { tv: {} },
};

/** Run with a page in which elements are plain objects, and collect the warnings. */
async function onPage(run, { app } = {}) {
  const before = [globalThis.document, console.warn];
  const warnings = [];
  globalThis.document = {
    querySelector: () => app ?? null,
    createElement: (name) => ({ name }),
  };
  console.warn = (...parts) => warnings.push(parts.join(" "));
  try {
    await run(warnings);
  } finally {
    [globalThis.document, console.warn] = before;
  }
}

/** A dialog of a page that has the module. */
async function dialog(Content = contentClass()) {
  const { followMoreInfo } = await import(MODULE);
  await followMoreInfo(registryWith(Content));
  return open(Content);
}

/** Open a dialog. Lit draws it later, and by then the module has seen it. */
async function open(Content) {
  const content = new Content();
  await settled();
  return content;
}

test("a player of ha-silo that plays gets its details below the controls", () =>
  onPage(async () => {
    const content = await dialog();
    for (const state of ["playing", "paused"]) {
      const stateObj = player(state);
      content.update({ hass: HASS, stateObj });
      assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
      const details = content.renderRoot.lastElementChild;
      assert.equal(details.hass, HASS);
      assert.equal(details.stateObj, stateObj);
    }
  }));

test("the details go when nothing plays, and come back", () =>
  onPage(async () => {
    const content = await dialog();
    content.update({ hass: HASS, stateObj: player("playing") });
    const details = content.renderRoot.lastElementChild;
    for (const state of ["idle", "unavailable", "unknown"]) {
      content.update({ stateObj: player(state) });
      assert.deepEqual(content.renderRoot.names, ["controls"], state);
    }
    content.update({ stateObj: undefined });
    assert.deepEqual(content.renderRoot.names, ["controls"]);
    content.update({ stateObj: player("playing") });
    assert.equal(content.renderRoot.lastElementChild, details);
  }));

test("the details stay last when Home Assistant draws again", () =>
  onPage(async () => {
    const content = await dialog();
    content.update({ hass: HASS, stateObj: player("playing") });
    content.update({ redraw: true });
    assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
    content.renderRoot.append({ name: "members" });
    content.update({});
    assert.deepEqual(content.renderRoot.names, ["controls", "members", DETAILS]);
  }));

test("other entities keep their dialog", () =>
  onPage(async () => {
    const content = await dialog();
    const hass = {
      ...HASS,
      entities: {
        ...HASS.entities,
        "media_player.living_room": { platform: "cast" },
        "sensor.ha_silo_active_streams": { platform: "ha_silo" },
      },
    };
    for (const id of [
      "media_player.living_room",
      "sensor.ha_silo_active_streams",
      "media_player.not_in_the_registry",
    ]) {
      const entry = { entity_id: PLAYER, platform: "ha_silo" };
      content.update({ hass, stateObj: player("playing"), entry });
      assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
      // Moving on to another entity, the dialog has the entry of the one before.
      content.update({ stateObj: player("playing", { entity_id: id }) });
      assert.deepEqual(content.renderRoot.names, ["controls"], id);
    }
  }));

test("there are no details before the list of all entities is there", () =>
  onPage(async () => {
    const content = await dialog();
    content.update({ hass: { ...HASS, entities: null }, stateObj: player("playing") });
    assert.deepEqual(content.renderRoot.names, ["controls"]);
    content.update({ hass: HASS });
    assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
  }));

test("the app has the house when the dialog does not hand it over", () =>
  onPage(
    async () => {
      const content = await dialog();
      content.update({ stateObj: player("playing") });
      assert.equal(content.renderRoot.lastElementChild.hass, HASS);
    },
    { app: { hass: HASS } },
  ));

test("a dialog that is faster than the details gets them later", () =>
  onPage(async () => {
    const { followMoreInfo } = await import(MODULE);
    const Content = contentClass();
    const loading = Promise.withResolvers();
    await followMoreInfo(registryWith(Content, loading.promise));
    const content = await open(Content);
    content.update({ hass: HASS, stateObj: player("playing") });
    assert.deepEqual(content.renderRoot.names, ["controls"]);
    loading.resolve();
    await settled();
    assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
  }));

test("two copies of the module add the details once", () =>
  onPage(async () => {
    const Content = contentClass();
    const copy = await import(`${MODULE}?copy`);
    const content = await dialog(Content);
    await copy.followMoreInfo(registryWith(Content));
    assert.equal(Content.initializers.length, 1);
    content.update({ hass: HASS, stateObj: player("playing") });
    assert.deepEqual(content.renderRoot.names, ["controls", DETAILS]);
  }));

test("an element that is built another way is left alone", () =>
  onPage(async (warnings) => {
    const { followMoreInfo } = await import(MODULE);
    class Plain {}
    await followMoreInfo(registryWith(Plain));
    await followMoreInfo(registryWith(undefined));
    // One that has the first half of what Lit offers, and not the second.
    class Half {
      static addInitializer(initializer) {
        this.initializer = initializer;
      }
    }
    await followMoreInfo(registryWith(Half));
    await Half.initializer(new Half());
    assert.deepEqual(warnings, []);
  }));

test("an error costs the details of that dialog and nothing else", () =>
  onPage(async (warnings) => {
    const Content = contentClass();
    const content = await dialog(Content);
    content.update({ hass: HASS, stateObj: player("playing") });
    Object.defineProperty(content.renderRoot.lastElementChild, "stateObj", {
      set() {
        throw new Error("no such thing");
      },
    });
    content.update({ stateObj: player("paused") });
    content.update({ stateObj: player("playing") });
    assert.deepEqual(content.renderRoot.names, ["controls"]);
    assert.equal(warnings.length, 1);
    assert.match(warnings[0], /^ha-silo: .*no such thing/);

    const next = await open(Content);
    next.update({ hass: HASS, stateObj: player("playing") });
    assert.deepEqual(next.renderRoot.names, ["controls", DETAILS]);
  }));
