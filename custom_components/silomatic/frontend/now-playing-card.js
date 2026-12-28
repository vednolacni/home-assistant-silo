/** What one Silomatic media player shows. */

import { SilomaticCard } from "./base-card.js";
import {
  foreignLine,
  h,
  icon,
  iconButton,
  Poster,
  setAttribute,
  setBadges,
  setIcon,
  setStateIcon,
  setText,
  StopButton,
} from "./dom.js";
import { nowForm } from "./editor.js";
import {
  canShowMessages,
  deviceLabel,
  formatClock,
  formatDuration,
  isActive,
  isAvailable,
  isOn,
  MAX_MESSAGE_LENGTH,
  messageOutcome,
  nowConfig,
  personLabel,
  playback,
  suggestPlayer,
  technicalBadges,
  titleLines,
  transportControls,
  volumeControls,
} from "./shared.js";

/** Milliseconds for which the answer to a message stays on the card. */
const ANSWER_TIME = 30000;

const ANSWER_ICONS = {
  success: "mdi:check-circle-outline",
  neutral: "mdi:information-outline",
  error: "mdi:alert-circle-outline",
};

export class NowPlayingCard extends SilomaticCard {
  static getConfigForm() {
    return nowForm();
  }

  static getStubConfig(hass) {
    return { entity: suggestPlayer(hass), layout: "horizontal", idle: "compact" };
  }

  constructor() {
    super();
    this._busy = false;
    this._sending = false;
    this._build();
  }

  getCardSize() {
    if (!isActive(this._hass?.states[this._config?.entity])) return 1;
    return this._config.layout === "cover" ? 9 : 5;
  }

  getGridOptions() {
    return { columns: 12, rows: "auto", min_columns: 6 };
  }

  _parseConfig(config) {
    return nowConfig(config);
  }

  _isAffected(previous, hass) {
    const { entity, power_entity: power, volume_entity: volume } = this._config;
    return [entity, power, volume].some((id) => id && previous.states[id] !== hass.states[id]);
  }

  /* ---------- Building ---------- */

  _build() {
    const openDetails = () => {
      if (this._config.entity) this._moreInfo(this._config.entity);
    };

    // One quiet line, for everything but playback.
    this._quietIcon = icon("mdi:television-classic");
    this._quietName = foreignLine("quiet-name");
    this._quietText = foreignLine("quiet-text");
    this._quietButton = h(
      "button",
      { type: "button", class: "plain quiet-details", on: { click: openDetails } },
      this._quietIcon,
      h("span", { class: "quiet-lines" }, this._quietName.line, this._quietText.line),
    );
    this._quiet = h("div", { class: "quiet" }, this._quietButton);

    this._poster = new Poster(() => this._syncArtwork());
    // The title opens the same dialog, so this one is for fingers only.
    this._posterButton = h(
      "button",
      {
        type: "button",
        class: "plain poster",
        tabIndex: -1,
        "aria-hidden": "true",
        on: { click: openDetails },
      },
      ...this._poster.nodes,
    );

    this._stateIcon = icon("mdi:play");
    this._stateText = h("span", { class: "state-text", dir: "auto" });
    this._person = foreignLine("person");
    this._title = foreignLine("title");
    this._subtitle = foreignLine("subtitle");
    this._device = foreignLine("device");
    this._badges = h("div", { class: "badges" });
    this._info = h(
      "div",
      { class: "info" },
      h("div", { class: "eyebrow" }, this._stateIcon, this._stateText, this._person.line),
      h(
        "button",
        { type: "button", class: "plain details", on: { click: openDetails } },
        this._title.line,
        this._subtitle.line,
      ),
      this._device.line,
      this._badges,
    );

    this._bar = h("div", { class: "bar-fill" });
    this._track = h("div", { class: "bar" }, this._bar);
    this._elapsed = h("span", { class: "elapsed", dir: "auto" });
    this._remaining = h("span", { class: "remaining", dir: "auto" });
    this._progress = h(
      "div",
      { class: "progress" },
      this._track,
      h("div", { class: "times" }, this._elapsed, this._remaining),
    );

    this._toggle = iconButton("toggle", "mdi:pause", () => this._transport(this._toggleAction));
    this._stop = new StopButton(
      () => this._transport("stop"),
      (text) => this._say(text),
    );
    this._power = iconButton("power", "mdi:power", () => this._switchPower());
    this._transportRow = h("div", { class: "transport" }, this._toggle.button, this._stop.button);
    this._buildVolume();
    this._controls = h("div", { class: "controls" }, this._transportRow, this._volume);
    this._buildMessage();

    this._rest = h("div", { class: "rest" }, this._progress, this._controls, this._message);
    this._playing = h("div", { class: "now" }, this._posterButton, this._info, this._rest);
    this._root.append(this._quiet, this._playing);
  }

