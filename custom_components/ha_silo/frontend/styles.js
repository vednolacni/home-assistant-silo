/** A text in its own direction still lines up with everything around it. */
export const FOREIGN_TEXT = `
[dir="auto"] {
  text-align: left;
}
:host(:dir(rtl)) [dir="auto"] {
  text-align: right;
}
`;

/** The look of short facts about a stream, on a card and in the dialog of a player. */
export const BADGES = `
.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: var(--ha-space-2, 8px);
}
.badge {
  padding: 1px 6px;
  border-radius: var(--ha-border-radius-sm, 4px);
  background: var(--tint);
  color: var(--text-2);
  font-size: var(--ha-font-size-s, 12px);
  white-space: nowrap;
}
`;

/**
 * The look of the cards.
 *
 * Colours, type and spacing come from Home Assistant's own properties. Fixed
 * colours are only used on top of a poster. Every size follows the width of the
 * card, not that of the screen.
 */
export const STYLES = `
:host {
  display: block;
  height: 100%;
}
:host([hidden]),
[hidden] {
  display: none !important;
}
* {
  box-sizing: border-box;
}
ha-card {
  --text: var(--primary-text-color);
  --text-2: var(--secondary-text-color);
  --accent: var(--primary-color);
  --on-accent: var(--text-primary-color, #fff);
  --tint: rgba(var(--rgb-primary-text-color, 128, 128, 128), 0.08);
  --track: rgba(var(--rgb-primary-text-color, 128, 128, 128), 0.16);
  --edge: var(--input-outlined-idle-border-color, var(--divider-color));
  --problem: var(--error-color);
  --good: var(--success-color);
  --gap: var(--ha-space-4, 16px);
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
  color: var(--text);
  font-size: var(--ha-font-size-m, 14px);
  line-height: 1.4;
}
.root {
  container-type: inline-size;
  position: relative;
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--gap);
  margin: 0;
  padding: var(--ha-space-3, 12px) var(--gap) 0;
  color: var(--ha-card-header-color, var(--text));
  font-family: var(--ha-card-header-font-family, inherit);
  font-size: var(--ha-card-header-font-size, var(--ha-font-size-2xl, 24px));
  font-weight: var(--ha-font-weight-normal, 400);
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.count {
  flex: none;
  color: var(--text-2);
  font-size: var(--ha-font-size-m, 14px);
}
${FOREIGN_TEXT}
/* Buttons */
button {
  margin: 0;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}
button:disabled {
  cursor: default;
}
:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.button {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  gap: var(--ha-space-2, 8px);
  min-width: 48px;
  height: 48px;
  border-radius: 24px;
  color: var(--text);
  transition: background-color 150ms ease-out, opacity 150ms ease-out;
}
.button[aria-disabled="true"] {
  opacity: 0.4;
  cursor: default;
}
.button.small {
  min-width: 44px;
  height: 44px;
}
.button.toggle {
  background: var(--accent);
  color: var(--on-accent);
}
.button.stop {
  min-width: 0;
  background: var(--tint);
}
.button.stop ha-icon {
  flex: none;
  margin: 0 12px;
}
.button.stop.armed {
  flex: 0 1 auto;
  padding-inline-end: 16px;
  background: var(--problem);
  color: #fff;
}
.button.stop.armed ha-icon {
  margin-inline: 12px 0;
}
.stop-text {
  overflow: hidden;
  font-weight: var(--ha-font-weight-medium, 500);
  line-height: 1.2;
}
.button.power.on {
  color: var(--accent);
}
@media (hover: hover) {
  .button:not(.toggle, .armed, [aria-disabled="true"]):hover {
    background: var(--track);
  }
}

/* Nothing plays */
.quiet {
  display: flex;
  align-items: center;
  gap: var(--ha-space-2, 8px);
  min-height: 56px;
  padding-block: 4px;
  padding-inline: var(--gap) var(--ha-space-2, 8px);
  color: var(--text-2);
}
.quiet ha-icon {
  flex: none;
}
.quiet-details {
  display: flex;
  flex: 1;
  align-items: center;
  gap: var(--gap);
  min-width: 0;
  min-height: 48px;
}
.quiet-lines {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.quiet-name {
  color: var(--text);
  font-weight: var(--ha-font-weight-medium, 500);
}
.quiet-name,
.quiet-text {
  overflow: hidden;
  text-overflow: ellipsis;
}
.quiet-name {
  white-space: nowrap;
}
.quiet.empty {
  gap: var(--gap);
}
.root > .message {
  padding: 0 var(--gap) var(--gap);
}

/* What plays */
.now {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: var(--gap);
  padding: var(--gap);
}
.poster {
  position: relative;
  display: grid;
  flex: none;
  place-items: center;
  align-self: start;
  width: 96px;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: var(--ha-border-radius-md, 8px);
  background: var(--tint);
  color: var(--text-2);
}
.poster img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.info {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  align-self: center;
  min-width: 0;
}
.no-poster .info,
.rest {
  grid-column: 1 / -1;
}
.eyebrow {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: var(--text);
  font-weight: var(--ha-font-weight-medium, 500);
}
.eyebrow ha-icon {
  --mdc-icon-size: 18px;
  flex: none;
  /* The drawing starts within the icon, and should line up with the text. */
  margin-inline-start: -4px;
  color: var(--accent);
}
.eyebrow ha-icon.quiet-icon,
.state-text {
  color: var(--text-2);
}
.state-text {
  flex: none;
}
.person,
.place,
.row .title,
.row .subtitle {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.details .title,
.details .subtitle,
.device {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.details {
  min-height: 44px;
  margin-block: 2px 4px;
}
.title,
.subtitle,
.device {
  overflow-wrap: anywhere;
}
.title {
  font-size: var(--ha-font-size-xl, 20px);
  font-weight: var(--ha-font-weight-medium, 500);
  line-height: var(--ha-line-height-condensed, 1.2);
}
.details .title {
  /* The clipping would cut off the tails of letters such as g. */
  padding-bottom: 3px;
}
.device {
  color: var(--text-2);
}
${BADGES}
.rest {
  display: flex;
  flex-direction: column;
  gap: var(--ha-space-3, 12px);
  min-width: 0;
}
.rest:not(:has(> :not([hidden]))) {
  display: none;
}
.bar {
  display: block;
  height: 6px;
  overflow: hidden;
  border-radius: 3px;
  background: var(--track);
}
.bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--accent);
}
.times {
  display: flex;
  justify-content: space-between;
  gap: var(--gap);
  margin-top: 4px;
  font-variant-numeric: tabular-nums;
}
.elapsed {
  color: var(--text-2);
}
.remaining {
  font-weight: var(--ha-font-weight-medium, 500);
}
.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--ha-space-2, 8px);
}
.transport {
  display: flex;
  gap: var(--ha-space-2, 8px);
  min-width: 0;
}
/* The drawing in a bare button should end where the other rows end. */
.controls .power,
.send {
  margin-inline-end: -12px;
}
.controls .power {
  margin-inline-start: auto;
}
.volume {
  display: flex;
  flex: 1 1 100%;
  order: 1;
  align-items: center;
  min-width: 0;
  margin-inline: -10px;
  /* As in Home Assistant, louder is to the right in every language. */
  direction: ltr;
}
.transport[hidden] ~ .volume {
  flex: 1 1 200px;
  order: 0;
}
.controls:has(> .volume:not([hidden])) .transport[hidden] ~ .power {
  margin-inline-start: 0;
}
.slider {
  flex: 1;
  min-width: 48px;
  height: 44px;
  margin: 0 4px;
  background: none;
  cursor: pointer;
  appearance: none;
}
.slider::-webkit-slider-runnable-track {
  height: 6px;
  border-radius: 3px;
  background: linear-gradient(var(--accent), var(--accent)) no-repeat var(--track);
  background-size: var(--level, 0%) 100%;
}
.slider::-moz-range-track {
  height: 6px;
  border-radius: 3px;
  background: var(--track);
}
.slider::-moz-range-progress {
  height: 6px;
  border-radius: 3px;
  background: var(--accent);
}
.slider::-webkit-slider-thumb {
  width: 20px;
  height: 20px;
  margin-top: -7px;
  border: 0;
  border-radius: 50%;
  background: var(--accent);
  appearance: none;
}
.slider::-moz-range-thumb {
  width: 20px;
  height: 20px;
  border: 0;
  border-radius: 50%;
  background: var(--accent);
}
.slider:disabled {
  opacity: 0.4;
}
.message-form {
  display: flex;
  align-items: center;
  gap: 4px;
}
.message-input {
  flex: 1;
  min-width: 0;
  height: 44px;
  padding: 0 12px;
  border: 1px solid var(--edge);
  border-radius: var(--ha-border-radius-md, 8px);
  background: transparent;
  color: var(--text);
  font: inherit;
  /* Smaller text makes phones zoom in on the field. */
  font-size: 16px;
}
.message-input::placeholder {
  color: var(--text-2);
  opacity: 1;
}
.message-input:focus-visible {
  outline-offset: -1px;
}
.message-input:disabled {
  opacity: 0.5;
}
.hint {
  margin-top: 6px;
  color: var(--text-2);
}
.answer {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 6px;
  overflow-wrap: anywhere;
}
.answer ha-icon {
  --mdc-icon-size: 18px;
  flex: none;
  margin-top: 1px;
  color: var(--text-2);
}
.answer[data-tone="success"] ha-icon {
  color: var(--good);
}
.answer[data-tone="error"] ha-icon {
  color: var(--problem);
}

@container (max-width: 279px) {
  .transport .stop.armed {
    font-size: var(--ha-font-size-s, 12px);
  }
  .now > .poster {
    width: 64px;
  }
  .title {
    font-size: var(--ha-font-size-l, 16px);
  }
}
@container (min-width: 480px) {
  .now:not(.no-poster) > .rest {
    grid-column: 2;
  }
  .now > .poster {
    grid-row: 1 / span 2;
    width: 152px;
  }
  .now {
    column-gap: var(--ha-space-5, 20px);
    grid-template-rows: 1fr auto;
  }
  .title {
    font-size: var(--ha-font-size-2xl, 24px);
  }
  .now .subtitle,
  .now .remaining {
    font-size: var(--ha-font-size-l, 16px);
  }
  .times {
    align-items: baseline;
  }
}
@container (min-width: 640px) {
  .volume {
    flex: 0 1 340px;
    order: 0;
    margin-inline: auto 0;
  }
  .volume:not([hidden]) ~ .power {
    margin-inline-start: 0;
  }
  .now .eyebrow {
    font-size: var(--ha-font-size-l, 16px);
  }
  .now .title {
    font-size: var(--ha-font-size-3xl, 28px);
  }
  .now > .poster {
    width: 176px;
  }
}

/* The poster fills the card */
.cover .root {
  min-height: 320px;
}
.cover .now {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  justify-content: flex-end;
  gap: var(--ha-space-3, 12px);
  /* Room for the picture above the text. */
  min-height: min(125cqi, 460px);
  padding: 0;
}
.cover .now > .poster {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  aspect-ratio: auto;
  border-radius: 0;
}
.cover .now > .poster > ha-icon {
  --mdc-icon-size: 64px;
  /* The text covers the lower part. */
  margin-bottom: 40%;
}
.cover .now > .poster img {
  object-position: center 20%;
}
.cover .info,
.cover .rest {
  position: relative;
  align-self: stretch;
  padding-inline: var(--gap);
}
.cover .rest {
  margin-top: calc(-1 * var(--ha-space-3, 12px));
  padding-block: var(--ha-space-3, 12px) var(--gap);
}
.on-art .now {
  --text: #fff;
  --text-2: rgba(255, 255, 255, 0.8);
  --accent: #fff;
  --on-accent: #111;
  --tint: rgba(255, 255, 255, 0.2);
  --track: rgba(255, 255, 255, 0.32);
  --edge: rgba(255, 255, 255, 0.6);
  --problem: #d32f2f;
  --good: #a5d6a7;
  color: var(--text);
}
.on-art .answer[data-tone="error"] ha-icon {
  color: #ffab91;
}
/* Behind the text it is dark whatever the poster shows; above, it fades. */
.on-art .now {
  /* However much there is to read, some of the picture stays free. */
  padding-top: 72px;
}
.on-art .info {
  padding-top: 88px;
  background: linear-gradient(to top, rgba(0, 0, 0, 0.78) calc(100% - 88px), transparent);
}
.on-art .rest {
  background: rgba(0, 0, 0, 0.78);
}
@container (min-width: 640px) {
  .cover .now {
    min-height: 420px;
  }
}

/* Who is watching */
.rows {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 340px), 1fr));
  gap: var(--ha-space-2, 8px) var(--ha-space-6, 24px);
  margin: 0;
  padding: var(--ha-space-3, 12px) var(--gap);
  list-style: none;
}
.row {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.row-details {
  display: flex;
  flex: 1;
  align-items: center;
  gap: var(--ha-space-3, 12px);
  min-width: 0;
  min-height: 56px;
  padding-block: 4px;
  border-radius: var(--ha-border-radius-md, 8px);
}
.row .poster {
  width: 56px;
  border-radius: var(--ha-border-radius-sm, 4px);
}
.row-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
}
.place {
  color: var(--text-2);
  font-weight: var(--ha-font-weight-normal, 400);
}
/* The name comes first, but a long one leaves room for the place. */
.row .person {
  flex: 0 1 auto;
}
.row .place {
  flex: 1 1 30%;
}
.row .title {
  font-size: var(--ha-font-size-l, 16px);
  line-height: 1.4;
}
.row .subtitle {
  margin: 0;
  color: var(--text-2);
}
.row .badges {
  margin-block: 4px;
}
.row-progress {
  display: flex;
  align-items: center;
  gap: var(--ha-space-3, 12px);
}
.row-progress .bar {
  flex: 1;
  height: 4px;
}
.row-progress .remaining {
  flex: none;
  color: var(--text-2);
  font-size: var(--ha-font-size-s, 12px);
  font-weight: var(--ha-font-weight-normal, 400);
}
.row-controls {
  display: flex;
  flex: none;
  align-items: center;
}
.row-controls .stop:not(.armed) {
  background: none;
}
/* The question lies over the row, so that nothing moves under the finger. */
.row-controls:has(.armed) > :not(.armed) {
  visibility: hidden;
}
.row-controls .stop.armed {
  z-index: 1;
  width: 152px;
  margin-inline-start: -104px;
  box-shadow: 0 0 0 4px var(--ha-card-background, var(--card-background-color, transparent));
  font-size: var(--ha-font-size-s, 12px);
}
@container (max-width: 319px) {
  /* No room beside the text: the buttons get a line of their own. */
  .row {
    flex-wrap: wrap;
  }
  .row-details {
    flex: 1 1 100%;
  }
  .row-controls {
    margin-inline-start: 56px;
  }
  .row-controls .stop.armed {
    margin-inline-start: -44px;
  }
}
.more {
  padding: 0 var(--gap) var(--ha-space-3, 12px);
  color: var(--text-2);
}

@media (prefers-reduced-motion: reduce) {
  .button {
    transition: none;
  }
}
`;
