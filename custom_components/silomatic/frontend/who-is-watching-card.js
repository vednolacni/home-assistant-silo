/** One row for every player that plays something. */

import { SilomaticCard } from "./base-card.js";
import {
  foreignLine,
  h,
  icon,
  iconButton,
  Poster,
  setBadges,
  setStateIcon,
  setText,
  StopButton,
} from "./dom.js";
import { whoForm } from "./editor.js";
import {
  activePlayers,
  deviceLabel,
  findPlayers,
  formatDuration,
  oneRowPerStream,
  personLabel,
  playback,
  technicalBadges,
  titleLines,
  transportControls,
  whoConfig,
} from "./shared.js";

/** One player. It keeps its nodes for as long as the player stays in the list. */
class Row {
  constructor(entityId, card) {
    this._card = card;
    this._entityId = entityId;
    this._busy = false;
    this._poster = new Poster();
    this._posterBox = h("span", { class: "poster" }, ...this._poster.nodes);
    this._stateIcon = icon("mdi:play");
    this._stateText = h("span", { class: "sr-only" });
    this._person = foreignLine("person");
    this._device = foreignLine("place");
    this._title = foreignLine("title");
    this._subtitle = foreignLine("subtitle");
    this._badges = h("span", { class: "badges" });
    this._bar = h("span", { class: "bar-fill" });
    this._track = h("span", { class: "bar" }, this._bar);
    this._remaining = h("span", { class: "remaining", dir: "auto" });
    this._progress = h("span", { class: "row-progress" }, this._track, this._remaining);
    this._details = h(
      "button",
      { type: "button", class: "plain row-details", on: { click: () => card._moreInfo(entityId) } },
      this._posterBox,
      h(
        "span",
        { class: "row-text" },
        h(
          "span",
          { class: "eyebrow" },
          this._stateIcon,
          this._stateText,
          this._person.line,
          this._device.line,
        ),
        this._title.line,
        this._subtitle.line,
        this._badges,
        this._progress,
      ),
    );
    this._toggle = iconButton("small", "mdi:pause", () => this._transport(this._action));
    this._stop = new StopButton(
      () => this._transport("stop"),
      (text) => card._say(text),
    );
    this._controls = h("div", { class: "row-controls" }, this._toggle.button, this._stop.button);
    this.element = h("li", { class: "row" }, this._details, this._controls);
  }

  /** Draw the state and return what a screen reader should hear about it. */
  update(stateObj) {
    const card = this._card;
    const config = card._config;
    const t = card._t;
    const { attributes, state } = stateObj;
    this._stateObj = stateObj;

    this._posterBox.hidden = !config.show_poster;
    this._poster.update(config.show_poster ? card._picture(stateObj) : null);
    setStateIcon(this._stateIcon, state);
    this._stateIcon.classList.toggle("quiet-icon", state === "paused");
    setText(this._stateText, `${t(state)}. `);
    const person = personLabel(attributes);
    this._person.set(person ?? deviceLabel(attributes, false) ?? attributes.friendly_name);
    this._device.set(person ? deviceLabel(attributes, false) : null);
    const { title, subtitle } = titleLines(attributes);
    this._title.set(title ?? t("unknown_title"));
    this._subtitle.set(subtitle);
    setBadges(
      this._badges,
      config.show_technical ? technicalBadges(attributes, t, card._numbers) : [],
    );
    this._updateControls();
    this.tick();
    return [t(state), person, title, subtitle].filter(Boolean).join(", ");
  }

  _updateControls() {
    const t = this._card._t;
    const { toggle, stop } = this._card._config.show_controls
      ? transportControls(this._stateObj)
      : { toggle: null, stop: false };
    this._action = toggle;
    this._toggle.update({
      icon: toggle === "resume" ? "mdi:play" : "mdi:pause",
      label: t(toggle ?? "pause"),
      disabled: this._busy,
      hidden: !toggle,
    });
    this._stop.update({
      t,
      hidden: !stop,
      disabled: this._busy,
      session: this._stateObj.attributes.session_id,
    });
    this._controls.hidden = !toggle && !stop;
  }

  tick() {
    const card = this._card;
    const times = card._config.show_progress ? playback(this._stateObj, card._now) : null;
    this._progress.hidden = !times || times.fraction === null;
    if (this._progress.hidden) return;
    this._bar.style.width = `${(times.fraction * 100).toFixed(2)}%`;
    setText(
      this._remaining,
      card._t("time_left", { time: formatDuration(times.remaining, card._t.language) }),
    );
  }