  _buildVolume() {
    this._mute = iconButton("small", "mdi:volume-high", () =>
      this._setVolume("volume_mute", { is_volume_muted: !this._volumeState.muted }),
    );
    this._slider = h("input", { type: "range", min: "0", max: "100", step: "1", class: "slider" });
    this._slider.addEventListener("input", () => {
      this._dragging = true;
      this._showLevel();
    });
    for (const end of ["pointerup", "pointercancel", "blur"]) {
      // Without a change of the value there is no "change" to end the dragging.
      this._slider.addEventListener(end, () => {
        this._dragging = false;
      });
    }
    this._slider.addEventListener("change", () => {
      this._dragging = false;
      this._setVolume("volume_set", { volume_level: Number(this._slider.value) / 100 });
    });
    this._down = iconButton("small", "mdi:volume-minus", () => this._setVolume("volume_down"));
    this._up = iconButton("small", "mdi:volume-plus", () => this._setVolume("volume_up"));
    this._volume = h(
      "div",
      { class: "volume", role: "group" },
      this._mute.button,
      this._slider,
      this._down.button,
      this._up.button,
    );
  }

  _buildMessage() {
    this._input = h("input", {
      type: "text",
      class: "message-input",
      maxLength: MAX_MESSAGE_LENGTH,
      autocomplete: "off",
      enterKeyHint: "send",
      dir: "auto",
    });
    this._input.addEventListener("input", () => {
      const full = this._input.value.length >= MAX_MESSAGE_LENGTH;
      this._answer(
        full && {
          tone: "neutral",
          text: this._t("message_limit", { limit: MAX_MESSAGE_LENGTH }),
        },
      );
      this._updateMessage();
    });
    this._send = iconButton("send", "mdi:send", () => this._form.requestSubmit());
    this._form = h("form", { class: "message-form" }, this._input, this._send.button);
    // A form lets Enter send, but not the Enter that ends a composed character.
    this._form.addEventListener("submit", (event) => {
      event.preventDefault();
      this._sendMessage();
    });
    this._answerIcon = icon(ANSWER_ICONS.neutral);
    this._answerText = h("bdi");
    this._answerLine = h(
      "div",
      { class: "answer", role: "status" },
      this._answerIcon,
      this._answerText,
    );
    this._messageHint = h("div", { class: "hint", id: "message-hint", dir: "auto" });
    this._message = h(
      "div",
      { class: "message" },
      this._form,
      this._messageHint,
      this._answerLine,
    );
    this._answer(null);
  }

  /* ---------- Drawing ---------- */

  _update() {
    const config = this._config;
    const stateObj = this._hass.states[config.entity];
    this._observeClock(this._lastState, stateObj);
    this._lastState = stateObj;
    setText(this._header, config.title);

    const active = isActive(stateObj);
    // An entity that does not exist is a mistake to show, not a pause.
    this._setHidden(config.idle === "hide" && Boolean(stateObj) && !active);
    this._quiet.hidden = active;
    this._playing.hidden = !active;
    this._updatePower();
    if (active) this._updatePlaying(stateObj);
    else this._updateQuiet(stateObj);
    this._syncArtwork();
    this._setTicking(active && config.show_progress && stateObj.state === "playing");
  }

  _updateQuiet(stateObj) {
    const { entity } = this._config;
    const t = this._t;
    this._stop.disarm();
    this._quietButton.disabled = !stateObj;
    this._quietName.set(stateObj?.attributes.friendly_name);
    let text = t("nothing_playing");
    if (!entity) text = t("choose_player");
    else if (!stateObj) text = t("entity_missing", { entity });
    else if (!isAvailable(stateObj)) text = t("unavailable");
    this._quietText.set(text);
    setIcon(
      this._quietIcon,
      isAvailable(stateObj) ? "mdi:television-classic" : "mdi:television-classic-off",
    );
    // A text somebody is still writing, or its answer, outlives the playback.
    this._placeMessage(this._root);
    this._updateMessage();
    this._message.hidden =
      !this._config.show_message || !(this._input.value || !this._answerLine.hidden);
    this._announce(text, text);
  }

