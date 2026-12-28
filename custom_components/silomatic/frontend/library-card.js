/** A shelf of titles from Silo, as the profile of one media player sees them. */

import { SilomaticCard } from "./base-card.js";
import { fire, h, icon, iconButton, setAttribute, setChildren, setText } from "./dom.js";
import { libraryForm } from "./editor.js";
import {
  canRetry,
  errorText,
  imageWidth,
  itemsRequest,
  libraryConfig,
  MAX_QUERY_LENGTH,
  scriptVariables,
  silomaticPlayers,
  suggestProfile,
  tapAction,
  watchedNow,
  withMark,
} from "./library.js";
import { libraryFor } from "./library-api.js";
import { DetailsDialog } from "./library-dialog.js";
import { Shelf } from "./library-shelf.js";
import { Hero, skeleton, Tile } from "./library-tile.js";
import { LIBRARY_STYLES } from "./library-styles.js";
import { isAvailable } from "./shared.js";

/** Milliseconds without a key before a search is sent. */
const SEARCH_DELAY = 400;
/** Milliseconds before a failed reading is repeated by itself, and the most. */
const RETRY_FIRST = 30000;
const RETRY_LAST = 300000;
/** Width in pixels of a poster per layout. That of a grid is measured. */
const POSTER_WIDTH = { carousel: 144, featured: 144, list: 56, grid: 144 };

let cardNumber = 0;

export class LibraryCard extends SilomaticCard {
  static getConfigForm() {
    return libraryForm();
  }

  static getStubConfig(hass) {
    return {
      entity: suggestProfile(hass),
      source: "recently_added",
      layout: "carousel",
      filter: "all",
      sort: "added",
      order: "default",
      tap_action: "details",
      empty: "message",
    };
  }

  constructor() {
    super();
    // Home Assistant takes hidden cards off the page. This one has to hear of
    // new titles there, or it could never come back.
    this.connectedWhileHidden = true;
    this._tiles = new Map();
    this._query = "";
    this._failures = 0;
    this._imageWidth = imageWidth(POSTER_WIDTH.carousel, 1);
    this._shelf = new Shelf(
      (request) => this._library.items({ ...request, image_width: this._imageWidth }),
      () => this._draw(),
    );
    this._onChange = () => this._refresh();
    this._onShown = () => {
      if (!document.hidden && this._stale) this._refresh();
    };
    this._build();
  }

  getCardSize() {
    const { layout } = this._config ?? {};
    return { carousel: 4, featured: 8, grid: 8, list: 6 }[layout] ?? 4;
  }

  getGridOptions() {
    return { columns: 12, rows: "auto", min_columns: 6 };
  }

  setConfig(config) {
    // A changed option can change what a title is made of.
    this._clearTiles();
    super.setConfig(config);
  }

  _parseConfig(config) {
    return libraryConfig(config);
  }

  _isAffected(previous, hass) {
    const { entity } = this._config;
    if (previous.connection !== hass.connection) return true;
    if (previous.states[entity] !== hass.states[entity]) {
      const before = previous.states[entity];
      const after = hass.states[entity];
      if (Boolean(before) !== Boolean(after) || isAvailable(before) !== isAvailable(after)) return true;
    }
    if (this._details.isAffected(hass)) return true;
    if (!this._config.show_now_playing) return false;
    return (
      previous.entities !== hass.entities ||
      previous.devices !== hass.devices ||
      this._players?.some((id) => previous.states[id] !== hass.states[id])
    );
  }

  connectedCallback() {
    super.connectedCallback();
    document.addEventListener("visibilitychange", this._onShown);
    // Following measures the card, and the ha-card in it is attached only after this
    // callback. Measured before that it has no style yet, and Home Assistant's own
    // fades from there: a thick frame flashes whenever a dashboard opens.
    queueMicrotask(() => {
      if (this.isConnected && this._config && this._hass) this._follow();
    });
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    document.removeEventListener("visibilitychange", this._onShown);
    this._leave();
    clearTimeout(this._searchTimer);
    this._details.close();
  }

  /* ---------- Building ---------- */

