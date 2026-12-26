/**
 * Texts of the cards in English and Slovenian.
 *
 * A text that depends on a number is an object with one form per plural
 * category of the language. This module does not touch the page.
 */

const EN = {
  playing: "Playing",
  paused: "Paused",
  unavailable: "Unavailable",
  nothing_playing: "Nothing is playing",
  nobody_watching: "Nobody is watching",
  unknown_title: "Unknown title",
  choose_player: "Choose a SiloHA media player",
  entity_missing: "Entity not found: {entity}",
  streams: { one: "{count} stream", other: "{count} streams" },
  more_rows: { one: "+{count} more", other: "+{count} more" },
  time_left: "{time} left",

  pause: "Pause",
  resume: "Resume",
  stop: "Stop",
  stop_confirm: "Tap again to stop",
  turn_on: "Turn on {name}",
  turn_off: "Turn off {name}",
  volume: "Volume",
  volume_up: "Volume up",
  volume_down: "Volume down",
  mute: "Mute",
  unmute: "Unmute",

  message_label: "Message for the screen",
  message_send: "Send message",
  message_sending: "Sending…",
  message_shown: "Shown on the screen",
  message_partly_shown: "Shown on {shown} of {total} screens",
  message_unconfirmed: "Sent, but the player did not confirm it",
  message_no_session: "Not sent: nothing is playing",
  message_failed: "Not sent",
  message_failed_reason: "Not sent: {error}",
  message_limit: "A message can have at most {limit} characters",

  method_direct: "Direct play",
  method_remux: "Remux",
  method_direct_stream: "Direct stream",
  method_transcode: "Transcoding",
  location_local: "Local",
  location_remote: "Remote",
  audio_mono: "mono",
  audio_stereo: "stereo",

  now_name: "Silo: now playing",
  now_description: "What one Silo profile or device is playing, with controls.",
  who_name: "Silo: who is watching",
  who_description: "Everyone who is watching something on Silo right now.",

  edit_entity: "Player",
  edit_title: "Title",
  edit_layout: "Layout",
  edit_layout_horizontal: "Poster beside the text",
  edit_layout_cover: "Poster fills the card",
  edit_idle: "When nothing is playing",
  edit_idle_compact: "Show one quiet line",
  edit_idle_hide: "Hide the card",
  edit_content: "Content",
  edit_show_poster: "Poster",
  edit_show_progress: "Progress and remaining time",
  edit_show_user: "Who is watching",
  edit_show_device: "Device and app",
  edit_show_technical: "Technical details",
  edit_show_controls: "Pause and stop",
  edit_show_message: "Message field",
  edit_show_message_help: "Type a text that appears on the screen that is playing.",
  edit_other_devices: "TV and sound",
  edit_power_entity: "Power button for",
  edit_power_entity_help: "For example the TV or its smart plug.",
  edit_volume_entity: "Volume of",
  edit_volume_entity_help: "The TV, receiver or speaker that plays the sound.",
  edit_entities: "Players",
  edit_entities_help: "Leave empty to find the players of SiloHA automatically.",
  edit_players: "Which players to find",
  edit_players_auto: "Devices, or profiles if there are none",
  edit_players_devices: "Devices",
  edit_players_profiles: "Profiles",
  edit_max_rows: "Most rows to show",
  edit_empty: "When nobody is watching",
  edit_empty_message: "Say so",
  edit_empty_hide: "Hide the card",
};

