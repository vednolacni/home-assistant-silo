/** The forms with which the cards are set up in the dashboard editor. */

import { hassLanguage, translator } from "./i18n.js";
import {
  chosenProfile,
  LIBRARY_CHOICES,
  LIBRARY_DEFAULTS,
  libraryEntities,
  MEDIA_TYPES,
} from "./library.js";
import { libraryFor } from "./library-api.js";
import { isLibraryEntity, NOW_DEFAULTS, WHO_DEFAULTS } from "./shared.js";

/** Home Assistant gives these forms neither a language nor a connection. The app has both. */
const appHass = () => document.querySelector("home-assistant")?.hass;

function texts() {
  return translator(hassLanguage(appHass()));
}

const haSiloPlayers = { integration: "ha_silo", domain: "media_player" };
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
    { name: "entity", required: true, selector: { entity: { filter: haSiloPlayers } } },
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
    { name: "entities", selector: { entity: { multiple: true, filter: haSiloPlayers } } },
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

/** Home Assistant notices a change by the object, so there is a new one only for a change. */
function setSelector(field, selector) {
  if (JSON.stringify(selector) !== JSON.stringify(field.selector)) field.selector = selector;
}

/** The choice among the entities that have a library. Players of devices have none. */
class EntityField {
  constructor() {
    this.name = "entity";
    this.required = true;
    this.follow();
  }

  follow(chosen) {
    const known = libraryEntities(appHass());
    // Never lose a choice, even if the card cannot do anything with it.
    const all = chosen && !known.includes(chosen) ? [...known, chosen] : known;
    setSelector(this, { entity: { include_entities: all } });
  }
}

/**
 * A choice among what only ha-silo knows.
 *
 * A form is made once, but the answer depends on what is chosen in it. So the
 * field asks when that changes, and calls `onAnswer` as soon as it has the options.
 */
class AskedField {
  /**
   * `ask` reads the options from a library: a `value`, the `label` to show, and
   * a `name` if somebody may have written that instead of the value.
   */
  constructor(name, ask, onAnswer) {
    this.name = name;
    this._ask = ask;
    this._onAnswer = onAnswer;
    this._found = [];
    this.follow();
  }

  /** What is chosen right now, and the library to ask. */
  follow(chosen, library) {
    this._chosen = chosen ? String(chosen) : "";
    if (library !== this._library) {
      this._library = library;
      this._found = [];
      if (library) this._read(library);
    }
    this._update();
  }

  async _read(library) {
    let found;
    try {
      found = await this._ask(library);
    } catch {
      // The card beside the form says what is wrong.
      return;
    }
    if (library !== this._library) return;
    this._found = found;
    this._update();
    this._onAnswer();
  }

  _update() {
    const chosen = this._chosen;
    const written = this._found.some(({ value }) => value === chosen)
      ? undefined
      : this._found.find(({ name }) => name?.toLowerCase() === chosen.toLowerCase());
    const options = this._found.map((option) => ({
      value: option === written ? chosen : option.value,
      label: option.label,
    }));
    // Never lose a choice only because its name is not known (yet).
    if (chosen && !options.some(({ value }) => value === chosen)) {
      options.push({ value: chosen, label: chosen });
    }
    setSelector(this, { select: { mode: "dropdown", options } });
  }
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
  const entities = new EntityField();
  const profiles = new AskedField(
    "profile",
    async (library) =>
      (await library.profiles()).map(({ id, name, isDefault }) => ({
        value: id,
        name,
        label: isDefault ? t("edit_profile_default", { name }) : name,
      })),
    () => redraw(),
  );
  const libraries = new AskedField(
    "library",
    async (library) =>
      (await library.overview()).libraries.map(({ id, name }) => ({ value: id, label: name })),
    () => redraw(),
  );
  // Whose library it is. The fields are one below the other, not side by side.
  const owner = (...shown) => ({ ...grid(...shown), column_min_width: "100%" });
  const schema = [
    owner(entities),
    { name: "title", selector: { text: {} } },
    grid(pick("source"), pick("layout")),
    libraries,
    grid(choice(t, "media_type", ["all", ...MEDIA_TYPES]), amount("limit", 1, 100)),
    group(t, "arrange", "mdi:sort", grid(pick("filter"), pick("sort")), pick("order")),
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
  ];
  /** The element of Home Assistant that shows the form. */
  let editor;
  /**
   * Home Assistant shows a choice before it calls `assertConfig`, and an answer comes
   * later still. By then it looks only at what is another object than before, and at
   * the rest when some state changes, which can take a while in a quiet home.
   */
  function redraw(first = { ...schema[0] }) {
    schema[0] = first;
    if (editor) editor.schema = [...schema];
  }
  return {
    ...form(t, schema, "edit_library_"),
    /** Home Assistant calls this on that element, with every version of the configuration. */
    assertConfig(config) {
      editor = this;
      const { entity, library, profile } = config ?? {};
      const whose = chosenProfile(config ?? {});
      const connection = appHass()?.connection;
      const behind = (name) =>
        entity && connection ? libraryFor(connection, entity, name) : undefined;
      entities.follow(entity);
      libraries.follow(library, behind(whose));
      // A player stands for its profile by itself. Only the library entity leaves a
      // choice, so the field comes and goes. It does so within its grid: Home
      // Assistant tells the groups below apart by their place in the form, and with
      // one place more another group would be open than the one somebody opened.
      const asked = isLibraryEntity(entity);
      if (asked) profiles.follow(profile, behind());
      redraw(asked ? owner(entities, profiles) : owner(entities));
    },
  };
}
