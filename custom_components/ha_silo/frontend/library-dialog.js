/** The details of one title, in a dialog over the dashboard. */

import {
  fire,
  foreignLine,
  h,
  icon,
  iconButton,
  Picture,
  setAttribute,
  setBadges,
  setChildren,
  setIcon,
  setText,
} from "./dom.js";
import {
  episodeLabel,
  errorCode,
  errorText,
  hidesOverview,
  hidesBackdrop,
  imageWidth,
  isOutside,
  itemLines,
  playTargets,
  qualityBadges,
  ratingText,
  runtimeText,
  watchedFraction,
  withMark,
} from "./library.js";
import { formatDuration, formatNumber } from "./shared.js";

/** Width in pixels of the poster in the dialog. */
const POSTER = 120;

/** A button with an icon and a word. */
function actionButton(iconName, onClick) {
  const image = icon(iconName);
  const label = h("span", { dir: "auto" });
  const button = h("button", { type: "button", class: "action" }, image, label);
  button.addEventListener("click", () => {
    if (button.getAttribute("aria-disabled") !== "true") onClick();
  });
  return {
    element: button,
    update({ icon: name, text, name: spoken = text, busy = false, active = false, hidden = false }) {
      if (name) setIcon(image, name);
      setText(label, text);
      setAttribute(button, "aria-label", spoken);
      setAttribute(button, "aria-disabled", String(busy));
      button.classList.toggle("active", active);
      button.hidden = hidden;
    },
  };
}

/** A link that looks like such a button. It leaves Home Assistant, in a new tab. */
function actionLink(iconName) {
  const label = h("span", { dir: "auto" });
  const link = h(
    "a",
    { class: "action", target: "_blank", rel: "noopener noreferrer" },
    icon(iconName),
    label,
  );
  return {
    element: link,
    update({ href, text, name }) {
      link.hidden = !href;
      if (href) setAttribute(link, "href", href);
      else link.removeAttribute("href");
      setText(label, text);
      setAttribute(link, "aria-label", name);
    },
  };
}

/** One season of a series. Its episodes are read when it is opened. */
class Season {
  constructor(dialog, number) {
    this._dialog = dialog;
    this._number = number;
    this._title = foreignLine("season-title");
    this._state = foreignLine("season-state");
    this._list = h("ul", { class: "episodes", role: "list" });
    this._note = h("div", { class: "season-note", dir: "auto" });
    this._again = h("button", { type: "button", class: "text-button", on: { click: () => this.read() } });
    this._body = h("div", { class: "season-body", hidden: true }, this._note, this._again, this._list);
    this._button = h(
      "button",
      { type: "button", class: "plain season-head", "aria-expanded": "false" },
      this._title.line,
      this._state.line,
      icon("mdi:chevron-down"),
    );
    this._button.addEventListener("click", () => this.toggle());
    this.element = h("li", { class: "season" }, this._button, this._body);
    this._rows = new Map();
    this._round = 0;
  }

  get open() {
    return !this._body.hidden;
  }

  update(season) {
    const t = this._dialog.t;
    const { episode_count: total, watched_count: watched } = season;
    // Silo names seasons in English where they have no name of their own.
    const named = season.title && !/^(season \d+|specials)$/i.test(season.title);
    const plain =
      this._number === 0 ? t("details_specials") : t("details_season", { number: this._number });
    this._title.set(named ? season.title : plain);
    let state = total === undefined ? null : t("details_episodes", { count: total });
    if (total && watched !== undefined) state = t("details_season_watched", { watched, total });
    this._state.set(state);
    this._draw();
  }

  toggle(open = !this.open) {
    this._body.hidden = !open;
    setAttribute(this._button, "aria-expanded", String(open));
    if (open && !this._episodes) this.read();
  }

  async read() {
    const round = (this._round += 1);
    this._error = null;
    this._draw();
    try {
      const episodes = await this._dialog.library.episodes(this._dialog.item.content_id, this._number);
      if (round !== this._round) return;
      this._episodes = episodes;
    } catch (error) {
      if (round !== this._round) return;
      if (!this._episodes) this._error = errorCode(error);
    }
    this._draw();
  }

  _draw() {
    const { t } = this._dialog;
    let note = null;
    if (this._error) note = errorText(this._error, t);
    else if (!this._episodes) note = t("library_loading");
    else if (!this._episodes.length) note = t("details_no_episodes");
    setText(this._note, note);
    setText(this._again, this._error ? t("library_retry") : "");
    setChildren(
      this._list,
      (this._episodes ?? []).map((item) => this._row(item)),
    );
  }