const SL = {
  playing: "Predvaja se",
  paused: "Premor",
  unavailable: "Ni na voljo",
  nothing_playing: "Nič se ne predvaja",
  nobody_watching: "Nihče ne gleda",
  unknown_title: "Neznan naslov",
  choose_player: "Izberite predvajalnik SiloHA",
  entity_missing: "Entitete ni mogoče najti: {entity}",
  streams: {
    one: "{count} predvajanje",
    two: "{count} predvajanji",
    few: "{count} predvajanja",
    other: "{count} predvajanj",
  },
  more_rows: { one: "in še {count}", other: "in še {count}" },
  time_left: "še {time}",

  pause: "Začasno ustavi",
  resume: "Nadaljuj",
  stop: "Ustavi",
  stop_confirm: "Za ustavitev tapnite še enkrat",
  turn_on: "Vklopi: {name}",
  turn_off: "Izklopi: {name}",
  volume: "Glasnost",
  volume_up: "Glasneje",
  volume_down: "Tišje",
  mute: "Izklopi zvok",
  unmute: "Vklopi zvok",

  message_label: "Sporočilo za zaslon",
  message_send: "Pošlji sporočilo",
  message_sending: "Pošiljanje …",
  message_shown: "Prikazano na zaslonu",
  message_partly_shown: "Prikazano na {shown} od {total} zaslonov",
  message_unconfirmed: "Poslano, vendar predvajalnik prejema ni potrdil",
  message_no_session: "Ni poslano: nič se ne predvaja",
  message_failed: "Ni poslano",
  message_failed_reason: "Ni poslano: {error}",
  message_limit: "Sporočilo ima lahko največ {limit} znakov",

  method_direct: "Neposredno predvajanje",
  method_remux: "Prepakiranje",
  method_direct_stream: "Neposredni pretok",
  method_transcode: "Pretvarjanje",
  location_local: "Lokalno",
  location_remote: "Na daljavo",
  audio_mono: "mono",
  audio_stereo: "stereo",

  now_name: "Silo: zdaj se predvaja",
  now_description: "Kaj predvaja en profil ali ena naprava Silo, z upravljanjem.",
  who_name: "Silo: kdo gleda",
  who_description: "Vsi, ki ta trenutek kaj gledajo na strežniku Silo.",

  edit_entity: "Predvajalnik",
  edit_title: "Naslov",
  edit_layout: "Postavitev",
  edit_layout_horizontal: "Plakat ob besedilu",
  edit_layout_cover: "Plakat čez vso kartico",
  edit_idle: "Ko se nič ne predvaja",
  edit_idle_compact: "Prikaži eno samo vrstico",
  edit_idle_hide: "Skrij kartico",
  edit_content: "Vsebina",
  edit_show_poster: "Plakat",
  edit_show_progress: "Potek in preostali čas",
  edit_show_user: "Kdo gleda",
  edit_show_device: "Naprava in aplikacija",
  edit_show_technical: "Tehnični podatki",
  edit_show_controls: "Premor in ustavitev",
  edit_show_message: "Polje za sporočilo",
  edit_show_message_help: "Vpisano besedilo se prikaže na zaslonu, ki predvaja.",
  edit_other_devices: "Televizor in zvok",
  edit_power_entity: "Gumb za vklop in izklop",
  edit_power_entity_help: "Na primer televizor ali njegova pametna vtičnica.",
  edit_volume_entity: "Nastavljanje glasnosti",
  edit_volume_entity_help: "Televizor, sprejemnik ali zvočnik, ki predvaja zvok.",
  edit_entities: "Predvajalniki",
  edit_entities_help: "Če ostane prazno, kartica sama poišče predvajalnike SiloHA.",
  edit_players: "Katere predvajalnike poišče",
  edit_players_auto: "Naprave, če jih ni, pa profile",
  edit_players_devices: "Naprave",
  edit_players_profiles: "Profile",
  edit_max_rows: "Največ vrstic",
  edit_empty: "Ko nihče ne gleda",
  edit_empty_message: "Prikaži obvestilo",
  edit_empty_hide: "Skrij kartico",
};

export const TABLES = { en: EN, sl: SL };

/** Language of the texts for a language tag: Slovenian, or English for the rest. */
export function textLanguage(tag) {
  return /^sl\b/i.test(tag || "") ? "sl" : "en";
}

function fill(text, params) {
  return text.replace(/\{(\w+)\}/g, (match, name) =>
    params && params[name] !== undefined ? String(params[name]) : match,
  );
}

const translators = new Map();

/**
 * The function that returns the texts of one language.
 *
 * `t(key, params)`; a text with plural forms picks one by `params.count`.
 */
export function translator(tag) {
  const language = textLanguage(tag);
  let translate = translators.get(language);
  if (!translate) {
    const table = TABLES[language];
    const plurals = new Intl.PluralRules(language);
    translate = (key, params) => {
      const text = table[key] ?? EN[key] ?? key;
      if (typeof text === "string") return fill(text, params);
      return fill(text[plurals.select(params?.count ?? 0)] ?? text.other, params);
    };
    translate.language = language;
    translators.set(language, translate);
  }
  return translate;
}

/** Language the user chose in Home Assistant. */
export function hassLanguage(hass) {
  return hass?.locale?.language || hass?.language || "en";
}

/** Locale for numbers. Home Assistant lets users choose it apart from the language. */
export function numberLocale(hass) {
  switch (hass?.locale?.number_format) {
    case "comma_decimal":
      return "en-US";
    case "decimal_comma":
      return "de";
    case "space_comma":
      return "fr";
    case "quote_decimal":
      return "de-CH";
    case "system":
      return undefined;
    default:
      return hassLanguage(hass);
  }
}