  _updatePlaying(stateObj) {
    const config = this._config;
    const { attributes, state } = stateObj;
    const t = this._t;

    this._posterButton.hidden = !config.show_poster;
    this._poster.update(config.show_poster ? this._picture(stateObj) : null);
    this._playing.classList.toggle("no-poster", !config.show_poster);

    const person = config.show_user ? personLabel(attributes) : null;
    const paused = state === "paused";
    setStateIcon(this._stateIcon, state);
    this._stateIcon.classList.toggle("quiet-icon", paused);
    this._person.set(person);
    // The icon says enough beside a name. Only a pause is worth a word.
    setText(this._stateText, t(state));
    this._stateText.classList.toggle("sr-only", Boolean(person) && !paused);

    const { title, subtitle } = titleLines(attributes);
    this._title.set(title ?? t("unknown_title"));
    this._subtitle.set(subtitle);
    this._device.set(config.show_device ? deviceLabel(attributes) : null);
    setBadges(
      this._badges,
      config.show_technical ? technicalBadges(attributes, t, this._numbers) : [],
    );

    this._updateTransport(stateObj);
    this._updateVolume();
    this._placeMessage(this._rest);
    this._message.hidden = !config.show_message;
    this._updateMessage();
    this._tick();

    const spoken = [title, subtitle].filter(Boolean).join(", ");
    this._announce(`${state}|${spoken}`, [t(state), person, spoken].filter(Boolean).join(", "));
  }