  _row(item) {
    let row = this._rows.get(item.content_id);
    if (!row) {
      const number = h("span", { class: "episode-number", dir: "auto" });
      const title = foreignLine("episode-title");
      const facts = foreignLine("episode-facts");
      const fill = h("span", { class: "bar-fill" });
      const bar = h("span", { class: "bar" }, fill);
      const done = icon("mdi:check");
      const spoken = h("span", { class: "sr-only" });
      const button = h(
        "button",
        { type: "button", class: "plain episode", on: { click: () => this._dialog.show(row.item) } },
        number,
        h("span", { class: "episode-text" }, title.line, facts.line, bar),
        done,
        spoken,
      );
      row = { element: h("li", {}, button), number, title, facts, bar, fill, done, spoken };
      this._rows.set(item.content_id, row);
    }
    const { t } = this._dialog;
    row.item = item;
    const label = episodeLabel(item, t.language);
    const dated = item.episode_labels === "air_date";
    setText(row.number, dated ? "" : String(item.episode_number ?? ""));
    row.title.set(item.title ?? label ?? t("unknown_title"));
    row.facts.set([dated && item.title && label, runtimeText(item, t)].filter(Boolean).join(" · "));
    const fraction = watchedFraction(item);
    row.bar.hidden = fraction === null;
    if (fraction !== null) row.fill.style.width = `${(fraction * 100).toFixed(1)}%`;
    row.done.hidden = !item.watched || fraction !== null;
    let state = item.watched ? t("library_watched") : "";
    if (fraction !== null) {
      const percent = formatNumber(fraction, this._dialog.numbers, { style: "percent" });
      state = t("library_progress", { percent });
    }
    setText(row.spoken, state);
    return row.element;
  }
}

export class DetailsDialog {
  constructor(card, id) {
    this._card = card;
    /** Titles on the way to the one on show, for the way back. */
    this._trail = [];
    this._build(id);
  }

  get t() {
    return this._card._t;
  }

  get numbers() {
    return this._card._numbers;
  }

  get library() {
    return this._card._library;
  }

  /* ---------- Opening and closing ---------- */

  open(item) {
    this._trail = [];
    this._show(item);
    if (!this.element.open) this.element.showModal();
    this._scroller.scrollTop = 0;
    this._heading.focus();
  }

  /** Go on to another title, and remember where from. */
  show(item) {
    const known = this._trail.findIndex((step) => step.content_id === item.content_id);
    if (known >= 0) this._trail.length = known;
    else this._trail.push(this.item);
    this._show(item);
    this._scroller.scrollTop = 0;
    this._heading.focus();
  }

  close() {
    if (this.element.open) this.element.close();
  }

  _goBack() {
    const item = this._trail.pop();
    if (!item) return;
    this._show(item);
    this._scroller.scrollTop = 0;
    this._heading.focus();
  }

  _show(item) {
    this.item = item;
    this._seasons = null;
    this._seasonRows = new Map();
    this._error = null;
    this._message = null;
    this._busy = false;
    this._start = null;
    this._choosing = false;
    this._revealed = false;
    this._noBackdrop = false;
    this._detailed = false;
    this._opened = false;
    this.update();
    this._read();
    this._findRights();
  }

  /* ---------- Reading ---------- */

  async _read() {
    const { item } = this;
    this._reading = true;
    let answer;
    try {
      const width = imageWidth(POSTER, window.devicePixelRatio);
      answer = await this.library.details(item.content_id, width);
    } catch (error) {
      if (this.item?.content_id !== item.content_id) return;
      this._reading = false;
      if (!this._detailed) this._error = errorCode(error);
      this.update();
      return;
    }
    if (this.item?.content_id !== item.content_id) return;
    this._reading = false;
    this._error = null;
    this._detailed = true;
    if (answer.item) this.item = answer.item;
    this._seasons = answer.seasons;
    this.update();
    // With a single season there is nothing to choose.
    if (this._seasons.length === 1 && !this._opened) {
      this._opened = true;
      this._seasonRows.values().next().value?.toggle(true);
    }
  }

  /** Something changed at the server: read again what is open. */
  refresh() {
    if (!this.element.open || !this.item) return;
    if (!this._reading) this._read();
    for (const season of this._seasonRows.values()) if (season.open) season.read();
    this._findRights();
  }

  _findRights() {
    this.library.overview().then(
      ({ canWrite }) => {
        this._canWrite = canWrite;
        this.update();
      },
      () => {},
    );
  }

  /* ---------- Building ---------- */

