/** One title on the shelf of the library card, small or large. */

import { foreignLine, h, icon, Picture, setAttribute, setText } from "./dom.js";
import {
  factsLine,
  hidesOverview,
  hidesBackdrop,
  isNew,
  itemLines,
  watchedFraction,
  watchersOf,
} from "./library.js";
import { formatNumber } from "./shared.js";

/** Marks that small and large titles share: new, watched, progress, who watches. */
class Marks {
  constructor() {
    this.fresh = h("span", { class: "mark-new" });
    this.done = h("span", { class: "mark-done" }, icon("mdi:check"));
    this.left = h("span", { class: "mark-left" });
    this._names = h("bdi", { class: "mark-names" });
    this.watching = h("span", { class: "mark-watching" }, icon("mdi:eye-outline"), this._names);
    this._fill = h("span", { class: "bar-fill" });
    this.bar = h("span", { class: "bar" }, this._fill);
  }

  /** Draw the marks and return them in words. */
  update(item, card) {
    const { _config: config, _t: t, _numbers: numbers } = card;
    const fresh = isNew(item, config.new_badge_days, card._now);
    setText(this.fresh, fresh ? t("library_new") : "");
    const fraction = config.show_progress ? watchedFraction(item) : null;
    // Whoever watches a title again is in the middle of it, not done with it.
    this.done.hidden = !(config.show_watched && item.watched && fraction === null);
    const left = config.show_watched && !item.watched ? (item.unwatched_count ?? 0) : 0;
    setText(this.left, left > 0 ? formatNumber(left, numbers) : "");
    const watchers = watchersOf(item, card._watching);
    this.watching.hidden = !watchers;
    const names = (watchers ?? []).join(", ");
    setText(this._names, names || t("library_watching"));
    this.bar.hidden = fraction === null;
    if (fraction !== null) this._fill.style.width = `${(fraction * 100).toFixed(1)}%`;
    return [
      fresh && t("library_new"),
      !this.done.hidden && t("library_watched"),
      left > 0 && t("library_unwatched", { count: left }),
      fraction !== null &&
        t("library_progress", { percent: formatNumber(fraction, numbers, { style: "percent" }) }),
      watchers && (names ? t("library_watching_by", { names }) : t("library_watching")),
    ].filter(Boolean);
  }
}

/** What small and large titles have in common: a button, unless a tap does nothing. */
class Title {
  constructor(card, className) {
    this._card = card;
    this._marks = new Marks();
    const tap = card._action !== "none";
    this.button = tap
      ? h("button", { type: "button", class: className, on: { click: () => card._tap(this.item) } })
      : h("div", { class: className, role: "group" });
  }

  _name(...parts) {
    setAttribute(this.button, "aria-label", parts.flat().filter(Boolean).join(", "));
  }
}

/** A poster with its text below or beside it. */
export class Tile extends Title {
  constructor(card) {
    super(card, "plain tile");
    this._poster = new Picture();
    this._title = foreignLine("tile-title");
    this._subtitle = foreignLine("tile-subtitle");
    this._facts = foreignLine("tile-subtitle");
    this._text = h(
      "span",
      { class: "tile-text" },
      this._title.line,
      this._subtitle.line,
      this._facts.line,
    );
    const { fresh, done, left, watching, bar } = this._marks;
    this.button.append(
      h("span", { class: "art" }, icon("mdi:movie-open-outline"), this._poster.image, fresh, done, left, watching, bar),
      this._text,
    );
    this.element = h("li", { class: "tile-item" }, this.button);
  }

  update(item) {
    this.item = item;
    const { _config: config, _t: t, _numbers: numbers } = this._card;
    const { title, subtitle } = itemLines(item, t, { year: config.show_year });
    const facts = factsLine(item, config, t, numbers);
    this._title.set(title);
    this._subtitle.set(subtitle);
    this._facts.set(facts);
    this._text.hidden = !config.show_title && !facts;
    this._title.line.hidden = !config.show_title;
    this._subtitle.line.hidden = !config.show_title || !subtitle;
    this._name(title, subtitle, facts, this._marks.update(item, this._card));
    this._poster.update(this._card._address(item.images.poster));
  }
}

/** The one large title of the featured layout, on its backdrop. */
export class Hero extends Title {
  constructor(card) {
    super(card, "plain hero");
    this._failed = new Set();
    this._backdrop = new Picture({ onFail: () => this._withoutBackdrop() });
    this._poster = new Picture();
    this._title = foreignLine("title");
    this._subtitle = foreignLine("subtitle");
    this._facts = foreignLine("hero-facts");
    this._overview = foreignLine("hero-overview");
    const { fresh, done, left, watching, bar } = this._marks;
    this.button.append(
      h("span", { class: "hero-art" }, this._backdrop.image),
      h("span", { class: "art" }, icon("mdi:movie-open-outline"), this._poster.image),
      h(
        "span",
        { class: "hero-text" },
        h("span", { class: "hero-marks" }, fresh, done, left, watching),
        this._title.line,
        this._subtitle.line,
        this._facts.line,
        this._overview.line,
        bar,
      ),
    );
    this.element = this.button;
  }

  update(item) {
    this.item = item;
    const { _config: config, _t: t, _numbers: numbers } = this._card;
    const { title, subtitle } = itemLines(item, t, { year: config.show_year });
    const facts = factsLine(item, config, t, numbers);
    this._title.set(title);
    this._subtitle.set(subtitle);
    this._facts.set(facts);
    this._overview.set(hidesOverview(item, config.hide_spoilers) ? null : item.overview);
    this._name(title, subtitle, facts, this._marks.update(item, this._card));
    this._showPictures();
  }

  _showPictures() {
    const { item, _card: card } = this;
    const { backdrop } = item.images;
    const usable =
      backdrop &&
      !this._failed.has(backdrop) &&
      !hidesBackdrop(item, card._config.hide_spoilers);
    this.button.classList.toggle("on-backdrop", Boolean(usable));
    this._backdrop.update(usable ? card._address(backdrop) : null);
    if (!usable) this._poster.update(card._address(item.images.poster));
  }

  _withoutBackdrop() {
    this._failed.add(this.item.images.backdrop);
    this._showPictures();
  }
}

/** Where a title will be. Of the same size, so that nothing jumps when it comes. */
export const skeleton = () =>
  h(
    "li",
    { class: "tile-item skeleton", "aria-hidden": "true" },
    h(
      "span",
      { class: "tile" },
      h("span", { class: "art" }),
      h(
        "span",
        { class: "tile-text" },
        h("span", { class: "tile-title" }, h("span", { class: "blank" })),
        h("span", { class: "tile-subtitle" }, h("span", { class: "blank short" })),
      ),
    ),
  );
