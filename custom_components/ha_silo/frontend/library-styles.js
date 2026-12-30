/** The look of the library card, on top of what all cards share. */
export const LIBRARY_STYLES = `
ha-card {
  --poster-gap: var(--ha-space-3, 12px);
}
.root.library {
  justify-content: flex-start;
  padding-bottom: var(--ha-space-2, 8px);
}
.text-button {
  flex: none;
  min-height: 44px;
  padding: 0 var(--ha-space-3, 12px);
  border-radius: 22px;
  color: var(--accent);
  font-weight: var(--ha-font-weight-medium, 500);
}
.text-button[aria-disabled="true"] {
  opacity: 0.5;
  cursor: default;
}
.blank {
  display: inline-block;
  width: 80%;
  height: 0.75em;
  border-radius: 4px;
  background: var(--tint);
}
.blank.short {
  width: 45%;
}

/* Search and notes */
.search {
  display: flex;
  align-items: center;
  gap: var(--ha-space-2, 8px);
  margin: var(--ha-space-3, 12px) var(--gap) 0;
  padding-inline: 10px 12px;
  border: 1px solid var(--edge);
  border-radius: var(--ha-border-radius-md, 8px);
}
.search:focus-within {
  outline: 2px solid var(--accent);
  outline-offset: -1px;
}
.search ha-icon {
  flex: none;
  color: var(--text-2);
}
.search-input {
  flex: 1;
  min-width: 0;
  height: 44px;
  padding: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text);
  font: inherit;
  /* Smaller text makes phones zoom in on the field. */
  font-size: 16px;
  appearance: none;
}
.search-input::placeholder {
  color: var(--text-2);
  opacity: 1;
}
.library > .note {
  flex: 1;
  padding-block: var(--ha-space-3, 12px) 4px;
}
.note .quiet-lines {
  flex: 1;
}
.note.problem .quiet-text {
  color: var(--text);
}

/* Titles */
.row-box {
  position: relative;
  min-height: 0;
}
.tiles {
  display: grid;
  margin: 0;
  padding: var(--ha-space-3, 12px) var(--gap) 4px;
  list-style: none;
}
.tile-item {
  min-width: 0;
}
.tile {
  display: flex;
  flex-direction: column;
  width: 100%;
  border-radius: var(--ha-border-radius-md, 8px);
}
.art {
  position: relative;
  display: grid;
  flex: none;
  place-items: center;
  width: 100%;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: var(--ha-border-radius-md, 8px);
  background: var(--tint);
  color: var(--text-2);
}
.art img,
.hero-art img,
.details-art img,
.details-head .poster img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
/* Where only a part fits, it is the one with the faces. */
.hero-art img {
  object-position: 50% 25%;
}
.details-art img {
  object-position: top;
}
img.waiting {
  visibility: hidden;
}
.tile-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  /* Two lines have their place whether or not there is a second one. */
  min-height: 48px;
  padding-top: 6px;
}
.with-facts .tile-text {
  min-height: 68px;
}
.no-titles.with-facts .tile-text {
  min-height: 27px;
}
.tile-title,
.tile-subtitle {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tile-title {
  font-weight: var(--ha-font-weight-medium, 500);
}
.tile-subtitle {
  color: var(--text-2);
}

/* Marks. On a picture they bring their own background. */
.mark-new,
.mark-done,
.mark-left,
.mark-watching {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 22px;
  border-radius: 11px;
  background: rgba(0, 0, 0, 0.75);
  color: #fff;
  font-size: var(--ha-font-size-s, 12px);
  font-weight: var(--ha-font-weight-medium, 500);
  line-height: 1;
}
.mark-new,
.mark-left {
  min-width: 22px;
  padding: 0 7px;
}
.mark-done {
  width: 22px;
}
.mark-done ha-icon,
.mark-watching ha-icon {
  --mdc-icon-size: 16px;
  flex: none;
}
.mark-watching {
  gap: 4px;
  max-width: 100%;
  padding-inline: 5px 8px;
}
.mark-names {
  overflow: hidden;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.art > .mark-new,
.art > .mark-done,
.art > .mark-left,
.art > .mark-watching,
.art > .bar {
  position: absolute;
}
.art > .mark-new {
  inset-block-start: 6px;
  inset-inline-start: 6px;
}
.art > .mark-done,
.art > .mark-left {
  inset-block-start: 6px;
  inset-inline-end: 6px;
}
.art > .mark-watching {
  inset-block-end: 10px;
  inset-inline-start: 6px;
  max-width: calc(100% - 12px);
}
.art > .bar {
  inset-block-end: 0;
  inset-inline: 0;
  height: 5px;
  border-radius: 0;
  background: rgba(0, 0, 0, 0.6);
}
.art > .bar .bar-fill {
  border-radius: 0;
}

/* One row */
[data-layout="carousel"] > .tiles {
  grid-auto-columns: clamp(112px, 30cqi, 144px);
  grid-auto-flow: column;
  gap: var(--poster-gap);
  overflow-x: auto;
  overscroll-behavior-x: contain;
  scroll-padding-inline: var(--gap);
  scroll-snap-type: x proximity;
  scrollbar-width: none;
}
[data-layout="carousel"] > .tiles::-webkit-scrollbar {
  display: none;
}
[data-layout="carousel"] .tile-item {
  scroll-snap-align: start;
}
.arrow {
  position: absolute;
  z-index: 1;
  inset-block-start: calc(12px + clamp(112px, 30cqi, 144px) * 0.75 - 22px);
  display: none;
  min-width: 44px;
  height: 44px;
  border: 1px solid var(--divider-color);
  background: var(--ha-card-background, var(--card-background-color, #fff));
  color: var(--text);
}
.arrow.back {
  inset-inline-start: 6px;
}
.arrow.forward {
  inset-inline-end: 6px;
}
:host(:dir(rtl)) .arrow ha-icon {
  transform: scaleX(-1);
}
@media (hover: hover) and (pointer: fine) {
  .row-box:hover > .arrow {
    display: inline-flex;
  }
  .arrow:not([aria-disabled="true"]):hover {
    background: var(--ha-card-background, var(--card-background-color, #fff));
    color: var(--accent);
  }
}

/* Many rows */
[data-layout="grid"] > .tiles {
  grid-template-columns: repeat(auto-fill, minmax(min(clamp(100px, 14cqi, 136px), 45%), 1fr));
  gap: var(--ha-space-4, 16px) var(--poster-gap);
}
[data-layout="grid"] > .tiles.fixed {
  grid-template-columns: repeat(var(--columns), minmax(0, 1fr));
}

/* Lines. The list scrolls by itself, or it would push everything below away. */
[data-layout="list"] {
  display: flex;
  flex: 1;
  flex-direction: column;
}
[data-layout="list"] > .tiles {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr));
  align-content: start;
  gap: 4px var(--ha-space-6, 24px);
  max-height: 460px;
  overflow-y: auto;
  scrollbar-width: thin;
}
[data-layout="list"] .tile {
  flex-direction: row;
  align-items: flex-start;
  gap: var(--ha-space-3, 12px);
}
[data-layout="list"] .art {
  width: 56px;
  border-radius: var(--ha-border-radius-sm, 4px);
}
[data-layout="list"] .tile-text {
  flex: 1;
  align-self: center;
  min-height: 0;
  padding: 0;
}
[data-layout="list"] .tile-title {
  font-size: var(--ha-font-size-l, 16px);
}
/* So small a picture has room for one mark. The others stand beside the text. */
[data-layout="list"] .tile {
  position: relative;
  min-height: 84px;
  padding-inline-end: 40px;
}
[data-layout="list"] .art > .mark-new {
  inset-block-start: 4px;
  inset-inline-start: 4px;
  height: 18px;
  min-width: 0;
  padding: 0 5px;
  font-size: 11px;
}
[data-layout="list"] .art {
  position: static;
}
[data-layout="list"] .art img {
  inset: 0 auto 0 0;
  width: 56px;
  height: 84px;
  border-radius: inherit;
}
:host(:dir(rtl)) [data-layout="list"] .art img {
  inset: 0 0 0 auto;
}
[data-layout="list"] .art > .mark-done,
[data-layout="list"] .art > .mark-left {
  inset-block-start: calc(50% - 11px);
  inset-inline-end: 4px;
  background: var(--tint);
  color: var(--text);
}
[data-layout="list"] .art > .bar {
  inset-block: 79px auto;
  inset-inline: 0 auto;
  width: 56px;
}
[data-layout="list"] .art > .mark-watching {
  inset-block-end: 2px;
  inset-inline-start: 68px;
  max-width: calc(100% - 112px);
  padding: 0;
  background: none;
  color: var(--accent);
}
[data-layout="list"] .tile:has(.mark-watching:not([hidden])) .tile-text {
  padding-bottom: 22px;
}

/* One large title */
.hero-box {
  padding: var(--ha-space-3, 12px) var(--gap) 0;
}
.blank-hero::before {
  content: "";
  display: block;
  width: 100%;
  height: clamp(210px, 48cqi, 340px);
  border-radius: var(--ha-border-radius-lg, 12px);
  background: var(--tint);
}
.hero {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--gap);
  width: 100%;
  /* Unlike "hidden" this lets a long text make it higher. */
  overflow: clip;
  border-radius: var(--ha-border-radius-lg, 12px);
}
.hero > .art {
  width: 96px;
}
.hero-art {
  position: absolute;
  inset: 0;
}
.hero:not(.on-backdrop) > .hero-art,
.hero.on-backdrop > .art {
  display: none;
}
.hero-text {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
}
.hero-marks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.hero-marks:not(:has(> :not([hidden]))) {
  display: none;
}
.hero-facts {
  color: var(--text-2);
}
.hero .title,
.hero-overview {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.hero .title {
  padding-bottom: 3px;
}
.hero-overview {
  max-width: 70ch;
  margin-top: 6px;
}
.hero .bar {
  max-width: 320px;
  margin-top: 10px;
}
.hero.on-backdrop {
  --text: #fff;
  --text-2: rgba(255, 255, 255, 0.85);
  --track: rgba(255, 255, 255, 0.32);
  --accent: #fff;
  align-items: flex-end;
  height: clamp(210px, 48cqi, 340px);
  background: #222;
  color: var(--text);
}
/* The outline lies outside, on the card. */
.hero.on-backdrop:focus-visible {
  outline-color: var(--primary-color);
}
/* Dark behind the text whatever the picture shows; above, it fades. */
.hero.on-backdrop > .hero-text {
  padding: 72px var(--gap) var(--gap);
  background: linear-gradient(to top, rgba(0, 0, 0, 0.74), rgba(0, 0, 0, 0.6) calc(100% - 72px), transparent);
}
@container (max-width: 479px) {
  /* There the picture says more than two cut lines. The details have them. */
  .hero-overview {
    display: none;
  }
  .hero .title {
    font-size: var(--ha-font-size-l, 16px);
  }
}

.foot {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 4px var(--gap) 0;
  color: var(--text-2);
}

/* Details */
/* Home Assistant's app on the iPhone shows pages behind the clock and the bar at
   the bottom too, where nothing can be tapped. The frontend knows their size. */
.details-dialog {
  --inset-top: var(--safe-area-inset-top, env(safe-area-inset-top, 0px));
  --inset-right: var(--safe-area-inset-right, env(safe-area-inset-right, 0px));
  --inset-bottom: var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
  --inset-left: var(--safe-area-inset-left, env(safe-area-inset-left, 0px));
  inset: var(--inset-top) var(--inset-right) var(--inset-bottom) var(--inset-left);
  width: min(640px, calc(100vw - 32px - var(--inset-left) - var(--inset-right)));
  max-width: none;
  max-height: min(860px, calc(100vh - 48px - var(--inset-top) - var(--inset-bottom)));
  max-height: min(860px, calc(100dvh - 48px - var(--inset-top) - var(--inset-bottom)));
  padding: 0;
  overflow: hidden;
  border: 0;
  border-radius: var(--ha-border-radius-xl, 16px);
  background: var(--ha-dialog-surface-background, var(--mdc-theme-surface, var(--card-background-color, #fff)));
  color: var(--text);
  font-size: var(--ha-font-size-m, 14px);
}
.details-dialog[open] {
  display: flex;
  flex-direction: column;
}
.details-dialog::backdrop {
  background: rgba(0, 0, 0, 0.5);
}
.details-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}
.details-buttons {
  position: absolute;
  inset-block-start: 8px;
  inset-inline: 8px;
  display: flex;
  justify-content: space-between;
  pointer-events: none;
}
.details-buttons > .button {
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  pointer-events: auto;
}
.details-buttons > .button:hover {
  background: rgba(0, 0, 0, 0.8);
}
.details-buttons > .button:focus-visible {
  outline-color: #fff;
  outline-offset: -4px;
}
.details-buttons > .details-close {
  margin-inline-start: auto;
}
.details-art {
  position: relative;
  aspect-ratio: 16 / 9;
  max-height: 300px;
  width: 100%;
  background: var(--tint);
}
.details-head {
  display: flex;
  gap: var(--gap);
  padding: var(--ha-space-5, 20px) var(--ha-space-5, 20px) 0;
}
.details-head .poster {
  width: 120px;
}
.details-art:not([hidden]) + .details-head .poster {
  z-index: 1;
  margin-top: -72px;
  background-color: var(--card-background-color, #888);
}
.details-titles {
  flex: 1;
  min-width: 0;
}
/* Without a picture above it, the text must not run below the buttons. */
.details-art[hidden] + .details-head {
  padding-top: 60px;
}
.details-titles .title {
  margin: 0;
  outline: none;
}
.details-series {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  min-height: 44px;
  margin-top: -11px;
  color: var(--accent);
  font-weight: var(--ha-font-weight-medium, 500);
  overflow-wrap: anywhere;
}
.details-tagline {
  display: block;
  margin-top: 2px;
  color: var(--text-2);
}
.details-facts {
  display: block;
  margin-top: 4px;
}
.details-body {
  padding: var(--gap) var(--ha-space-5, 20px) var(--ha-space-5, 20px);
}
.details-remaining {
  margin-top: 4px;
  color: var(--text-2);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--ha-space-2, 8px);
  margin-block: var(--ha-space-3, 12px);
}
/* Set apart, or the names of the TVs would look like further actions. */
.targets {
  padding-inline-start: var(--ha-space-3, 12px);
  border-inline-start: 2px solid var(--accent);
}
.targets-title {
  width: 100%;
  color: var(--text-2);
}
.action {
  display: inline-flex;
  align-items: center;
  gap: var(--ha-space-2, 8px);
  min-width: 0;
  min-height: 44px;
  padding-inline: 12px 16px;
  border-radius: 22px;
  background: var(--tint);
  color: var(--text);
  font-weight: var(--ha-font-weight-medium, 500);
  text-decoration: none;
  overflow-wrap: anywhere;
}
.action ha-icon {
  --mdc-icon-size: 20px;
  flex: none;
}
.action.active ha-icon {
  color: var(--accent);
}
.action[aria-disabled="true"] {
  opacity: 0.5;
  cursor: default;
}
@media (hover: hover) {
  .action:not([aria-disabled="true"]):hover,
  .text-button:not([aria-disabled="true"]):hover {
    background: var(--track);
  }
}
.details-message {
  margin-block: var(--ha-space-2, 8px);
}
.details-overview {
  max-width: 70ch;
  margin: 0;
  line-height: 1.5;
  overflow-wrap: anywhere;
  white-space: pre-line;
}
.details-overview.quiet-text {
  color: var(--text-2);
}
.details-body h3 {
  margin: var(--ha-space-5, 20px) 0 4px;
  font-size: var(--ha-font-size-l, 16px);
  font-weight: var(--ha-font-weight-medium, 500);
}
.details-body > .text-button {
  margin-inline-start: -12px;
}
.details-terms {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 6px var(--gap);
  margin: var(--ha-space-5, 20px) 0 0;
}
.details-terms dt {
  color: var(--text-2);
}
.details-terms dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.seasons,
.episodes {
  margin: 0;
  padding: 0;
  list-style: none;
}
.season + .season {
  border-top: 1px solid var(--divider-color);
}
.season-head {
  display: flex;
  align-items: center;
  gap: var(--ha-space-3, 12px);
  width: 100%;
  min-height: 48px;
}
.season-title {
  flex: 1;
  min-width: 0;
  font-weight: var(--ha-font-weight-medium, 500);
  overflow-wrap: anywhere;
}
.season-state {
  color: var(--text-2);
}
.season-head[aria-expanded="true"] ha-icon {
  transform: rotate(180deg);
}
.season-body {
  padding-bottom: var(--ha-space-2, 8px);
}
.season-note {
  color: var(--text-2);
}
.episode {
  display: flex;
  align-items: center;
  gap: var(--ha-space-3, 12px);
  width: 100%;
  min-height: 48px;
  padding-block: 4px;
  border-radius: var(--ha-border-radius-sm, 4px);
}
.episode-number {
  flex: none;
  min-width: 24px;
  color: var(--text-2);
  font-variant-numeric: tabular-nums;
  text-align: end;
}
.episode-number[hidden] {
  display: none;
}
.episode-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.episode-facts {
  color: var(--text-2);
}
.episode .bar {
  height: 4px;
  max-width: 160px;
  margin-top: 4px;
}
.episode > ha-icon {
  --mdc-icon-size: 20px;
  flex: none;
  color: var(--text-2);
}
@media (hover: hover) {
  .season-head:hover,
  .episode:hover {
    background: var(--tint);
  }
}
@media (max-width: 520px) {
  .details-dialog {
    inset: 0;
    width: 100vw;
    height: 100vh;
    height: 100dvh;
    max-height: none;
    margin: 0;
    padding: var(--inset-top) var(--inset-right) 0 var(--inset-left);
    border-radius: 0;
  }
  .details-buttons {
    inset-block-start: calc(8px + var(--inset-top));
    inset-inline: calc(8px + max(var(--inset-left), var(--inset-right)));
  }
  .details-body {
    padding-bottom: calc(var(--ha-space-5, 20px) + var(--inset-bottom));
  }
  .details-head .poster {
    width: 96px;
  }
  .details-titles .title {
    font-size: var(--ha-font-size-xl, 20px);
  }
}
`;