  _build() {
    // After the shared styles, which it refines.
    this._card.before(h("style", { textContent: LIBRARY_STYLES }));
    cardNumber += 1;
    this._heading = h("bdi");
    this._count = h("span", { class: "count", dir: "auto" });
    this._header.append(this._heading, this._count);

    this._field = h("input", {
      type: "search",
      class: "search-input",
      maxLength: MAX_QUERY_LENGTH,
      autocomplete: "off",
      enterKeyHint: "search",
      dir: "auto",
    });
    this._field.addEventListener("input", () => {
      clearTimeout(this._searchTimer);
      // An emptied field shows the shelf again at once.
      const delay = this._field.value.trim() ? SEARCH_DELAY : 0;
      this._searchTimer = setTimeout(() => this._search(), delay);
    });
    this._searchForm = h(
      "form",
      { class: "search", role: "search" },
      icon("mdi:magnify"),
      this._field,
    );
    this._searchForm.addEventListener("submit", (event) => {
      event.preventDefault();
      clearTimeout(this._searchTimer);
      this._search();
    });

    this._noteIcon = icon("mdi:bookshelf");
    this._noteText = h("span", { class: "quiet-text", dir: "auto" });
    this._retryButton = h("button", { type: "button", class: "text-button" });
    this._retryButton.addEventListener("click", () => this._refresh());
    this._note = h(
      "div",
      { class: "quiet empty note" },
      this._noteIcon,
      h("span", { class: "quiet-lines" }, this._noteText),
      this._retryButton,
    );

    this._heroBox = h("div", { class: "hero-box" });
    this._list = h("ul", { class: "tiles", role: "list" });
    this._list.addEventListener("scroll", () => this._onScroll(), { passive: true });
    // Tabbing scrolls the row by itself, so these are for a mouse only.
    this._back = this._arrow("back", "mdi:chevron-left", -1);
    this._forward = this._arrow("forward", "mdi:chevron-right", 1);
    this._row = h("div", { class: "row-box" }, this._list, this._back.button, this._forward.button);
    this._more = h("button", { type: "button", class: "text-button", on: { click: () => this._showMore() } });
    this._moreNote = h("span", { class: "quiet-text", dir: "auto" });
    this._foot = h("div", { class: "foot" }, this._moreNote, this._more);
    this._root.append(this._searchForm, this._note, this._heroBox, this._row, this._foot);
    this._root.classList.add("library");

    this._details = new DetailsDialog(this, `details-${cardNumber}`);
    this._card.append(this._details.element);
    this._resize = new ResizeObserver(() => this._onScroll());
    this._resize.observe(this._list);
  }

  _arrow(name, iconName, direction) {
    const arrow = iconButton(`arrow ${name}`, iconName, () => {
      const sign = this.matches(":dir(rtl)") ? -1 : 1;
      const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      this._list.scrollBy({
        left: direction * sign * this._list.clientWidth * 0.85,
        behavior: calm ? "auto" : "smooth",
      });
    });
    arrow.button.tabIndex = -1;
    setAttribute(arrow.button, "aria-hidden", "true");
    return arrow;
  }

  /* ---------- Reading ---------- */

  /** Follow the library of the chosen player and ask for what the options say. */
  _follow() {
    const { connection } = this._hass;
    const { entity } = this._config;
    const library = entity && connection ? libraryFor(connection, entity) : undefined;
    if (library !== this._library || !this._stop) {
      this._leave();
      if (library !== this._library) this._details.close();
      this._library = library;
      this._stop = library?.listen(this._onChange);
      // Another library, or the same one after a while: what is known may be old.
      this._stale = Boolean(this._asked);
    }
    if (!library) {
      this._asked = undefined;
      return;
    }

    const available = isAvailable(this._hass.states[entity]);
    if (available && this._available === false) library.renew();
    this._available = available;

    const request = itemsRequest(this._config, this._config.show_search ? this._query : "");
    const asked = JSON.stringify([request, this._config.limit]);
    if (asked !== this._asked) {
      this._asked = asked;
      this._stale = false;
      this._failures = 0;
      this._imageWidth = this._measure();
      this._list.scrollLeft = 0;
      this._list.scrollTop = 0;
      this._shelf.ask(request, this._config.limit);
    } else if (this._stale) this._refresh();
  }

