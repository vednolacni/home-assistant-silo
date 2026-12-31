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

import { isActive, isHaSiloPlayer, isMediaPlayer, STREAM_DETAILS } from "./shared.js";

/** Home Assistant's element with the controls of an entity. */
const CONTENT = "more-info-content";
/** The same in every copy of this module, so that only one of them adds the details. */
const FOLLOWED = Symbol.for("ha-silo.more-info");

/** Whether the dialog shows a player of ha-silo that plays something. */
function hasDetails({ stateObj, entry }, hass) {
  if (!hass || !isActive(stateObj)) return false;
  // Home Assistant hands over the entry of the registry. If it does not, its list
  // of all entities has to do.
  return entry
    ? entry.platform === "ha_silo" && isMediaPlayer(stateObj.entity_id)
    : isHaSiloPlayer(hass, stateObj.entity_id);
}

/** Keep the details of one dialog up to date for as long as it is open. */
function follow(content) {
  let details;
  const controller = {
    hostUpdated() {
      try {
        const hass = content.hass ?? document.querySelector("home-assistant")?.hass;
        if (!hasDetails(content, hass)) {
          details?.remove();
          return;
        }
        details ??= document.createElement(STREAM_DETAILS);
        details.hass = hass;
        details.stateObj = content.stateObj;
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

/** Add the details to every dialog that opens from now on. */
export async function followMoreInfo(registry) {
  await registry.whenDefined(CONTENT);
  const Content = registry.get(CONTENT);
  if (typeof Content?.addInitializer !== "function" || Object.hasOwn(Content, FOLLOWED)) return;
  Content[FOLLOWED] = true;
  // An initializer and a controller are what Lit offers for this, and Home
  // Assistant builds its elements with Lit.
  Content.addInitializer(async (content) => {
    // The dialog can be faster than the module with the details.
    await registry.whenDefined(STREAM_DETAILS);
    follow(content);
  });
}
