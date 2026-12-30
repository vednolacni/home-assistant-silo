import assert from "node:assert/strict";
import test, { mock } from "node:test";

import { libraryFor } from "../../custom_components/ha_silo/frontend/library-api.js";
import { Shelf } from "../../custom_components/ha_silo/frontend/library-shelf.js";

const ENTITY = "media_player.ha_silo_ana";
/** Let everything that waits for a promise go on. */
const settle = async () => {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

/* ---------- The connection ---------- */

/** As much of Home Assistant's connection as the card uses. */
class Connection {
  constructor() {
    this.connected = true;
    this.sent = [];
    this.subscriptions = [];
    this.ready = new Set();
    this.refuse = null;
  }

  sendMessagePromise(message) {
    const { promise, resolve, reject } = Promise.withResolvers();
    this.sent.push({ message, resolve, reject });
    return promise;
  }

  async subscribeMessage(callback, message, options) {
    assert.deepEqual(options, { resubscribe: false });
    const entry = { callback, message, ended: false };
    this.subscriptions.push(entry);
    if (this.refuse) throw { code: this.refuse };
    return async () => {
      entry.ended = true;
    };
  }

  addEventListener(name, listener) {
    this.ready.add(listener);
  }

  removeEventListener(name, listener) {
    this.ready.delete(listener);
  }

  comeBack() {
    for (const listener of this.ready) listener();
  }
}

const items = (...ids) => ids.map((id) => ({ content_id: id }));

test("the same question is asked once while it is on its way", async () => {
  const connection = new Connection();
  const library = libraryFor(connection, ENTITY);
  assert.equal(libraryFor(connection, ENTITY), library);
  const request = { entity_id: ENTITY, source: "favorites", limit: 5 };
  const both = Promise.all([library.items(request), library.items(request)]);
  assert.equal(connection.sent.length, 1);
  assert.deepEqual(connection.sent[0].message, { type: "ha_silo/library/items", ...request });
  connection.sent[0].resolve({ items: items("a"), next_cursor: null });
  const [first, second] = await both;
  assert.deepEqual(first, second);
  library.items(request);
  assert.equal(connection.sent.length, 2);
});

test("rights are read once, and again after a failure", async () => {
  const connection = new Connection();
  const library = libraryFor(connection, ENTITY);
  const failing = library.overview();
  connection.sent[0].reject({ code: "unknown_error" });
  await assert.rejects(failing);
  const reading = library.overview();
  connection.sent[1].resolve({ can_write: true });
  assert.equal((await reading).canWrite, true);
  assert.equal((await library.overview()).canWrite, true);
  assert.equal(connection.sent.length, 2);
});

test("commands carry what the contract asks for", async () => {
  const connection = new Connection();
  const library = libraryFor(connection, ENTITY);
  library.details("a/b", 200);
  library.episodes("s", 0);
  library.setState("a", { watched: true });
  library.setState("a", { watched: true });
  await settle();
  const base = { entity_id: ENTITY };
  assert.deepEqual(
    connection.sent.map((entry) => entry.message),
    [
      { type: "ha_silo/library/item", ...base, content_id: "a/b", image_width: 200 },
      { type: "ha_silo/library/episodes", ...base, series_id: "s", season_number: 0 },
      { type: "ha_silo/library/set_state", ...base, content_id: "a", watched: true },
      { type: "ha_silo/library/set_state", ...base, content_id: "a", watched: true },
    ],
  );
});

test("behind the entity of the library, every profile has a library of its own", async (t) => {
  const connection = new Connection();
  const entity = "event.ha_silo_library";
  const library = libraryFor(connection, entity, "Ines");
  assert.equal(libraryFor(connection, entity, "Ines"), library);
  assert.notEqual(libraryFor(connection, entity), library);
  assert.notEqual(libraryFor(connection, entity, "Marta"), library);

  const whose = { entity_id: entity, profile: "Ines" };
  library.overview();
  library.items({ ...whose, source: "trending", limit: 5 });
  library.details("a");
  library.episodes("s", 1);
  library.setState("a", { favorite: true });
  await settle();
  assert.equal(connection.sent.length, 5);
  for (const { message } of connection.sent) {
    assert.deepEqual({ entity_id: message.entity_id, profile: message.profile }, whose, message.type);
  }
  // Who listens holds a timer for hours, which a test that fails must not leave behind.
  t.after(library.listen(() => {}));
  await settle();
  assert.deepEqual(connection.subscriptions[0].message, { type: "ha_silo/library/subscribe", ...whose });
});

test("the profiles to choose from do not depend on the one that is chosen", async () => {
  const connection = new Connection();
  const entity = "event.ha_silo_library";
  const reading = libraryFor(connection, entity, "gone").profiles();
  assert.deepEqual(connection.sent[0].message, { type: "ha_silo/library/profiles", entity_id: entity });
  connection.sent[0].resolve({ profiles: [{ id: "p1", name: "Marta", default: true }] });
  assert.deepEqual(await reading, [{ id: "p1", name: "Marta", isDefault: true }]);
});

test("cards share one subscription, which ends with the last of them", async (t) => {
  const connection = new Connection();
  const library = libraryFor(connection, ENTITY);
  let heard = 0;
  const stops = [1, 2].map(() => library.listen(() => (heard += 1)));
  for (const stop of stops) t.after(stop);
  await settle();
  assert.equal(connection.subscriptions.length, 1);
  assert.deepEqual(connection.subscriptions[0].message, {
    type: "ha_silo/library/subscribe",
    entity_id: ENTITY,
  });
  assert.equal(heard, 0);
  connection.subscriptions[0].callback({ reason: "catalog" });
  assert.equal(heard, 2);
  stops[0]();
  assert.equal(connection.subscriptions[0].ended, false);
  stops[1]();
  assert.equal(connection.subscriptions[0].ended, true);
  assert.equal(connection.ready.size, 0);
  connection.subscriptions[0].callback({ reason: "catalog" });
  assert.equal(heard, 2);
});

test("after a lost connection the card subscribes and reads again", async (t) => {
  const connection = new Connection();
  const library = libraryFor(connection, ENTITY);
  let heard = 0;
  const stop = library.listen(() => (heard += 1));
  t.after(stop);
  await settle();
  connection.comeBack();
  await settle();
  assert.equal(connection.subscriptions.length, 2);
  // Its number belongs to somebody else on the new connection.
  assert.equal(connection.subscriptions[0].ended, false);
  assert.equal(heard, 1);
  connection.subscriptions[0].callback({});
  assert.equal(heard, 1);
  stop();
  assert.equal(connection.subscriptions[1].ended, true);
});

test("a subscription that is refused is tried again, ever less often", async () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
    const connection = new Connection();
    connection.refuse = "not_found";
    let heard = 0;
    const stop = libraryFor(connection, ENTITY).listen(() => (heard += 1));
    await settle();
    assert.equal(connection.subscriptions.length, 1);
    mock.timers.tick(5000);
    await settle();
    assert.equal(connection.subscriptions.length, 2);
    mock.timers.tick(5000);
    await settle();
    assert.equal(connection.subscriptions.length, 2);
    connection.refuse = null;
    mock.timers.tick(5000);
    await settle();
    assert.equal(connection.subscriptions.length, 3);
    assert.equal(heard, 1);
    stop();
    mock.timers.tick(600000);
    await settle();
    assert.equal(connection.subscriptions.length, 3);
  } finally {
    mock.timers.reset();
  }
});