  _leave() {
    this._stop?.();
    this._stop = undefined;
    clearTimeout(this._retryTimer);
  }

  /** Read everything on show again, once somebody looks. */
  _refresh() {
    this._stale = document.hidden;
    if (this._stale || !this._stop) return;
    this._shelf.refresh();
    this._details.refresh();
  }

  _search() {
    const query = this._field.value.trim();
    if (query === this._query) return;
    this._query = query;
    this._follow();
  }

  /** Width to ask posters in, measured once per question. */
  _measure() {
    let width = POSTER_WIDTH[this._config.layout];
    if (this._layout === "grid" && this._root.clientWidth) {
      const inner = this._root.clientWidth - 32;
      // As the style sheet lays them out.
      const least = Math.min(136, Math.max(100, this._root.clientWidth * 0.14));
      const columns = this._config.columns ?? Math.max(1, Math.floor((inner + 12) / (least + 12)));
      width = Math.max(40, (inner - 12 * (columns - 1)) / columns);
    }
    return imageWidth(width, window.devicePixelRatio);
  }

  /** One title beside many results would say that it is the best of them. */
  get _layout() {
    const { layout } = this._config;
    return layout === "featured" && this._query ? "grid" : layout;
  }

  /** The address of a picture. A path of Home Assistant or nothing. */
  _address(path) {
    return path ? this._hass.hassUrl(path) : null;
  }

  /* ---------- Drawing ---------- */

  _update() {
    this._action = tapAction(this._config);
    if (this.isConnected) this._follow();
    if (this._config.show_now_playing) {
      const { entities, devices } = this._hass;
      if (this._registry?.entities !== entities || this._registry?.devices !== devices) {
        this._registry = { entities, devices };
        this._players = silomaticPlayers(this._hass);
      }
      this._watching = watchedNow(this._hass, this._players);
    } else this._watching = undefined;
    this._draw();
    this._details.update();
  }

  _draw() {
    if (!this._config || !this._hass || !this._t) return;
    const { _config: config, _t: t, _shelf: shelf } = this;
    const { items } = shelf;
    const empty = shelf.loaded && !items.length;
    const waiting = Boolean(config.entity) && !shelf.loaded && !shelf.error;
    const searching = Boolean(config.show_search && this._query);

    setText(this._heading, config.title);
    this._updateCount(searching);
    this._header.hidden = !config.title && this._count.hidden;
    this._searchForm.hidden = !config.show_search;
    if (this._field.placeholder !== t("library_search")) {
      this._field.placeholder = t("library_search");
      setAttribute(this._field, "aria-label", t("library_search"));
    }

    this._updateNote({ empty, searching });
    this._updateShelf(waiting);
    this._updateFoot();
    setAttribute(this._root, "aria-busy", String(shelf.loading || shelf.loadingMore));
    // A field to search with is worth showing even over an empty shelf.
    this._setHidden(config.empty === "hide" && empty && !config.show_search);
    this._speak({ empty, waiting, searching });
    this._watchFailure();
    if (shelf.loaded && !this._rights) {
      // For the details, which should not have to wait for it.
      this._rights = true;
      this._library?.overview().catch(() => {});
    }
  }

  _updateCount(searching) {
    const { total } = this._shelf;
    const counted = searching || this._config.source === "library";
    const key = searching ? "library_results" : "library_titles";
    // Without a title there is no line for it, and none is made for a number.
    setText(
      this._count,
      counted && total && this._config.title ? this._t(key, { count: total }) : "",
    );
  }

  _updateNote({ empty, searching }) {
    const { _config: config, _t: t, _shelf: shelf } = this;
    let text = null;
    let problem = false;
    if (!config.entity) text = t("library_choose_player");
    else if (shelf.error) {
      text = errorText(shelf.error, t);
      problem = true;
    } else if (empty && searching) text = t("library_empty_search", { query: this._query });
    else if (empty) text = t(`library_empty_${config.source}`);
    this._note.hidden = !text;
    if (!text) return;
    setText(this._noteText, text);
    this._note.classList.toggle("problem", problem);
    setAttribute(this._noteIcon, "icon", problem ? "mdi:alert-circle-outline" : "mdi:bookshelf");
    setText(this._retryButton, problem && canRetry(shelf.error) ? t("library_retry") : "");
    setAttribute(this._retryButton, "aria-disabled", String(shelf.loading));
  }