  _build(id) {
    this._backdrop = new Picture({
      lazy: false,
      onFail: () => {
        this._noBackdrop = true;
        this.update();
      },
    });
    this._poster = new Picture({ lazy: false });
    this._art = h("div", { class: "details-art" }, this._backdrop.image);
    this._posterBox = h("div", { class: "poster" }, icon("mdi:movie-open-outline"), this._poster.image);
    this._close = iconButton("small details-close", "mdi:close", () => this.close());
    this._backButton = iconButton("small details-back", "mdi:arrow-left", () => this._goBack());
    this._series = h("button", { type: "button", class: "plain details-series", dir: "auto" });
    this._series.addEventListener("click", () => {
      const { series_id: seriesId, series_title: title } = this.item;
      this.show({ ...EMPTY, content_id: seriesId, media_type: "series", title });
    });
    this._heading = h("h2", { class: "title", id, tabIndex: -1, dir: "auto" });
    this._subtitle = foreignLine("subtitle");
    this._tagline = foreignLine("details-tagline");
    this._facts = foreignLine("details-facts");
    this._badges = h("div", { class: "badges" });
    this._fill = h("div", { class: "bar-fill" });
    this._bar = h("div", { class: "bar" }, this._fill);
    this._remaining = h("div", { class: "details-remaining", dir: "auto" });

    this._watched = actionButton("mdi:check", () => this._write("watched"));
    this._favorite = actionButton("mdi:heart-outline", () => this._write("favorite"));
    this._open = actionLink("mdi:open-in-new");
    this._trailer = actionLink("mdi:filmstrip");
    this._script = actionButton("mdi:script-text-outline", () => this._card._runScript(this.item));
    this._play = actionButton("mdi:television-play", () => this._playPressed());
    this._targetsTitle = h("span", { id: `${id}-choose`, class: "targets-title", dir: "auto" });
    this._targets = h("div", {
      class: "actions targets",
      id: `${id}-targets`,
      role: "group",
      "aria-labelledby": this._targetsTitle.id,
    });
    this._targetButtons = new Map();
    this._actions = h(
      "div",
      { class: "actions" },
      this._play.element,
      this._watched.element,
      this._favorite.element,
      this._open.element,
      this._trailer.element,
      this._script.element,
    );
    this._answer = h("div", { class: "details-message", role: "status", dir: "auto" });

    this._overview = h("p", { class: "details-overview", dir: "auto" });
    this._reveal = h("button", { type: "button", class: "text-button" });
    this._reveal.addEventListener("click", () => {
      this._revealed = true;
      this.update();
    });
    this._problem = h("div", { class: "details-message", dir: "auto" });
    this._retry = h("button", { type: "button", class: "text-button" });
    this._retry.addEventListener("click", () => {
      this._error = null;
      this.update();
      this._read();
    });
    this._terms = h("dl", { class: "details-terms" });
    this._seasonsTitle = h("h3", { dir: "auto" });
    this._seasonList = h("ul", { class: "seasons", role: "list" });

    this._scroller = h(
      "div",
      { class: "details-scroll" },
      this._art,
      h(
        "div",
        { class: "details-head" },
        this._posterBox,
        h(
          "div",
          { class: "details-titles" },
          this._series,
          this._heading,
          this._subtitle.line,
          this._tagline.line,
          this._facts.line,
          this._badges,
        ),
      ),
      h(
        "div",
        { class: "details-body" },
        this._bar,
        this._remaining,
        this._actions,
        this._targets,
        this._answer,
        this._overview,
        this._reveal,
        this._problem,
        this._retry,
        this._seasonsTitle,
        this._seasonList,
        this._terms,
      ),
    );
    this.element = h(
      "dialog",
      { class: "details-dialog", "aria-labelledby": id },
      this._scroller,
      h("div", { class: "details-buttons" }, this._backButton.button, this._close.button),
    );
    // A press beside the dialog arrives at the dialog itself. So does one on the
    // edge that it leaves free on a phone, and that one must not close it.
    const isBeside = ({ target, clientX, clientY }) =>
      target === this.element && isOutside(this.element.getBoundingClientRect(), clientX, clientY);
    this.element.addEventListener("pointerdown", (event) => {
      this._pressedBeside = isBeside(event);
    });
    this.element.addEventListener("click", (event) => {
      if (this._pressedBeside && isBeside(event)) this.close();
    });
    this.element.addEventListener("close", () => {
      this.item = null;
      this._start = null;
      this._trail = [];
    });
  }

  /* ---------- Drawing ---------- */

  /** Whether another TV can be played on, or one goes by another name. */
  isAffected(hass) {
    return Boolean(this.item) && this._targetsKey !== JSON.stringify(this._findTargets(hass));
  }

