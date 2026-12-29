/**
 * The titles on a shelf: the first page, further pages, and reading them again.
 * Without access to the page, so that Node can test it.
 */

import { appendItems, errorCode, MAX_LIMIT } from "./library.js";

/** After these the titles on the shelf are no longer this user's to see. */
const CLOSED = ["unauthorized", "not_supported"];

export class Shelf {
  /** `read` fetches a page, `onChange` hears of everything worth drawing. */
  constructor(read, onChange) {
    this._read = read;
    this._onChange = onChange;
    this._round = 0;
    this._clear();
  }

  _clear() {
    this.items = [];
    this.cursor = null;
    this.total = null;
    /** Whether the first page of the present question has been answered. */
    this.loaded = false;
    this.loading = false;
    this.loadingMore = false;
    this.error = null;
    this.moreError = null;
    this._again = false;
    this._restarted = false;
  }

  /** Ask another question. The titles of the old one go. */
  ask(request, limit) {
    this._request = request;
    this._limit = limit;
    this._pageSize = limit;
    this._clear();
    return this.refresh();
  }

  /** Read what is shown again, and keep showing it meanwhile. */
  async refresh() {
    if (!this._request) return;
    if (this.loading) {
      // The running one may have begun before the change. Another follows it.
      this._again = true;
      return;
    }
    const round = (this._round += 1);
    this.loading = true;
    this.loadingMore = false;
    this._onChange();
    // A cursor only fits pages of its own size, so the size stays with it.
    const wanted = Math.max(this._limit, this.items.length);
    const pageSize = Math.min(wanted, MAX_LIMIT);
    try {
      let items = [];
      let page;
      do {
        page = await this._read(this._page(pageSize, page?.cursor));
        if (round !== this._round) return;
        items = appendItems(items, page.items);
      } while (page.cursor && page.items.length && items.length < wanted);
      this.items = items;
      this.cursor = page.cursor;
      this.total = page.total;
      this._pageSize = pageSize;
      this.loaded = true;
      this.error = null;
      this.moreError = null;
    } catch (error) {
      if (round !== this._round) return;
      const code = errorCode(error);
      if (CLOSED.includes(code)) {
        this.items = [];
        this.cursor = null;
        this.loaded = false;
      }
      // Titles that were readable a moment ago are better than an error.
      if (!this.loaded) this.error = code;
    }
    this.loading = false;
    if (this._again) {
      this._again = false;
      this.refresh();
      return;
    }
    this._onChange();
  }

  /** Fetch the next page, if there is one and nothing is on its way. */
  async more() {
    if (!this.cursor || this.loading || this.loadingMore) return;
    const round = this._round;
    const { cursor } = this;
    this.loadingMore = true;
    this.moreError = null;
    this._onChange();
    try {
      const page = await this._read(this._page(this._pageSize, cursor));
      if (round !== this._round) return;
      this.items = appendItems(this.items, page.items);
      this.cursor = page.cursor === cursor ? null : page.cursor;
      this._restarted = false;
    } catch (error) {
      if (round !== this._round) return;
      const code = errorCode(error);
      this.loadingMore = false;
      if (code === "invalid_format" && !this._restarted) {
        // The server no longer knows the cursor. A new one comes with the start.
        this._restarted = true;
        await this.refresh();
        return;
      }
      this.moreError = code;
    }
    this.loadingMore = false;
    this._onChange();
  }

  _page(limit, cursor) {
    return { ...this._request, limit, ...(cursor && { cursor }) };
  }
}