test("a page that stays open reads again every 12 hours, while a card listens", async () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  const hours = (count) => mock.timers.tick(count * 3600 * 1000);
  try {
    const connection = new Connection();
    const library = libraryFor(connection, ENTITY);
    let heard = 0;
    const stops = [1, 2].map(() => library.listen(() => (heard += 1)));
    await settle();
    hours(11.9);
    assert.equal(heard, 0);
    hours(0.1);
    assert.equal(heard, 2);
    // A change leads to a reading anyway, and the time counts from there.
    hours(8);
    connection.subscriptions[0].callback({ reason: "catalog" });
    assert.equal(heard, 4);
    hours(11.9);
    assert.equal(heard, 4);
    hours(0.1);
    assert.equal(heard, 6);
    stops[0]();
    hours(12);
    assert.equal(heard, 7);
    stops[1]();
    hours(48);
    assert.equal(heard, 7);
    // Another card later starts anew.
    const stop = library.listen(() => (heard += 1));
    await settle();
    hours(12);
    assert.equal(heard, 8);
    stop();
  } finally {
    mock.timers.reset();
  }
});

/* ---------- The shelf ---------- */

/** A server with `count` titles, answering when told to. */
function server(count) {
  const asked = [];
  const read = (request) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    const start = Number(request.cursor ?? 0);
    asked.push({
      request,
      fail: async (code) => {
        reject({ code });
        await settle();
      },
      answer: async (list) => {
        const end = Math.min(count, start + request.limit);
        const ids = Array.from({ length: Math.max(0, end - start) }, (_, index) => `${start + index}`);
        resolve({ items: list ?? items(...ids), cursor: end < count ? String(end) : null, total: count });
        await settle();
      },
    });
    return promise;
  };
  return { asked, read };
}

