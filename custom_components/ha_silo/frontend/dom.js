/** Small helpers to build the cards. Text only ever goes in as text. */

/**
 * Create an element.
 *
 * `props` are properties, except `class`, `aria-*` and `on` (event listeners).
 */
export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name === "class") element.className = value;
    else if (name === "on") {
      for (const [type, listener] of Object.entries(value)) element.addEventListener(type, listener);
    } else if (name.startsWith("aria-") || name === "role") element.setAttribute(name, value);
    else element[name] = value;
  }
  element.append(...children);
  return element;
}

export function icon(name) {
  const element = h("ha-icon", { "aria-hidden": "true" });
  setIcon(element, name);
  return element;
}

export function setIcon(element, name) {
  if (element.getAttribute("icon") !== name) element.setAttribute("icon", name);
}

/** Set a text, and show the element only when there is one. */
export function setText(element, text) {
  const value = text ?? "";
  if (element.textContent !== value) element.textContent = value;
  if (element.hidden === Boolean(value)) element.hidden = !value;
}

export function setAttribute(element, name, value) {
  if (element.getAttribute(name) !== value) element.setAttribute(name, value);
}

/** Send an event to Home Assistant, out of the shadow root. */
export function fire(element, type, detail = {}) {
  element.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true }));
}

/**
 * Call `close` for a press that begins and ends beside a dialog.
 *
 * Such a press arrives at the dialog itself. So does one on the edge that the
 * dialog leaves free on a phone, and that one is inside of it.
 */
export function onPressBeside(dialog, close) {
  let began = false;
  const isBeside = ({ target, clientX: x, clientY: y }) => {
    if (target !== dialog) return false;
    const { left, top, right, bottom } = dialog.getBoundingClientRect();
    return x < left || x > right || y < top || y > bottom;
  };
  dialog.addEventListener("pointerdown", (event) => {
    began = isBeside(event);
  });
  dialog.addEventListener("click", (event) => {
    if (began && isBeside(event)) close();
  });
}

/** A line of somebody else's text, which may run in the other direction. */
export function foreignLine(className) {
  const line = h("span", { class: className, dir: "auto" });
  return {
    line,
    set(value) {
      setText(line, value);
      if (line.hidden === Boolean(value)) line.hidden = !value;
    },
  };
}

/** A button that shows an icon and has a name for screen readers. */
export function iconButton(className, iconName, onClick) {
  const image = icon(iconName);
  const button = h("button", { type: "button", class: `button ${className}` }, image);
  button.addEventListener("click", () => {
    // Kept focusable while an action runs, or the keyboard would lose its place.
    if (button.getAttribute("aria-disabled") !== "true") onClick();
  });
  return {
    button,
    update({ icon: name = iconName, label, disabled = false, hidden = false }) {
      setIcon(image, name);
      setAttribute(button, "aria-label", label);
      if (button.title !== label) button.title = label;
      setAttribute(button, "aria-disabled", String(disabled));
      button.hidden = hidden;
    },
  };
}

/** Milliseconds in which the second tap counts. */
const CONFIRM_TIME = 4000;
/** A second tap this soon is the end of a double tap, not a decision. */
const DOUBLE_TAP_TIME = 400;

/** The stop button. It asks for a second tap, because somebody is watching. */
export class StopButton {
  constructor(onStop, onArmed) {
    this._text = h("span", { class: "stop-text" });
    this.button = h("button", { type: "button", class: "button stop" }, icon("mdi:stop"), this._text);
    this._onStop = onStop;
    this._onArmed = onArmed;
    this._armedAt = null;
    this._timer = undefined;
    this.button.addEventListener("click", () => this._tap());
  }

  /** `session` says whose playback it is. The first tap does not hold for another. */
  update({ t, hidden, disabled, session }) {
    if (hidden || disabled || session !== this._session) this.disarm();
    this._session = session;
    this._t = t;
    this.button.hidden = hidden;
    setAttribute(this.button, "aria-disabled", String(Boolean(disabled)));
    this._show();
  }

