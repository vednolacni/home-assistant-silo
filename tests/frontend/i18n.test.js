import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import {
  hassLanguage,
  numberLocale,
  TABLES,
  textLanguage,
  translator,
} from "../../custom_components/ha_silo/frontend/i18n.js";

const FRONTEND = new URL("../../custom_components/ha_silo/frontend/", import.meta.url);
const TRANSLATIONS = new URL("../../custom_components/ha_silo/translations/", import.meta.url);

test("the language falls back to English", () => {
  assert.equal(textLanguage("sl"), "sl");
  assert.equal(textLanguage("sl-SI"), "sl");
  assert.equal(textLanguage("slk"), "en");
  assert.equal(textLanguage("de"), "en");
  assert.equal(textLanguage(undefined), "en");
});

test("Slovenian has four plural forms", () => {
  const t = translator("sl");
  const streams = (count) => t("streams", { count });
  assert.equal(streams(1), "1 predvajanje");
  assert.equal(streams(2), "2 predvajanji");
  assert.equal(streams(3), "3 predvajanja");
  assert.equal(streams(4), "4 predvajanja");
  assert.equal(streams(5), "5 predvajanj");
  assert.equal(streams(11), "11 predvajanj");
  assert.equal(streams(101), "101 predvajanje");
  assert.equal(streams(102), "102 predvajanji");
});

test("English has two plural forms", () => {
  const t = translator("en-GB");
  assert.equal(t("streams", { count: 1 }), "1 stream");
  assert.equal(t("streams", { count: 2 }), "2 streams");
  assert.equal(t("more_rows", { count: 3 }), "+3 more");
});

test("a placeholder takes foreign text literally", () => {
  const t = translator("en");
  assert.equal(t("turn_on", { name: "$& {name}" }), "Turn on $& {name}");
  assert.equal(t("turn_on"), "Turn on {name}");
});

test("both tables have the same texts with the same placeholders", () => {
  const placeholders = (text) =>
    [...new Set(JSON.stringify(text).match(/\{\w+\}/g) ?? [])].sort();
  assert.deepEqual(Object.keys(TABLES.sl), Object.keys(TABLES.en));
  for (const [key, text] of Object.entries(TABLES.en)) {
    assert.deepEqual(placeholders(TABLES.sl[key]), placeholders(text), key);
  }
});

test("every text that a card names exists", () => {
  for (const file of readdirSync(FRONTEND)) {
    const source = readFileSync(new URL(file, FRONTEND), "utf8");
    for (const [, key] of source.matchAll(/\b(?:t|_t|text)\("(\w+)"/g)) {
      assert.ok(key in TABLES.en, `${file}: ${key}`);
    }
  }
});

test("a reason for a conversion reads the same in the dialog and among the attributes", () => {
  for (const [language, table] of Object.entries(TABLES)) {
    const file = JSON.parse(readFileSync(new URL(`${language}.json`, TRANSLATIONS), "utf8"));
    const attributes = file.entity.media_player.session.state_attributes;
    const own = Object.entries(table)
      .filter(([key]) => key.startsWith("reason_"))
      .map(([key, text]) => [key.replace("reason_", ""), text]);
    assert.ok(own.length > 10);
    assert.deepEqual(own, Object.entries(attributes.play_method_reasons.state), language);
  }
});

test("language and number format come from the user's settings", () => {
  assert.equal(hassLanguage({ language: "en", locale: { language: "sl" } }), "sl");
  assert.equal(hassLanguage({ language: "sl" }), "sl");
  assert.equal(hassLanguage(undefined), "en");
  assert.equal(numberLocale({ locale: { language: "sl", number_format: "language" } }), "sl");
  assert.equal(numberLocale({ locale: { language: "sl", number_format: "comma_decimal" } }), "en-US");
  assert.equal(numberLocale({ locale: { language: "sl", number_format: "system" } }), undefined);
});