  _updateShelf(waiting) {
    const { _config: config, _shelf: shelf, _layout: layout } = this;
    const { items } = shelf;
    const featured = layout === "featured";
    this._row.dataset.layout = featured ? "carousel" : layout;
    this._list.style.setProperty("--columns", config.columns ?? "");
    this._list.classList.toggle("fixed", Boolean(config.columns) && layout === "grid");
    this._root.classList.toggle("with-facts", config.show_rating || config.show_runtime || config.show_genres);
    this._root.classList.toggle("no-titles", !config.show_title);

    this._heroBox.hidden = !featured || !(items.length || waiting);
    this._heroBox.classList.toggle("blank-hero", waiting);
    if (featured && items.length) {
      this._hero ??= new Hero(this);
      this._hero.update(items[0]);
      setChildren(this._heroBox, [this._hero.element]);
    } else setChildren(this._heroBox, []);

    const rest = featured ? items.slice(1) : items;
    const present = new Set(rest.map((item) => item.content_id));
    for (const known of this._tiles.keys()) if (!present.has(known)) this._tiles.delete(known);
    const nodes = rest.map((item) => {
      let tile = this._tiles.get(item.content_id);
      if (!tile) this._tiles.set(item.content_id, (tile = new Tile(this)));
      tile.update(item);
      return tile.element;
    });
    // As many as are asked for, but no more than a wide card can hold.
    let blanks = 0;
    if (waiting) blanks = Math.min(config.limit, layout === "list" ? 4 : 12);
    else if (shelf.loadingMore) blanks = layout === "list" ? 2 : 3;
    this._blanks ??= [];
    while (this._blanks.length < blanks) this._blanks.push(skeleton());
    const hadFocus = this._list.contains(this.shadowRoot.activeElement);
    const { firstElementChild: first, scrollLeft } = this._list;
    setChildren(this._list, [...nodes, ...this._blanks.slice(0, blanks)]);
    if (first !== this._list.firstElementChild && Math.abs(scrollLeft) < 4) this._stayAtStart();
    if (hadFocus && !this._list.contains(this.shadowRoot.activeElement)) {
      this._list.querySelector("button")?.focus({ preventScroll: true });
    }
    this._row.hidden = !nodes.length && !blanks;
    this._back.update({ label: this._t("library_back") });
    this._forward.update({ label: this._t("library_forward") });
    this._onScroll();
  }

  _updateFoot() {
    const { _t: t, _shelf: shelf } = this;
    const failed = Boolean(shelf.moreError);
    const button = failed || (this._layout === "grid" && shelf.cursor);
    this._foot.hidden = !button;
    setText(this._moreNote, failed ? t("library_more_failed") : "");
    setText(this._more, button ? t(failed ? "library_retry" : "library_more") : "");
    setAttribute(this._more, "aria-disabled", String(shelf.loadingMore || shelf.loading));
  }

  _speak({ empty, waiting, searching }) {
    if (waiting) return;
    const { _t: t, _shelf: shelf } = this;
    if (shelf.error || empty) this._announce(this._noteText.textContent, this._noteText.textContent);
    else if (searching) {
      // With further pages to come, only the number on show is known.
      const known = shelf.total ?? (shelf.cursor ? null : shelf.items.length);
      const spoken =
        known === null
          ? t("library_titles", { count: shelf.items.length })
          : t("library_results", { count: known });
      this._announce(`?${this._query}`, spoken);
    } else this._announce("shelf", "");
  }

  /** The error stays on the card until a reading succeeds. Try on, ever less often. */
  _watchFailure() {
    const { error, loading } = this._shelf;
    if (loading) return;
    clearTimeout(this._retryTimer);
    if (!error) {
      this._failures = 0;
      return;
    }
    if (!this._stop) return;
    const wait = Math.min(RETRY_FIRST * 2 ** this._failures, RETRY_LAST);
    this._retryTimer = setTimeout(() => {
      this._failures += 1;
      this._refresh();
    }, wait);
  }