  _updateTransport(stateObj) {
    const t = this._t;
    const { toggle, stop } = this._config.show_controls
      ? transportControls(stateObj)
      : { toggle: null, stop: false };
    this._toggleAction = toggle;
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
      session: stateObj.attributes.session_id,
    });
    this._transportRow.hidden = !toggle && !stop;
    this._syncControls();
  }

  _updatePower() {
    const id = this._config.power_entity;
    const stateObj = id && this._hass.states[id];
    const on = isOn(stateObj);
    this._power.update({
      label: this._t(on ? "turn_off" : "turn_on", {
        name: stateObj?.attributes.friendly_name || id,
      }),
      disabled: !isAvailable(stateObj),
      hidden: !id,
    });
    this._power.button.classList.toggle("on", on);
    // The one button serves both the quiet line and the controls.
    const home = this._quiet.hidden ? this._controls : this._quiet;
    if (this._power.button.parentNode !== home) home.append(this._power.button);
  }

  _updateVolume() {
    const id = this._config.volume_entity;
    const stateObj = id && this._hass.states[id];
    const t = this._t;
    const volume = volumeControls(stateObj);
    this._volumeState = volume;
    const disabled = !isOn(stateObj);
    this._volume.hidden = !stateObj || !(volume.mute || volume.slider || volume.step);
    setAttribute(
      this._volume,
      "aria-label",
      [t("volume"), stateObj?.attributes.friendly_name].filter(Boolean).join(": "),
    );
    this._mute.update({
      icon: volume.muted ? "mdi:volume-off" : "mdi:volume-high",
      label: t(volume.muted ? "unmute" : "mute"),
      disabled,
      hidden: !volume.mute,
    });
    this._down.update({ label: t("volume_down"), disabled, hidden: !volume.step });
    this._up.update({ label: t("volume_up"), disabled, hidden: !volume.step });
    this._slider.hidden = !volume.slider;
    this._slider.disabled = disabled;
    setAttribute(this._slider, "aria-label", t("volume"));
    // A level that was just chosen stays until the speaker reports one.
    if (!this._dragging && stateObj !== this._shownVolume) {
      this._slider.value = String(volume.level);
      this._showLevel();
      this._shownVolume = stateObj;
    }
    this._syncControls();
  }

  /** The filled part of the slider. Not every browser draws it by itself. */
  _showLevel() {
    this._slider.style.setProperty("--level", `${this._slider.value}%`);
  }

  _syncControls() {
    this._controls.hidden =
      this._transportRow.hidden && this._volume.hidden && this._power.button.hidden;
  }

  /** Text goes onto the picture only when there is one. */
  _syncArtwork() {
    if (!this._config) return;
    const cover =
      this._config.layout === "cover" && this._config.show_poster && !this._playing.hidden;
    this._card.classList.toggle("cover", cover);
    this._card.classList.toggle("on-art", cover && this._poster.visible);
  }

  _tick() {
    const stateObj = this._lastState;
    const times =
      this._config.show_progress && isActive(stateObj) ? playback(stateObj, this._now) : null;
    this._progress.hidden = !times;
    if (!times) return;
    this._track.hidden = times.fraction === null;
    if (times.fraction !== null) this._bar.style.width = `${(times.fraction * 100).toFixed(2)}%`;
    setText(this._elapsed, formatClock(times.position, this._numbers));
    setText(
      this._remaining,
      times.remaining === null
        ? ""
        : this._t("time_left", { time: formatDuration(times.remaining, this._t.language) }),
    );
  }

  _disarm() {
    this._stop.disarm();
  }

  /* ---------- Actions ---------- */

  async _transport(action) {
    const service = { pause: "media_pause", resume: "media_play", stop: "media_stop" }[action];
    if (!service || this._busy) return;
    this._busy = true;
    this._updateTransport(this._lastState);
    await this._call("media_player", service, this._config.entity);
    this._busy = false;
    // Whatever came of it: the state says what is true.
    if (isActive(this._lastState)) this._updateTransport(this._lastState);
  }

  async _setVolume(service, data) {
    const done = await this._call("media_player", service, this._config.volume_entity, data);
    if (done) return;
    this._shownVolume = undefined;
    this._updateVolume();
  }

  _switchPower() {
    const id = this._config.power_entity;
    const on = isOn(this._hass.states[id]);
    this._call("homeassistant", on ? "turn_off" : "turn_on", id);
  }

  _updateMessage() {
    const label = this._t("message_label");
    if (this._input.placeholder !== label) this._input.placeholder = label;
    setAttribute(this._input, "aria-label", label);
    const possible = canShowMessages(this._lastState);
    this._input.disabled = !possible;
    setText(this._messageHint, possible ? "" : this._t("message_impossible"));
    if (possible) this._input.removeAttribute("aria-describedby");
    else setAttribute(this._input, "aria-describedby", "message-hint");
    this._send.update({
      label: this._t("message_send"),
      disabled: !possible || this._sending || !this._input.value.trim(),
    });
  }

  /** Move the field only when it has to, and leave the cursor in it. */
  _placeMessage(home) {
    if (this._message.parentNode === home) return;
    const writing = this.shadowRoot.activeElement === this._input;
    home.append(this._message);
    if (writing) this._input.focus();
  }

  async _sendMessage() {
    const message = this._input.value.trim();
    if (!message || this._sending || !canShowMessages(this._lastState)) return;
    const { entity } = this._config;
    const written = this._input.value;
    this._sending = true;
    this._answer({ tone: "neutral", text: this._t("message_sending") }, false);
    this._updateMessage();
    let outcome;
    try {
      const answer = await this._hass.callService(
        "silomatic",
        "send_message",
        { message },
        { entity_id: entity },
        true,
        true,
      );
      outcome = messageOutcome(answer, entity, this._t);
    } catch {
      // Home Assistant has shown the reason already, in the user's language.
      outcome = { tone: "error", sent: false, text: this._t("message_failed") };
    }
    this._sending = false;
    // Somebody may have gone on writing in the meantime.
    if (outcome.sent && this._input.value === written) this._input.value = "";
    this._answer(outcome);
    this._updateMessage();
  }

  /** Show what became of a message, or nothing. */
  _answer(outcome, passing = true) {
    clearTimeout(this._answerTimer);
    this._answerLine.hidden = !outcome;
    if (!outcome) return;
    setIcon(this._answerIcon, ANSWER_ICONS[outcome.tone]);
    this._answerLine.dataset.tone = outcome.tone;
    setText(this._answerText, outcome.text);
    if (passing) {
      this._answerTimer = setTimeout(() => {
        this._answer(null);
        if (this._config && this._hass) this._update();
      }, ANSWER_TIME);
    }
  }
}
