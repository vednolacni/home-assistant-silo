/** What the cards share: when to draw, when to tick, when to hide. */

import { fire, h, setText } from "./dom.js";
import { hassLanguage, numberLocale, translator } from "./i18n.js";
import { ClockOffset } from "./shared.js";
import { STYLES } from "./styles.js";

/** One estimate for the page: all cards share the browser's clock. */
const clock = new ClockOffset();

export class SilomaticCard extends HTMLElement {
  constructor() {
    super();
    this._live = h("div", { class: "sr-only", role: "status" });
    this._header = h("h2", { class: "header", hidden: true });
    this._root = h("div", { class: "root" });
    this._card = h("ha-card", {}, this._header, this._root, this._live);
    this.attachShadow({ mode: "open" }).append(h("style", { textContent: STYLES }), this._card);
    this._timer = undefined;
    this._wantsTicks = false;
    this._onVisibility = () => this._syncTimer();
  }

  /** Check the options. Throwing shows Home Assistant's error card. */
  setConfig(config) {
    this._config = this._parseConfig(config);
    if (this._hass) this._render();
  }

  get hass() {
    return this._hass;
  }

  /** Called for every state change in the house, so it leaves early. */
  set hass(hass) {
    const previous = this._hass;
    this._hass = hass;
    if (!this._config || !hass) return;
    if (
      previous &&
      previous.locale === hass.locale &&
      previous.language === hass.language &&
      !this._isAffected(previous, hass)
    ) {
      return;
    }
    this._render();
  }

  get preview() {
    return this._preview ?? false;
  }

  /** Set by the host while the dashboard is edited. A hidden card shows then. */
  set preview(preview) {
    if (preview === this._preview) return;
    this._preview = preview;
    if (this._config && this._hass) this._render();
  }

  connectedCallback() {
    document.addEventListener("visibilitychange", this._onVisibility);
    this._syncTimer();
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVisibility);
    this._syncTimer();
    this._disarm();
  }

  _render() {
    this._language = hassLanguage(this._hass);
    this._numbers = numberLocale(this._hass);
    this._t = translator(this._language);
    this._update();
  }

  get _now() {
    return Date.now() - clock.offset;
  }

  /** Learn the server's time from a state the card follows. */
  _observeClock(previous, stateObj) {
    if (!stateObj) return;
    const fresh =
      previous?.entity_id === stateObj.entity_id &&
      previous.last_updated !== stateObj.last_updated;
    clock.observe(stateObj.last_updated, Date.now(), fresh);
  }

  _setTicking(ticking) {
    this._wantsTicks = ticking;
    this._syncTimer();
  }

  _syncTimer() {
    const run = this._wantsTicks && this.isConnected && !document.hidden;
    if (run && this._timer === undefined) {
      this._timer = setInterval(() => this._tick(), 1000);
      // The card may have stood still for hours.
      this._tick();
    } else if (!run && this._timer !== undefined) {
      clearInterval(this._timer);
      this._timer = undefined;
    }
  }

  _setHidden(hidden) {
    const hide = hidden && !this.preview;
    if (this.hidden === hide) return;
    this.hidden = hide;
    fire(this, "card-visibility-changed", { value: !hide });
  }

  /** Tell screen readers about a change, but not what was there from the start. */
  _announce(key, text) {
    if (this._announced !== undefined && this._announced !== key) setText(this._live, text);
    this._live.hidden = false;
    this._announced = key;
  }

  _say(text) {
    setText(this._live, text);
    this._live.hidden = false;
  }

  _moreInfo(entityId) {
    fire(this, "hass-more-info", { entityId });
  }

  /**
   * Call an action on an entity.
   *
   * Home Assistant shows its own message when an action fails, so all that is
   * left to do here is to say that it did.
   */
  async _call(domain, service, entityId, data = {}) {
    try {
      await this._hass.callService(domain, service, data, { entity_id: entityId });
      return true;
    } catch {
      return false;
    }
  }

  _picture(stateObj) {
    const { entity_picture_local: local, entity_picture: picture } = stateObj.attributes;
    return local || picture ? this._hass.hassUrl(local || picture) : null;
  }

  _parseConfig(config) {
    return config;
  }

  _isAffected() {
    return true;
  }

  _update() {}

  _tick() {}

  _disarm() {}
}
