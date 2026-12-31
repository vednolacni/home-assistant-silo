import assert from "node:assert/strict";
import test from "node:test";

const MODULE = new URL(
  "../../custom_components/ha_silo/frontend/stream-details.js",
  import.meta.url,
).href;

/** As much of a page as the element uses. */
class Node {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.hidden = false;
    this.text = "";
  }

  get lastChild() {
    return this.children.at(-1) ?? null;
  }

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(text) {
    this.text = text;
    this.children = [];
  }

  append(...children) {
    for (const child of children) {
      child.parent = this;
      this.children.push(child);
    }
  }

  appendChild(child) {
    this.append(child);
    return child;
  }

  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
  }

  remove() {
    this.parent.children = this.parent.children.filter((child) => child !== this);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  attachShadow() {
    this.shadowRoot = new Node("#shadow-root");
    return this.shadowRoot;
  }
}

/** Run with such a page. Another test may have loaded the module without one. */
async function onPage(run) {
  const before = [globalThis.HTMLElement, globalThis.document];
  globalThis.HTMLElement = Node;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  try {
    const { StreamDetails } = await import(`${MODULE}?drawn`);
    await run(new StreamDetails());
  } finally {
    [globalThis.HTMLElement, globalThis.document] = before;
  }
}

const house = (language) => ({ language, locale: { language, number_format: "language" } });
const HASS = house("en");

const DIRECT = {
  play_method: "direct",
  resolution: "2160p",
  video_height: 1606,
  video_codec: "hevc",
  audio_codec: "truehd",
  audio_channels: 8,
  bitrate_kbps: 62000,
  stream_location: "local",
  device: "Living room TV",
  client: "Silo for Android TV",
  user: "family",
  profile: "Ana",
  session_count: 1,
};
const CONVERTED = {
  ...DIRECT,
  play_method: "transcode",
  play_method_reasons: ["resolution_limit", "audio_codec_unsupported"],
  transcode_resolution: "804p",
  transcode_video_codec: "h264",
  transcode_audio_codec: "aac",
  transcode_audio_channels: 2,
  bitrate_kbps: 8200,
  stream_location: "remote",
};
const playing = (attributes) => ({
  entity_id: "media_player.ha_silo_tv",
  state: "playing",
  attributes,
});

const parts = (element) => {
  const [style, details] = element.shadowRoot.children;
  assert.equal(style.tag, "style");
  const [badges, rows, note] = details.children;
  return { details, badges, rows, note };
};

/** What somebody sees of the element. */
function shown(element) {
  if (element.hidden) return null;
  const { details, badges, rows, note } = parts(element);
  const texts = (node) =>
    node.children.map((child) => child.textContent.replace(/[\u00a0\u202f]/g, " "));
  const lines = {};
  for (let index = 0; index < rows.children.length; index += 2) {
    lines[rows.children[index].textContent] = texts(rows.children[index + 1]);
  }
  // What is empty and not hidden would still take its share of the space.
  return {
    label: details.getAttribute("aria-label"),
    badges: badges.hidden ? null : texts(badges),
    lines: rows.hidden ? null : lines,
    note: note.hidden ? null : note.textContent,
  };
}

test("a converted stream is shown with both ends and the reasons", () =>
  onPage((element) => {
    element.hass = HASS;
    element.stateObj = playing(CONVERTED);
    assert.deepEqual(shown(element), {
      label: "Stream details",
      badges: [
        "Transcoding",
        "2160p → 1080p",
        "HEVC → H.264",
        "TrueHD 7.1 → AAC stereo",
        "8.2 Mb/s",
        "Remote",
      ],
      lines: {
        Reason: [
          "The resolution is too high for the device",
          "The device does not support this audio format",
        ],
        Device: ["Living room TV"],
        App: ["Silo for Android TV"],
        User: ["Ana (family)"],
      },
      note: null,
    });
  }));

test("a change of the stream shows, and so does the language", () =>
  onPage((element) => {
    // The other way round than Home Assistant hands them over.
    element.stateObj = playing(CONVERTED);
    element.hass = HASS;
    element.stateObj = playing({ ...DIRECT, session_count: 2 });
    const { badges, lines, note } = shown(element);
    assert.deepEqual(badges, ["Direct play", "2160p", "HEVC", "TrueHD 7.1", "62 Mb/s", "Local"]);
    assert.deepEqual(Object.keys(lines), ["Device", "App", "User"]);
    assert.equal(note, "Showing one of 2 streams");

    element.hass = house("sl");
    assert.equal(shown(element).badges[0], "Neposredno predvajanje");
    assert.deepEqual(Object.keys(shown(element).lines), ["Naprava", "Aplikacija", "Uporabnik"]);
  }));

test("what stays the same is left alone", () =>
  onPage((element) => {
    element.hass = HASS;
    element.stateObj = playing({ ...CONVERTED, media_position: 10 });
    const nodes = () => {
      const { badges, rows } = parts(element);
      return [...badges.children, ...rows.children];
    };
    const before = nodes();
    element.stateObj = playing({ ...CONVERTED, media_position: 20 });
    element.hass = { ...HASS };
    const after = nodes();
    assert.equal(after.length, before.length);
    after.forEach((node, index) => assert.ok(node === before[index]));
  }));

test("the rows stay when only something beside them changes", () =>
  onPage((element) => {
    element.hass = HASS;
    element.stateObj = playing(CONVERTED);
    const before = [...parts(element).rows.children];
    element.stateObj = playing({ ...CONVERTED, bitrate_kbps: 7900, session_count: 2 });
    assert.equal(shown(element).badges[4], "7.9 Mb/s");
    assert.equal(shown(element).note, "Showing one of 2 streams");
    const after = parts(element).rows.children;
    assert.equal(after.length, before.length);
    after.forEach((node, index) => assert.ok(node === before[index]));

    element.stateObj = playing({ ...CONVERTED, device: "Bedroom TV" });
    assert.deepEqual(shown(element).lines.Device, ["Bedroom TV"]);
  }));

test("a stream of which nothing is known shows nothing", () =>
  onPage((element) => {
    element.hass = HASS;
    element.stateObj = playing({ session_count: 1 });
    assert.equal(shown(element), null);
    element.stateObj = playing({ play_method: "remux" });
    assert.deepEqual(shown(element).badges, ["Remux"]);
    assert.equal(shown(element).lines, null);
    element.stateObj = playing({ device: "Living room TV" });
    assert.equal(shown(element).badges, null);
    assert.deepEqual(shown(element).lines, { Device: ["Living room TV"] });
  }));
