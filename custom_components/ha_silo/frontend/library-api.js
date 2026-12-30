/**
 * The library card's line to ha-silo: commands and one subscription per profile,
 * over the connection that Home Assistant's own pages use.
 */

import {
  errorCode,
  readDetails,
  readEpisodes,
  readOverview,
  readPage,
  readProfiles,
} from "./library.js";

const PREFIX = "ha_silo/library/";
/** Milliseconds before a subscription that failed is tried again, and the most. */
const RETRY_FIRST = 5000;
const RETRY_LAST = 60000;
/**
 * Milliseconds after which titles are read again even though nothing changed.
 * The addresses of their pictures are signed and good for at least 16 hours
 * more when they are handed out. On a page that stays open they have to be renewed.
 */
const LONGEST_REST = 12 * 3600 * 1000;

/** The library as one profile sees it. Cards share it. */
export class Library {
  constructor(connection, entityId, profile) {
    this._connection = connection;
    this._entityId = entityId;
    /** What every command names. A player stands for its profile by itself. */
    this._whose = { entity_id: entityId, ...(profile && { profile }) };
    this._running = new Map();
    this._listeners = new Set();
    /** Counts subscriptions, so that a late answer to an older one is known. */
    this._attempt = 0;
    this._failures = 0;
    this._onReady = () => {
      // The numbers of the old connection mean nothing on the new one.
      this._unsubscribe = undefined;
      this._forget();
      this._subscribe(true);
    };
  }

  /* ---------- Commands ---------- */

  /** Send a command, or wait for the same one that is on its way already. */
  _ask(command, params = this._whose) {
    const message = { type: PREFIX + command, ...params };
    const key = JSON.stringify(message);
    let running = this._running.get(key);
    if (!running) {
      running = this._connection.sendMessagePromise(message).finally(() => {
        if (this._running.get(key) === running) this._running.delete(key);
      });
      this._running.set(key, running);
    }
    return running;
  }

  items = async (request) => readPage(await this._ask("items", { ...this._whose, ...request }));

  async details(contentId, width) {
    return readDetails(
      await this._ask("item", {
        ...this._whose,
        content_id: contentId,
        ...(width && { image_width: width }),
      }),
    );
  }

  async episodes(seriesId, seasonNumber) {
    return readEpisodes(
      await this._ask("episodes", {
        ...this._whose,
        series_id: seriesId,
        season_number: seasonNumber,
      }),
    );
  }

  /** The profiles to choose from. Only the library entity has them. */
  async profiles() {
    return readProfiles(await this._ask("profiles", { entity_id: this._entityId }));
  }

  /** Libraries and rights of the profile. Read once, until something changes. */
  overview() {
    this._overview ??= this._ask("overview")
      .then(readOverview)
      .catch((error) => {
        this._overview = undefined;
        throw error;
      });
    return this._overview;
  }

  async setState(contentId, change) {
    // Never shared: two taps are two wishes.
    await this._connection.sendMessagePromise({
      type: `${PREFIX}set_state`,
      ...this._whose,
      content_id: contentId,
      ...change,
    });
  }

  /* ---------- Changes ---------- */

  /** Call `listener` whenever titles should be read again. Returns the way out. */
  listen(listener) {
    this._listeners.add(listener);
    if (this._listeners.size === 1) {
      this._connection.addEventListener("ready", this._onReady);
      this._rest();
      this._subscribe(false);
    }
    return () => {
      if (!this._listeners.delete(listener) || this._listeners.size) return;
      this._connection.removeEventListener("ready", this._onReady);
      clearTimeout(this._resting);
      this._end();
      // Nobody hears of changes from here on, so nothing may be remembered.
      this._forget();
    };
  }

  /** The integration was away and is back. It forgot the subscription. */
  renew() {
    if (!this._listeners.size || Date.now() - (this._renewed ?? 0) < 1000) return;
    this._renewed = Date.now();
    this._end();
    this._forget();
    this._subscribe(true);
  }

  _forget() {
    this._running.clear();
    this._overview = undefined;
  }

  /** Have everybody read again when nothing else leads to it for long. */
  _rest() {
    clearTimeout(this._resting);
    this._resting = setTimeout(() => this._notify(), LONGEST_REST);
  }

  _notify() {
    if (!this._listeners.size) return;
    this._rest();
    // What is on its way may have been read before the change.
    this._running.clear();
    for (const listener of [...this._listeners]) listener();
  }

  _end() {
    this._attempt += 1;
    clearTimeout(this._retry);
    this._failures = 0;
    const unsubscribe = this._unsubscribe;
    this._unsubscribe = undefined;
    // It fails when the other side is gone, which is just as well.
    Promise.resolve(unsubscribe?.()).catch(() => {});
  }

  /**
   * Subscribe, and try again when that fails.
   *
   * The connection could renew subscriptions by itself, but only once: right
   * after a restart ha-silo is not set up yet, and the renewal would be lost.
   */
  async _subscribe(missedSomething) {
    this._attempt += 1;
    const attempt = this._attempt;
    clearTimeout(this._retry);
    // Without a connection there is nothing to do until it reports back.
    if (this._connection.connected === false) return;
    try {
      const unsubscribe = await this._connection.subscribeMessage(
        () => {
          if (attempt === this._attempt) this._notify();
        },
        { type: `${PREFIX}subscribe`, ...this._whose },
        { resubscribe: false },
      );
      if (attempt !== this._attempt) {
        Promise.resolve(unsubscribe()).catch(() => {});
        return;
      }
      this._unsubscribe = unsubscribe;
      this._failures = 0;
      if (missedSomething) this._notify();
    } catch (error) {
      if (attempt !== this._attempt) return;
      const lasting = ["unauthorized", "not_supported"].includes(errorCode(error));
      const wait = lasting ? RETRY_LAST : Math.min(RETRY_FIRST * 2 ** this._failures, RETRY_LAST);
      this._failures += 1;
      this._retry = setTimeout(() => this._subscribe(true), wait);
    }
  }
}

const libraries = new WeakMap();

/** The library behind an entity and a profile. The same one for every card on the page. */
export function libraryFor(connection, entityId, profile) {
  let known = libraries.get(connection);
  if (!known) libraries.set(connection, (known = new Map()));
  const key = JSON.stringify([entityId, profile]);
  if (!known.has(key)) known.set(key, new Library(connection, entityId, profile));
  return known.get(key);
}