test("pages follow the cursor until there is none", async () => {
  const { asked, read } = server(5);
  const shelf = new Shelf(read, () => {});
  shelf.ask({ source: "library" }, 2);
  assert.equal(shelf.loading, true);
  shelf.more();
  assert.equal(asked.length, 1);
  await asked[0].answer();
  assert.deepEqual(asked[0].request, { source: "library", limit: 2 });
  assert.equal(shelf.items.length, 2);
  shelf.more();
  shelf.more();
  assert.equal(asked.length, 2);
  assert.deepEqual(asked[1].request, { source: "library", limit: 2, cursor: "2" });
  await asked[1].answer();
  shelf.more();
  await asked[2].answer();
  assert.equal(shelf.items.length, 5);
  assert.equal(shelf.cursor, null);
  shelf.more();
  assert.equal(asked.length, 3);
});

test("an answer to an older question is dropped", async () => {
  const { asked, read } = server(3);
  const shelf = new Shelf(read, () => {});
  shelf.ask({ query: "ti" }, 5);
  shelf.ask({ query: "tide" }, 5);
  await asked[1].answer(items("right"));
  await asked[0].answer(items("wrong"));
  assert.deepEqual(shelf.items, items("right"));
  shelf.ask({ query: "x" }, 5);
  shelf.ask({ query: "y" }, 5);
  await asked[3].answer(items("fine"));
  await asked[2].fail("unknown_error");
  assert.equal(shelf.error, null);
});

test("reading again keeps the titles, and as many as were there", async () => {
  const { asked, read } = server(9);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 2);
  await asked[0].answer();
  shelf.more();
  await asked[1].answer();
  shelf.refresh();
  assert.equal(shelf.items.length, 4);
  // One larger page. Its cursor only fits pages of the same size.
  assert.equal(asked[2].request.limit, 4);
  assert.equal(asked[2].request.cursor, undefined);
  await asked[2].answer();
  assert.equal(shelf.items.length, 4);
  shelf.more();
  assert.deepEqual(asked[3].request, { limit: 4, cursor: "4" });
});

test("more than fits a page is read again in several", async () => {
  const { asked, read } = server(300);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 100);
  await asked[0].answer();
  shelf.more();
  await asked[1].answer();
  shelf.refresh();
  await asked[2].answer();
  assert.equal(shelf.loading, true);
  await asked[3].answer();
  assert.equal(shelf.items.length, 200);
  assert.equal(shelf.loading, false);
});

test("a change during a reading leads to one more", async () => {
  const { asked, read } = server(1);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 2);
  shelf.refresh();
  shelf.refresh();
  assert.equal(asked.length, 1);
  await asked[0].answer();
  assert.equal(asked.length, 2);
  await asked[1].answer();
  assert.equal(asked.length, 2);
  assert.equal(shelf.loading, false);
});

test("a failure keeps what was readable, unless it is no longer allowed", async () => {
  const { asked, read } = server(4);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 2);
  await asked[0].fail("not_supported");
  assert.equal(shelf.error, "not_supported");
  shelf.refresh();
  await asked[1].answer();
  assert.equal(shelf.error, null);
  shelf.refresh();
  await asked[2].fail("unknown_error");
  assert.equal(shelf.error, null);
  assert.equal(shelf.items.length, 2);
  shelf.refresh();
  await asked[3].fail("unauthorized");
  assert.equal(shelf.error, "unauthorized");
  assert.deepEqual(shelf.items, []);
});

test("a further page that fails can be asked for again", async () => {
  const { asked, read } = server(4);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 2);
  await asked[0].answer();
  shelf.more();
  await asked[1].fail("unknown_error");
  assert.equal(shelf.moreError, "unknown_error");
  assert.equal(shelf.items.length, 2);
  shelf.more();
  await asked[2].answer();
  assert.equal(shelf.moreError, null);
  assert.equal(shelf.items.length, 4);
});

test("a cursor the server forgot starts the shelf anew, but only once", async () => {
  const { asked, read } = server(9);
  const shelf = new Shelf(read, () => {});
  shelf.ask({}, 2);
  await asked[0].answer();
  shelf.more();
  await asked[1].fail("invalid_format");
  assert.equal(asked[2].request.cursor, undefined);
  await asked[2].answer();
  shelf.more();
  await asked[3].fail("invalid_format");
  assert.equal(asked.length, 4);
  assert.equal(shelf.moreError, "invalid_format");
});
