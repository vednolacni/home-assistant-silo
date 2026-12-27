/** Simple stand-ins for the elements of Home Assistant that the cards use. */

/** Own drawings on a 24 by 24 grid: [path, whether it is an outline]. */
const ICONS = {
  "mdi:play": ["M8 5v14l11-7z"],
  "mdi:pause": ["M6 5h4v14H6zM14 5h4v14h-4z"],
  "mdi:stop": ["M6 6h12v12H6z"],
  "mdi:power": ["M12 3v9M7 6.5a7.5 7.5 0 1 0 10 0", true],
  "mdi:volume-high": ["M4 9.5v5h3.5L12 19V5L7.5 9.5zM15 9a4 4 0 0 1 0 6M17.5 6a8 8 0 0 1 0 12", true],
  "mdi:volume-off": ["M4 9.5v5h3.5L12 19V5L7.5 9.5zM15.5 9.5l5 5M20.5 9.5l-5 5", true],
  "mdi:volume-plus": ["M3 9.5v5h3.5L11 19V5L6.5 9.5zM14 12h7M17.5 8.5v7", true],
  "mdi:volume-minus": ["M3 9.5v5h3.5L11 19V5L6.5 9.5zM14 12h7", true],
  "mdi:send": ["M3 4l19 8-19 8v-6l12-2-12-2z"],
  "mdi:movie-open-outline": ["M3 10h18v10H3zM3 10l1-4 17-2 .5 3L3 10M8 5.5l2 3.5M14 4.8l2 3.4", true],
  "mdi:television-classic": ["M3 8h18v11H3zM8 3l4 5 4-5M16 11v5", true],
  "mdi:television-classic-off": ["M3 8h18v11H3zM8 3l4 5 4-5M3 3l18 18", true],
  "mdi:television": ["M3 5h18v12H3zM8 20h8", true],
  "mdi:sofa-outline": ["M6 11V6h12v5M3 11h3v4h12v-4h3v7H3zM5 18v2M19 18v2", true],
  "mdi:check-circle-outline": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 12l3 3 5-6", true],
  "mdi:information-outline": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 11v6M12 7v1.5", true],
  "mdi:alert-circle-outline": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v6M12 15.5V17", true],
  "mdi:magnify": ["M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13M15.5 15.5L21 21", true],
  "mdi:close": ["M5.5 5.5l13 13M18.5 5.5l-13 13", true],
  "mdi:check": ["M5 12.5l4.5 4.5L19 7.5", true],
  "mdi:eye-outline": ["M2.5 12Q12 1.5 21.5 12Q12 22.5 2.5 12M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6", true],
  "mdi:heart": ["M12 20C-4 9.500 6 .5 12 7.500 18 .5 28 9.500 12 20z"],
  "mdi:heart-outline": ["M12 19.500C-2 9.500 7 2 12 8 17 2 26 9.500 12 19.500z", true],
  "mdi:open-in-new": ["M10 5H5v14h14v-5M14 4h6v6M20 4l-9 9", true],
  "mdi:filmstrip": ["M4 4h16v16H4zM8 4v16M16 4v16M4 12h16", true],
  "mdi:script-text-outline": ["M7 4h10v14a2 2 0 0 0 4 0v-2M7 4v13H4v1a2 2 0 0 0 2 2h13M10 9h4M10 13h4", true],
  "mdi:bookshelf": ["M4 4v16M8 4v16M4 4h4M4 20h4M12 7v13M16 7v13M12 7h4M12 20h4M18.500 6l3 13", true],
  "mdi:chevron-left": ["M15 5l-7 7 7 7", true],
  "mdi:chevron-right": ["M9 5l7 7-7 7", true],
  "mdi:chevron-down": ["M5 9l7 7 7-7", true],
  "mdi:arrow-left": ["M20 12H5M11 6l-6 6 6 6", true],
  "mdi:text-short": ["M4 9h16M4 14h10", true],
};

class DemoIcon extends HTMLElement {
  static observedAttributes = ["icon"];

  connectedCallback() {
    this.attributeChangedCallback();
  }

  attributeChangedCallback() {
    const root = this.shadowRoot ?? this.attachShadow({ mode: "open" });
    const name = this.getAttribute("icon");
    if (name && !ICONS[name]) console.error(`The demo has no drawing for ${name}`);
    const [path, outline] = ICONS[name] ?? [""];
    const style = document.createElement("style");
    style.textContent = `
      :host { display: inline-flex; width: var(--mdc-icon-size, 24px); height: var(--mdc-icon-size, 24px); }
      svg { width: 100%; height: 100%; }
    `;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const shape = document.createElementNS(svg.namespaceURI, "path");
    shape.setAttribute("d", path);
    shape.setAttribute("fill", outline ? "none" : "currentColor");
    if (outline) {
      shape.setAttribute("stroke", "currentColor");
      shape.setAttribute("stroke-width", "2");
    }
    svg.append(shape);
    root.replaceChildren(style, svg);
  }
}

class DemoCard extends HTMLElement {
  constructor() {
    super();
    const style = document.createElement("style");
    style.textContent = `
      :host {
        display: block; position: relative; box-sizing: border-box;
        background: var(--card-background-color);
        border: 1px solid var(--divider-color); border-radius: 12px;
        color: var(--primary-text-color);
      }
    `;
    this.attachShadow({ mode: "open" }).append(style, document.createElement("slot"));
  }
}