  _clearTiles() {
    this._tiles?.clear();
    this._hero = undefined;
  }

  /* ---------- Scrolling and pages ---------- */

  /**
   * Show a title that came in front of the first. The browser holds on to the
   * one that the row had snapped to, and the new one would be out of sight.
   */
  _stayAtStart() {
    const { style } = this._list;
    style.scrollSnapType = "none";
    this._list.scrollLeft = 0;
    requestAnimationFrame(() => {
      style.scrollSnapType = "";
    });
  }

  _onScroll() {
    if (!this._config || this._row.hidden) return;
    const { _list: list, _shelf: shelf } = this;
    const { layout } = this._row.dataset;
    if (layout === "grid") {
      this._back.button.hidden = true;
      this._forward.button.hidden = true;
      return;
    }
    const sideways = layout === "carousel";
    const size = sideways ? list.clientWidth : list.clientHeight;
    // Counted from the start, which is on the right in some languages.
    const offset = Math.abs(sideways ? list.scrollLeft : list.scrollTop);
    const left = (sideways ? list.scrollWidth : list.scrollHeight) - size - offset;
    this._back.button.hidden = !sideways || offset < 4;
    this._forward.button.hidden = !sideways || left < 4 || !shelf.loaded;
    if (size && left < size && shelf.loaded && !shelf.moreError && !this.hidden) shelf.more();
  }

  async _showMore() {
    if (this._more.getAttribute("aria-disabled") === "true") return;
    const known = this._shelf.items.length;
    const focused = this.shadowRoot.activeElement === this._more;
    await this._shelf.more();
    // The button is gone with the last page. The keyboard goes on at the new titles.
    if (focused && this._foot.hidden) {
      this._list.children[known]?.querySelector("button")?.focus({ preventScroll: true });
    }
  }

  /* ---------- Actions ---------- */

  _tap(item) {
    if (this._action === "open" && item.open_url) {
      window.open(item.open_url, "_blank", "noopener,noreferrer");
    } else if (this._action === "script") this._runScript(item);
    else this._details.open(item);
  }

  /** Start the script. It gets the title's fields and the player as variables. */
  async _runScript(item) {
    const { script, entity } = this._config;
    if (this._starting) return;
    this._starting = true;
    const done = await this._call("script", "turn_on", script, {
      variables: scriptVariables(item, entity),
    });
    this._starting = false;
    if (!done) return;
    const message = this._t("library_script_started", { name: this._scriptName });
    fire(this, "hass-notification", { message });
    this._say(message);
  }

  /**
   * Start a title on a TV. Returns null, or the reason why it did not start.
   *
   * Silomatic answers once Silo sees the title play there, or gives up waiting.
   * Home Assistant's own message would appear behind the dialog, so the reason
   * is read here, in the same way.
   */
  async _playOn(entityId, item) {
    const hass = this._hass;
    try {
      await hass.callService(
        "media_player",
        "play_media",
        { media_content_id: item.content_id, media_content_type: item.media_type },
        { entity_id: entityId },
        false,
      );
      return null;
    } catch (error) {
      const { translation_domain: domain, translation_key: key, translation_placeholders: values } = error ?? {};
      if (!domain || !key) return "";
      try {
        const localize = await hass.loadBackendTranslation("exceptions", domain);
        return localize(`component.${domain}.exceptions.${key}.message`, values) || "";
      } catch {
        return "";
      }
    }
  }

  get _scriptName() {
    const { script } = this._config;
    return this._hass.states[script]?.attributes.friendly_name || script;
  }

  /** Set watched or favorite. Returns the kind of the failure, or null. */
  async _write(item, change) {
    try {
      await this._library.setState(item.content_id, change);
    } catch (error) {
      return error;
    }
    // Silomatic reports the change as well, but the shelf need not wait for it.
    for (const shown of this._shelf.items) {
      if (shown.content_id === item.content_id) Object.assign(shown, withMark(shown, change));
    }
    this._draw();
    return null;
  }
}
