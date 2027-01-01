/** How a player gets its stream, for the dialog that Home Assistant opens for it. */

import { h, setAttribute, setBadges, setText } from "./dom.js";
import { hassLanguage, numberLocale, translator } from "./i18n.js";
import { streamRows, technicalBadges } from "./shared.js";
import { BADGES, FOREIGN_TEXT } from "./styles.js";

const STYLES = `
:host {
  --text-2: var(--secondary-text-color);
  --tint: rgba(var(--rgb-primary-text-color, 128, 128, 128), 0.08);
  display: block;
  margin-top: var(--ha-space-6, 24px);
  color: var(--primary-text-color);
  font-size: var(--ha-font-size-m, 14px);
  line-height: 1.4;
}
:host([hidden]),
[hidden] {
  display: none !important;
}
${FOREIGN_TEXT}
${BADGES}
.details {
  display: grid;
  gap: var(--ha-space-3, 12px);
}
.badges,
dl,
dd,
p {
  margin: 0;
}
dl {
  display: grid;
  grid-template-columns: fit-content(40%) minmax(0, 1fr);
  gap: 4px var(--ha-space-4, 16px);
}
dt,
p {
  color: var(--text-2);
}
dd {
  overflow-wrap: anywhere;
}
`;

export class StreamDetails extends HTMLElement {
  constructor() {
    super();
    this._badges = h("div", { class: "badges" });
    this._rows = h("dl");
    this._note = h("p", { dir: "auto" });
    this._details = h("div", { class: "details", role: "group" }, this._badges, this._rows, this._note);
    this.attachShadow({ mode: "open" }).append(h("style", { textContent: STYLES }), this._details);
  }

  get hass() {
    return this._hass;
  }

  /** Before Home Assistant 2027.1 there is a new one for every change of a state in the house. */
  set hass(hass) {
    const previous = this._hass;
    this._hass = hass;
    if (previous?.locale !== hass.locale || previous?.language !== hass.language) this._render();
  }

  get stateObj() {
    return this._stateObj;
  }

  set stateObj(stateObj) {
    if (stateObj === this._stateObj) return;
    this._stateObj = stateObj;
    this._render();
  }

  _render() {
    if (!this._hass || !this._stateObj) return;
    const t = translator(hassLanguage(this._hass));
    const { attributes } = this._stateObj;
    const count = attributes.session_count;
    const badges = technicalBadges(attributes, t, numberLocale(this._hass));
    const rows = streamRows(attributes, t);

    this.hidden = !badges.length && !rows.length;
    setAttribute(this._details, "aria-label", t("stream_details"));
    setBadges(this._badges, badges);
    setText(this._note, count > 1 ? t("stream_one_of", { count }) : "");
    // The position changes far more often than anything that is shown here. What
    // stays the same is left alone, as somebody may be selecting it. The helpers
    // above see to that themselves, and the rows are compared here.
    const shown = JSON.stringify(rows);
    if (shown === this._shown) return;
    this._shown = shown;
    this._rows.replaceChildren(
      ...rows.flatMap(([label, values]) => [
        h("dt", { textContent: label }),
        h("dd", {}, ...values.map((value) => h("div", { dir: "auto", textContent: value }))),
      ]),
    );
    this._rows.hidden = !rows.length;
  }
}