/** Enough of Home Assistant's form to read the labels and to try the options. */
class DemoForm extends HTMLElement {
  update({ schema, data, computeLabel, computeHelper, assertConfig, hass }) {
    Object.assign(this, { schema, data, computeLabel, computeHelper, assertConfig, hass });
    assertConfig?.(data);
    this.draw();
  }

  /** Home Assistant draws the form anew with every change of a state. */
  draw() {
    this.replaceChildren(...this.schema.map((field) => this._field(field)));
    this.style.cssText = "display: grid; gap: 14px;";
  }

  _field(field) {
    if (field.type && !["grid", "expandable"].includes(field.type)) {
      // Such a field is an element of its own, made and heard as Home Assistant does it.
      const own = document.createElement(`ha-form-${field.type}`);
      Object.assign(own, {
        schema: field,
        data: this.data[field.name],
        label: this.computeLabel(field),
        helper: this.computeHelper(field),
        disabled: false,
        hass: this.hass,
      });
      // Heard from outside, as there: what the element keeps to itself must not arrive.
      const box = document.createElement("div");
      box.addEventListener("value-changed", (event) => {
        event.stopPropagation();
        this._change(event.target.schema.name, event.detail.value);
        this.draw();
      });
      box.append(own);
      return box;
    }
    if (field.type === "grid") {
      const box = document.createElement("div");
      box.style.cssText =
        "display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));";
      box.append(...field.schema.map((item) => this._field(item)));
      return box;
    }
    if (field.type === "expandable") {
      const box = document.createElement("details");
      box.open = true;
      box.style.cssText = "border: 1px solid var(--divider-color); border-radius: 8px; padding: 12px;";
      const title = document.createElement("summary");
      title.textContent = field.title;
      const inner = document.createElement("div");
      inner.style.cssText = "display: grid; gap: 14px; margin-top: 12px;";
      inner.append(...field.schema.map((item) => this._field(item)));
      box.append(title, inner);
      return box;
    }
    const label = document.createElement("label");
    label.style.cssText = "display: grid; gap: 4px; align-content: start;";
    const name = document.createElement("span");
    name.textContent = this.computeLabel(field) || field.name;
    const input = this._input(field);
    if (input.type === "checkbox") label.style.gridTemplateColumns = "1fr auto";
    label.append(name, input);
    const help = this.computeHelper(field);
    if (help) {
      const line = document.createElement("small");
      line.textContent = help;
      line.style.cssText = "color: var(--secondary-text-color); grid-column: 1 / -1;";
      label.append(line);
    }
    return label;
  }

  _input(field) {
    const [[kind, options]] = Object.entries(field.selector);
    const value = this.data[field.name];
    const choices =
      kind === "select"
        ? options.options
        : kind === "entity"
          ? Object.values(this.hass.states)
              .filter((item) => this._fits(item, options.filter))
              .map((item) => ({ value: item.entity_id, label: item.attributes.friendly_name }))
          : null;
    const input = document.createElement(choices ? "select" : "input");
    if (choices) {
      input.multiple = Boolean(options?.multiple);
      if (!input.multiple) input.append(new Option("", ""));
      for (const choice of choices) {
        const chosen = [value].flat().includes(choice.value);
        input.append(new Option(choice.label, choice.value, chosen, chosen));
      }
    } else if (kind === "boolean") {
      input.type = "checkbox";
      input.checked = value ?? field.default === true;
    } else {
      input.type = kind === "number" ? "number" : "text";
      input.value = value ?? "";
    }
    input.addEventListener("change", () => {
      const read = {
        boolean: () => input.checked,
        number: () => (input.value ? Number(input.value) : undefined),
      }[kind];
      const chosen = input.multiple
        ? [...input.selectedOptions].map((option) => option.value)
        : input.value || undefined;
      this._change(field.name, read ? read() : chosen);
    });
    return input;
  }

  _change(name, value) {
    this.data = { ...this.data, [name]: value };
    this.assertConfig?.(this.data);
    this.dispatchEvent(new CustomEvent("value-changed", { detail: { value: this.data } }));
  }

  _fits(stateObj, filter = {}) {
    const domain = stateObj.entity_id.split(".")[0];
    const platform = this.hass.entities[stateObj.entity_id]?.platform;
    return (
      (!filter.domain || [filter.domain].flat().includes(domain)) &&
      (!filter.integration || filter.integration === platform)
    );
  }
}

/** Home Assistant's choice from a list. Like that one, it knows no value but text. */
class DemoSelector extends HTMLElement {
  connectedCallback() {
    this.draw();
  }

  set value(value) {
    this._value = value;
    this.draw();
  }

  draw() {
    if (!this.isConnected) return;
    const label = document.createElement("label");
    label.style.cssText = "display: grid; gap: 4px;";
    const input = document.createElement("select");
    for (const { value, label: name } of this.selector.select.options) {
      input.append(new Option(name, value, false, typeof value === "string" && value === this._value));
    }
    input.addEventListener("change", () => {
      this.dispatchEvent(
        new CustomEvent("value-changed", { detail: { value: input.value }, bubbles: true, composed: true }),
      );
    });
    const help = document.createElement("small");
    help.textContent = this.helper ?? "";
    help.style.cssText = "color: var(--secondary-text-color);";
    label.append(this.label ?? "", input, help);
    this.replaceChildren(label);
  }
}

/** The cards wait for this name and read the language of the editor from it. */
class DemoApp extends HTMLElement {}

customElements.define("ha-icon", DemoIcon);
customElements.define("ha-card", DemoCard);
customElements.define("ha-form", DemoForm);
customElements.define("ha-selector", DemoSelector);
customElements.define("home-assistant", DemoApp);
