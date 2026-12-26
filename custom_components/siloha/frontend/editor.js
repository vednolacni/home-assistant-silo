/** The forms with which the cards are set up in the dashboard editor. */

import { hassLanguage, translator } from "./i18n.js";
import { NOW_DEFAULTS, WHO_DEFAULTS } from "./shared.js";

/** Home Assistant gives these forms no language, so it is read from the app. */
function texts() {
  return translator(hassLanguage(document.querySelector("home-assistant")?.hass));
}

const silohaPlayers = { integration: "siloha", domain: "media_player" };
/** Domains of things a TV can be switched with. */
const SWITCHABLE = [
  "media_player",
  "switch",
  "remote",
  "input_boolean",
  "light",
  "fan",
  "climate",
  "humidifier",
  "group",
];

const flag = (name, defaults) => ({
  name,
  default: defaults[name],
  selector: { boolean: {} },
});

const choice = (t, name, options) => ({
  name,
  selector: {
    select: {
      mode: "dropdown",
      options: options.map((value) => ({ value, label: t(`edit_${name}_${value}`) })),
    },
  },
});

/** Fields without a group of their own keep the options flat in the YAML. */
const grid = (...schema) => ({ type: "grid", name: "", schema });
const group = (t, name, icon, ...schema) => ({
  type: "expandable",
  name,
  title: t(`edit_${name}`),
  icon,
  flatten: true,
  schema,
});

function form(t, schema) {
  const text = (key) => {
    const value = t(key);
    return value === key ? undefined : value;
  };
  return {
    schema,
    computeLabel: (field) => text(`edit_${field.name}`),
    computeHelper: (field) => text(`edit_${field.name}_help`),
  };
}

export function nowForm() {
  const t = texts();
  const show = (name) => flag(name, NOW_DEFAULTS);
  return form(t, [
    { name: "entity", required: true, selector: { entity: { filter: silohaPlayers } } },
    { name: "title", selector: { text: {} } },
    grid(
      choice(t, "layout", ["horizontal", "cover"]),
      choice(t, "idle", ["compact", "hide"]),
    ),
    group(
      t,
      "content",
      "mdi:text-short",
      grid(
        show("show_poster"),
        show("show_progress"),
        show("show_user"),
        show("show_device"),
        show("show_controls"),
        show("show_technical"),
      ),
      show("show_message"),
    ),
    group(
      t,
      "other_devices",
      "mdi:television",
      { name: "power_entity", selector: { entity: { filter: { domain: SWITCHABLE } } } },
      { name: "volume_entity", selector: { entity: { filter: { domain: "media_player" } } } },
    ),
  ]);
}

export function whoForm() {
  const t = texts();
  const show = (name) => flag(name, WHO_DEFAULTS);
  return form(t, [
    { name: "title", selector: { text: {} } },
    { name: "entities", selector: { entity: { multiple: true, filter: silohaPlayers } } },
    choice(t, "players", ["auto", "devices", "profiles"]),
    grid(
      choice(t, "empty", ["message", "hide"]),
      { name: "max_rows", selector: { number: { min: 1, max: 50, mode: "box" } } },
    ),
    group(
      t,
      "content",
      "mdi:text-short",
      grid(
        show("show_poster"),
        show("show_progress"),
        show("show_controls"),
        show("show_technical"),
      ),
    ),
  ]);
}