  disarm() {
    clearTimeout(this._timer);
    if (this._armedAt === null) return;
    this._armedAt = null;
    this._show();
  }

  _show() {
    if (!this._t) return;
    const armed = this._armedAt !== null;
    const label = this._t(armed ? "stop_confirm" : "stop");
    this.button.classList.toggle("armed", armed);
    setAttribute(this.button, "aria-label", label);
    if (this.button.title !== label) this.button.title = label;
    setText(this._text, armed ? label : "");
  }

  _tap() {
    if (this.button.getAttribute("aria-disabled") === "true") return;
    const now = performance.now();
    if (this._armedAt === null) {
      this._armedAt = now;
      this._timer = setTimeout(() => this.disarm(), CONFIRM_TIME);
      this._show();
      this._onArmed?.(this._t("stop_confirm"));
    } else if (now - this._armedAt >= DOUBLE_TAP_TIME) {
      this.disarm();
      this._onStop();
    }
  }
}

/** A poster that gives way to an icon while there is no picture. */
export class Poster {
  constructor(onChange) {
    this._image = h("img", { alt: "", decoding: "async", draggable: false, hidden: true });
    this._placeholder = icon("mdi:movie-open-outline");
    this.nodes = [this._placeholder, this._image];
    this._source = null;
    this._image.addEventListener("load", () => this._show(true, onChange));
    this._image.addEventListener("error", () => this._show(false, onChange));
  }

  update(source) {
    if (source === this._source) return;
    this._source = source;
    if (source) this._image.src = source;
    else {
      this._image.removeAttribute("src");
      this._show(false);
    }
  }

  get visible() {
    return !this._image.hidden;
  }

  _show(visible, onChange) {
    this._image.hidden = !visible;
    this._placeholder.hidden = visible;
    onChange?.();
  }
}

/** Turn a list of children into `nodes`, moving only those that are out of place. */
export function setChildren(container, nodes) {
  const wanted = new Set(nodes);
  for (const child of [...container.children]) if (!wanted.has(child)) child.remove();
  nodes.forEach((node, index) => {
    // Moving a node drops the focus in it.
    if (container.children[index] !== node) {
      container.insertBefore(node, container.children[index] ?? null);
    }
  });
}

/** Milliseconds before a picture that failed is asked for once more. */
const PICTURE_RETRY = 3000;

/**
 * A picture of the library, over an icon that stays until it is there.
 *
 * It is laid out from the start, as browsers do not load a hidden one lazily.
 */
export class Picture {
  constructor({ onFail, lazy = true } = {}) {
    this.image = h("img", {
      alt: "",
      decoding: "async",
      draggable: false,
      loading: lazy ? "lazy" : "eager",
    });
    this.image.classList.add("waiting");
    this._source = null;
    this._tries = 0;
    this.image.addEventListener("load", () => this.image.classList.remove("waiting"));
    this.image.addEventListener("error", () => {
      this.image.classList.add("waiting");
      this._tries += 1;
      const source = this._source;
      if (!source) return;
      if (this._tries > 1) {
        onFail?.();
        return;
      }
      this._timer = setTimeout(() => {
        if (source !== this._source) return;
        this.image.removeAttribute("src");
        this.image.src = source;
      }, PICTURE_RETRY);
    });
  }

  /** Show another address. The same one again changes nothing, also after it failed. */
  update(source) {
    if (source === this._source) return;
    clearTimeout(this._timer);
    this._source = source;
    this._tries = 0;
    this.image.classList.add("waiting");
    if (source) this.image.src = source;
    else this.image.removeAttribute("src");
  }
}

/** The icon and the word for playing or paused, as the first thing in a line. */
export function setStateIcon(element, state) {
  setIcon(element, state === "paused" ? "mdi:pause" : "mdi:play");
}

/** Show texts as badges and reuse the ones that are there. */
export function setBadges(container, texts) {
  while (container.children.length > texts.length) container.lastChild.remove();
  texts.forEach((text, index) => {
    const badge = container.children[index] ?? container.appendChild(h("bdi", { class: "badge" }));
    setText(badge, text);
  });
  container.hidden = !texts.length;
}