  _findTargets(hass) {
    return playTargets(hass, this.item, this.t?.language);
  }

  update() {
    const { item, t, _card: card } = this;
    if (!item || !t) return;
    const config = card._config;
    const { title, subtitle } = itemLines(item, t, { year: false });
    const isEpisode = Boolean(item.series_title) && item.media_type !== "series";

    this._close.update({ label: t("details_close") });
    this._backButton.update({ label: t("library_back"), hidden: !this._trail.length });

    // An episode is headed by its own title here, below the way to its series.
    const linked = isEpisode && Boolean(item.series_id);
    setText(this._series, linked ? item.series_title : "");
    if (linked) setAttribute(this._series, "aria-label", t("details_series", { title: item.series_title }));
    const label = isEpisode ? episodeLabel(item, t.language) : "";
    const own = item.title !== item.series_title ? item.title : undefined;
    setText(this._heading, isEpisode ? own || label || title : title);
    this._subtitle.set(isEpisode ? [!linked && title, own && label].filter(Boolean).join(" · ") : subtitle);

    this._tagline.set(item.tagline);
    this._facts.set(
      [
        item.year && String(item.year),
        runtimeText(item, t),
        item.content_rating,
        ratingText(item, this.numbers),
      ]
        .filter(Boolean)
        .join(" · "),
    );
    setBadges(this._badges, qualityBadges(item, t));
    this._updatePictures();

    const fraction = watchedFraction(item);
    this._bar.hidden = fraction === null;
    if (fraction !== null) this._fill.style.width = `${(fraction * 100).toFixed(1)}%`;
    const left = fraction === null ? 0 : item.progress.duration - item.progress.position;
    setText(this._remaining, left > 0 ? t("time_left", { time: formatDuration(left, t.language) }) : "");

    this._updateActions();
    const secret = hidesOverview(item, config.hide_spoilers) && !this._revealed && item.overview;
    setText(this._overview, secret ? t("details_hidden") : item.overview);
    this._overview.classList.toggle("quiet-text", Boolean(secret));
    setText(this._reveal, secret ? t("details_reveal") : "");
    setText(
      this._problem,
      this._error ? `${t("library_details_failed")}. ${errorText(this._error, t)}` : "",
    );
    setText(this._retry, this._error ? t("library_retry") : "");
    this._updateTerms();
    this._updateSeasons();
  }

  _updatePictures() {
    const { item, _card: card } = this;
    const hide = hidesBackdrop(item, card._config.hide_spoilers);
    const backdrop = hide || this._noBackdrop ? null : item.images.backdrop;
    this._art.hidden = !backdrop;
    this._backdrop.update(card._address(backdrop));
    this._poster.update(card._address(item.images.poster));
  }

  _updateActions() {
    const { item, t, _card: card, _busy: busy } = this;
    const writes = Boolean(this._canWrite);
    this._watched.update({
      icon: "mdi:check",
      text: t(item.watched ? "details_watched" : "details_mark_watched"),
      name: t(item.watched ? "details_mark_unwatched" : "details_mark_watched"),
      active: item.watched,
      busy,
      hidden: !writes,
    });
    this._favorite.update({
      icon: item.favorite ? "mdi:heart" : "mdi:heart-outline",
      text: t(item.favorite ? "details_favorite" : "details_add_favorite"),
      name: t(item.favorite ? "details_remove_favorite" : "details_add_favorite"),
      active: item.favorite,
      busy,
      hidden: !writes,
    });
    for (const [link, href, key] of [
      [this._open, item.open_url, "details_open"],
      [this._trailer, item.trailer_url, "details_trailer"],
    ]) {
      link.update({ href, text: t(key), name: t("details_new_tab", { label: t(key) }) });
    }
    const { script } = card._config;
    const name = script ? card._scriptName : "";
    this._script.update({ text: name, name: t("details_run", { name }), hidden: !script });
    this._updateTargets();
    this._actions.hidden = !this._actions.querySelector(":scope > :not([hidden])");
    const { _message: message } = this;
    setText(this._answer, typeof message === "string" ? t(message) : (message?.text ?? ""));
  }