  disarm() {
    this._stop.disarm();
  }

  async _transport(action) {
    const service = { pause: "media_pause", resume: "media_play", stop: "media_stop" }[action];
    if (!service || this._busy) return;
    this._busy = true;
    this._updateControls();
    await this._card._call("media_player", service, this._entityId);
    this._busy = false;
    this._updateControls();
  }
}

export class WhoIsWatchingCard extends SilomaticCard {
  static getConfigForm() {
    return whoForm();
  }

  static getStubConfig() {
    return { players: "auto", empty: "message" };
  }

  constructor() {
    super();
    this._rows = new Map();
    this._followed = [];
    this._heading = h("bdi");
    this._emptyText = h("span", { class: "quiet-text", dir: "auto" });
    this._count = h("span", { class: "count", dir: "auto" });
    this._header.append(this._heading, this._count);
    this._empty = h(
      "div",
      { class: "quiet empty" },
      icon("mdi:sofa-outline"),
      h("span", { class: "quiet-lines" }, this._emptyText),
    );
    this._list = h("ul", { class: "rows", role: "list" });
    this._more = h("div", { class: "more", dir: "auto" });
    this._root.append(this._empty, this._list, this._more);
  }

  getCardSize() {
    return (this._config?.title ? 1 : 0) + Math.max(1, this._rows.size * 2);
  }

  getGridOptions() {
    return { columns: 12, rows: "auto", min_columns: 6 };
  }

  setConfig(config) {
    this._registry = undefined;
    super.setConfig(config);
  }

  _parseConfig(config) {
    return whoConfig(config);
  }

  _isAffected(previous, hass) {
    return (
      previous.entities !== hass.entities ||
      previous.devices !== hass.devices ||
      this._followed.some((id) => previous.states[id] !== hass.states[id])
    );
  }

  /** The players this card follows. Searched anew only when a registry changed. */
  _follow() {
    const { entities, devices } = this._hass;
    if (this._registry?.entities === entities && this._registry?.devices === devices) return;
    this._registry = { entities, devices };
    this._followed = this._config.entities.length
      ? this._config.entities
      : findPlayers(this._hass, this._config.players);
  }

  _update() {
    const config = this._config;
    const t = this._t;
    this._follow();
    // A list somebody wrote is shown as it is.
    const found = !config.entities.length && config.players === "auto";
    const players = found ? oneRowPerStream(this._hass, this._followed) : this._followed;
    const states = activePlayers(this._hass, players, this._language);
    for (const stateObj of states) {
      this._observeClock(this._rows.get(stateObj.entity_id)?.stateObj, stateObj);
    }
    const shown = states.slice(0, config.max_rows);

    setText(this._heading, config.title);
    this._header.hidden = !config.title;
    setText(this._count, states.length ? t("streams", { count: states.length }) : "");
    setText(this._emptyText, t("nobody_watching"));
    this._empty.hidden = states.length > 0;
    this._list.hidden = !states.length;
    const hiddenRows = states.length - shown.length;
    setText(this._more, hiddenRows ? t("more_rows", { count: hiddenRows }) : "");
    this._setHidden(config.empty === "hide" && !states.length);

    this._updateRows(shown);
    this._setTicking(config.show_progress && shown.some((item) => item.state === "playing"));
  }

  _updateRows(states) {
    const spoken = [];
    const present = new Set(states.map((stateObj) => stateObj.entity_id));
    for (const [entityId, known] of this._rows) {
      if (present.has(entityId)) continue;
      known.row.disarm();
      known.row.element.remove();
      this._rows.delete(entityId);
    }
    states.forEach((stateObj, index) => {
      let known = this._rows.get(stateObj.entity_id);
      if (!known) {
        known = { row: new Row(stateObj.entity_id, this) };
        this._rows.set(stateObj.entity_id, known);
      }
      known.stateObj = stateObj;
      const text = known.row.update(stateObj);
      if (text !== known.text) spoken.push(text);
      known.text = text;
      // Moving a row drops the focus in it, so only rows out of place move.
      const place = this._list.children[index];
      if (place !== known.row.element) this._list.insertBefore(known.row.element, place ?? null);
    });
    const key = states.map((stateObj) => this._rows.get(stateObj.entity_id).text).join("|");
    this._announce(key, states.length ? spoken.join(". ") : this._t("nobody_watching"));
  }

  _tick() {
    for (const { row } of this._rows.values()) row.tick();
  }

  _disarm() {
    for (const { row } of this._rows.values()) row.disarm();
  }
}
