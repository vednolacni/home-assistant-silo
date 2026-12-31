/**
 * Adds the stream details to the dialog that Home Assistant opens for a player.
 *
 * Home Assistant draws its own controls, and the details go below them. For that
 * they hang on its element with the controls, which it may change at any time.
 * Then the details are missing, and the dialog is what it was without them.
 *
 * A state can also name an element that takes the place of the controls, with the
 * attribute `custom_ui_more_info`. But a page that was opened before an update of
 * ha-silo does not know that element, and would show an empty dialog.
 */

import { isActive, isHaSiloPlayer, STREAM_DETAILS } from "./shared.js";

/** Home Assistant's element with the controls of an entity. */
const CONTENT = "more-info-content";
/** The same in every copy of this module, so that only one of them adds the details. */
const FOLLOWED = Symbol.for("ha-silo.more-info");

/** Keep the details of one dialog up to date for as long as it is open. */
function follow(content) {
  let details;
  const controller = {
    hostUpdated() {
      try {
        const { stateObj } = content;
        const hass = content.hass ?? document.querySelector("home-assistant")?.hass;
        // The dialog also has the entry of the registry. But when it moves on to
        // another entity, it keeps that of the one before for a moment.
        if (!isActive(stateObj) || !isHaSiloPlayer(hass, stateObj.entity_id)) {
          details?.remove();
          return;
        }
        details ??= document.createElement(STREAM_DETAILS);
        details.hass = hass;
        details.stateObj = stateObj;
        // Whatever Home Assistant drew again took the place of the details or
        // came to stand behind them.
        const root = content.renderRoot;
        if (root.lastElementChild !== details) root.append(details);
      } catch (error) {
        details?.remove();
        content.removeController?.(controller);
        console.warn("ha-silo: this dialog has no stream details", error);
      }
    },
  };
  content.addController?.(controller);
  content.requestUpdate?.();
}

/** The controls in the dialog that is open, where Home Assistant has them. */
function openContent() {
  return document
    .querySelector("home-assistant")
    ?.shadowRoot?.querySelector("ha-more-info-dialog")
    ?.shadowRoot?.querySelector("ha-more-info-info")
    ?.shadowRoot?.querySelector(CONTENT);
}

/** Add the details to the dialog that is open, and to every one that opens later. */
export async function followMoreInfo(registry) {
  await registry.whenDefined(CONTENT);
  const Content = registry.get(CONTENT);
  if (typeof Content?.addInitializer !== "function" || Object.hasOwn(Content, FOLLOWED)) return;
  Content[FOLLOWED] = true;
  const add = async (content) => {
    // The dialog can be faster than the module with the details.
    await registry.whenDefined(STREAM_DETAILS);
    follow(content);
  };
  // An initializer and a controller are what Lit offers for this, and Home
  // Assistant builds its elements with Lit.
  Content.addInitializer(add);
  // The initializer only sees what is built from now on. But a page can open with
  // a dialog, and on a slow connection that is there before this module.
  const open = openContent();
  if (open instanceof Content) add(open);
}