  /** One TV has its name on the button. With several the button opens a choice. */
  _updateTargets() {
    const { t } = this;
    const targets = this._findTargets(this._card._hass);
    this._targetsKey = JSON.stringify(targets);
    const several = targets.length > 1;
    const busy = Boolean(this._start);
    this._play.update({
      text: several ? t("details_play_choose") : t("details_play_on", { name: targets[0]?.name ?? "" }),
      name: several ? t("details_play_choose_name") : undefined,
      busy,
      hidden: !targets.length,
    });
    const button = this._play.element;
    if (several) {
      setAttribute(button, "aria-expanded", String(this._choosing));
      setAttribute(button, "aria-controls", this._targets.id);
    } else {
      button.removeAttribute("aria-expanded");
      button.removeAttribute("aria-controls");
    }
    this._targets.hidden = !several || !this._choosing;
    setText(this._targetsTitle, t("details_play_choose_name"));
    setChildren(this._targets, [
      this._targetsTitle,
      ...targets.map(({ entityId, name }) => {
        let entry = this._targetButtons.get(entityId);
        if (!entry) {
          entry = actionButton("mdi:television", () => this._playOn(entityId));
          this._targetButtons.set(entityId, entry);
        }
        entry.update({ text: name, name: t("details_play_on", { name }), busy });
        return entry.element;
      }),
    ]);
  }

  _updateTerms() {
    const { item, t } = this;
    const cast = item.cast.map(({ name, role }) => (role ? `${name} (${role})` : name));
    const entries = [
      ["details_genres", item.genres],
      ["details_cast", cast],
      ["details_studios", item.studios],
      // One version is what the badges above describe already.
      ["details_versions", item.versions.length > 1 ? item.versions : []],
    ].filter(([, values]) => values.length);
    const key = JSON.stringify([t.language, entries]);
    if (key === this._termsKey) return;
    this._termsKey = key;
    this._terms.replaceChildren(
      ...entries.flatMap(([name, values]) => {
        const value = h("dd", { dir: "auto" });
        values.forEach((entry, index) => {
          if (index) value.append(", ");
          value.append(h("bdi", { textContent: entry }));
        });
        return [h("dt", { textContent: t(name), dir: "auto" }), value];
      }),
    );
    this._terms.hidden = !entries.length;
  }

  _updateSeasons() {
    const { t } = this;
    const waiting = this.item.media_type === "series" && !this._seasons && !this._error;
    const seasons = this._seasons ?? [];
    setText(this._seasonsTitle, seasons.length || waiting ? t("details_seasons") : "");
    this._seasonList.hidden = !seasons.length && !waiting;
    if (waiting) {
      setChildren(
        this._seasonList,
        [0, 1].map(() =>
          h(
            "li",
            { class: "season skeleton", "aria-hidden": "true" },
            h("div", { class: "season-head" }, h("span", { class: "blank" })),
          ),
        ),
      );
      return;
    }
    setChildren(
      this._seasonList,
      seasons.map((season) => {
        const number = season.season_number;
        if (!this._seasonRows.has(number)) this._seasonRows.set(number, new Season(this, number));
        const row = this._seasonRows.get(number);
        row.update(season);
        return row.element;
      }),
    );
  }

  /* ---------- Actions ---------- */

  _playPressed() {
    const targets = this._findTargets(this._card._hass);
    if (targets.length === 1) {
      this._playOn(targets[0].entityId);
      return;
    }
    this._choosing = !this._choosing;
    this.update();
  }

  async _playOn(entityId) {
    const { item, t, _card: card } = this;
    const target = this._findTargets(card._hass).find((entry) => entry.entityId === entityId);
    if (!target || this._start) return;
    const { name } = target;
    const start = (this._start = {});
    this._message = { text: t("details_play_starting", { name }) };
    this.update();
    const reason = await card._playOn(entityId, item);
    let text = t("details_play_started", { name });
    if (reason !== null) text = reason || t("details_play_failed", { name });
    if (this._start !== start) {
      // Somebody went on to another title or closed the dialog meanwhile.
      fire(card, "hass-notification", { message: text });
      return;
    }
    this._start = null;
    this._message = { text };
    if (reason === null) this._choosing = false;
    this.update();
  }

  async _write(field) {
    const { item } = this;
    const value = !item[field];
    this._busy = true;
    this._message = null;
    this.update();
    const error = await this._card._write(item, { [field]: value });
    if (this.item?.content_id !== item.content_id) return;
    this._busy = false;
    if (error) {
      const denied = errorCode(error) === "unauthorized";
      this._message = denied ? "library_write_denied" : "library_write_failed";
    } else {
      this.item = withMark(this.item, { [field]: value });
      this._card._say(this._words(field, value));
    }
    this.update();
  }

  _words(field, value) {
    if (field === "watched") return this.t(value ? "details_watched" : "details_mark_watched");
    return this.t(value ? "details_favorite" : "details_add_favorite");
  }
}

/** What is known of a series before it was read. */
const EMPTY = {
  genres: [],
  quality: {},
  images: {},
  cast: [],
  studios: [],
  versions: [],
  spoiler: false,
};
