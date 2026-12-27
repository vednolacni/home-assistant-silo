/** The forms with which the cards are set up in the dashboard editor. */

import { hassLanguage, translator } from "./i18n.js";
import { LIBRARY_CHOICES, LIBRARY_DEFAULTS, MEDIA_TYPES } from "./library.js";
import { libraryFor } from "./library-api.js";
import { NOW_DEFAULTS, WHO_DEFAULTS } from "./shared.js";

/** Home Assistant gives these forms neither a language nor a connection. The app has both. */
const appHass = () => document.querySelector("home-assistant")?.hass;

function texts() {
  return translator(hassLanguage(appHass()));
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

/** `own` is the prefix of texts that only one card has under a shared name. */
function form(t, schema, own = "edit_") {
  const text = (name) => {
    for (const key of [`${own}${name}`, `edit_${name}`]) {
      const value = t(key);
      if (value !== key) return value;
    }
    return undefined;
  };
  return {
    schema,
    computeLabel: (field) => text(field.name),
    computeHelper: (field) => text(`${field.name}_help`),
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

/**
 * The choice of a library, filled with those the chosen profile can see.
 *
 * A form is made once, but the libraries depend on the player chosen in it. So
 * the field looks them up whenever it is drawn, which Home Assistant does with
 * every change of a state.
 */
class LibraryField {
  constructor() {
    this.name = "library";
    this._found = [];
    this._update();
  }

  /** The configuration as it stands. */
  follow({ entity, library }) {
    if (library !== this._chosen) {
      this._chosen = library;
      this._update();
    }
    if (entity === this._entity) return;
    this._entity = entity;
    this._found = [];
    this._update();
    const connection = appHass()?.connection;
    if (!entity || !connection) return;
    libraryFor(connection, entity)
      .overview()
      .then(
        ({ libraries }) => {
          if (entity !== this._entity) return;
          this._found = libraries;
          this._update();
        },
        // The card beside the form says what is wrong.
        () => {},
      );
  }

  _update() {
    const options = this._found.map(({ id, name }) => ({ value: id, label: name }));
    const chosen = this._chosen ? String(this._chosen) : "";
    // Never lose a choice only because its name is not known (yet).
    if (chosen && !options.some((option) => option.value === chosen)) {
      options.push({ value: chosen, label: chosen });
    }
    // A new object, or Home Assistant would not notice the change.
    this.selector = { select: { mode: "dropdown", options } };
  }
}

const DIRECTION = "siloha_direction";
/** What the choice of a direction means for the option `descending`. */
const DIRECTIONS = { default: undefined, ascending: false, descending: true };

/**
 * The choice between a default, ascending and descending.
 *
 * The option is true, false or not set at all. A switch would show the last two
 * alike, and Home Assistant's own choice knows no value but text. So this field
 * puts that choice on the form and translates. Home Assistant's form makes an
 * element `ha-form-<type>` for a field that has a type and no selector.
 */
class DirectionField extends HTMLElement {
  constructor() {
    super();
    this._inner = document.createElement("ha-selector");
    this.addEventListener("value-changed", (event) => {
      if (event.target === this) return;
      event.stopPropagation();
      const value = DIRECTIONS[event.detail.value];
      this.dispatchEvent(
        new CustomEvent("value-changed", { detail: { value }, bubbles: true, composed: true }),
      );
    });
  }

  connectedCallback() {
    if (!this._inner.isConnected) this.append(this._inner);
  }

  set schema(field) {
    this._schema = field;
    this._inner.selector = field.choice;
  }

  /** Read by the form, to know which option an event is about. */
  get schema() {
    return this._schema;
  }

  set data(value) {
    const known = Object.keys(DIRECTIONS).find((name) => DIRECTIONS[name] === value);
    Object.assign(this._inner, { value: known ?? "default", required: false });
  }

  set hass(hass) {
    this._inner.hass = hass;
  }

  set label(label) {
    this._inner.label = label;
  }

  set helper(helper) {
    this._inner.helper = helper;
  }

  set disabled(disabled) {
    this._inner.disabled = disabled;
  }
}

function directionField(t) {
  const name = `ha-form-${DIRECTION}`;
  if (!customElements.get(name)) customElements.define(name, DirectionField);
  const { selector } = choice(t, "descending", Object.keys(DIRECTIONS));
  return { name: "descending", type: DIRECTION, choice: selector };
}

export function libraryForm() {
  const t = texts();
  const show = (name) => flag(name, LIBRARY_DEFAULTS);
  const pick = (name) => choice(t, name, LIBRARY_CHOICES[name]);
  const amount = (name, min, max) => ({
    name,
    default: LIBRARY_DEFAULTS[name],
    selector: { number: { min, max, mode: "box" } },
  });
  const library = new LibraryField();
  return {
    ...form(
      t,
      [
        { name: "entity", required: true, selector: { entity: { filter: silohaPlayers } } },
        { name: "title", selector: { text: {} } },
        grid(pick("source"), pick("layout")),
        library,
        grid(choice(t, "media_type", ["all", ...MEDIA_TYPES]), amount("limit", 1, 100)),
        group(
          t,
          "order",
          "mdi:sort",
          grid(pick("filter"), pick("sort")),
          directionField(t),
        ),
        group(
          t,
          "content",
          "mdi:text-short",
          grid(
            show("show_title"),
            show("show_year"),
            show("show_rating"),
            show("show_runtime"),
            show("show_genres"),
            show("show_progress"),
            show("show_watched"),
            show("show_now_playing"),
          ),
          show("hide_spoilers"),
          grid(amount("new_badge_days", 0, 90), amount("columns", 1, 20)),
        ),
        group(
          t,
          "behaviour",
          "mdi:gesture-tap",
          show("show_search"),
          grid(pick("tap_action"), pick("empty")),
          { name: "script", selector: { entity: { filter: { domain: "script" } } } },
        ),
      ],
      "edit_library_",
    ),
    // Home Assistant calls this with every version of the configuration.
    assertConfig: (config) => library.follow(config ?? {}),
  };
}
