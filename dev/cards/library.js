/**
 * A pretended backend for the library card: the websocket commands of ha-silo
 * over invented titles, with drawn posters.
 */

import { wait } from "./home.js";

const HOUR = 3600;
const DAY = 86400000;
const ago = (days) => new Date(Date.now() - days * DAY).toISOString();

/* ---------- Pictures ---------- */

/** Drawings on a canvas 300 wide, for the lower part of a poster. */
const MOTIFS = {
  hills: (a, b, c) =>
    `<circle cx="215" cy="150" r="34" fill="${c}"/><path d="M0 300Q80 210 160 290T300 260V450H0Z" fill="${a}"/><path d="M0 360Q110 290 200 350T300 330V450H0Z" fill="${b}"/>`,
  peaks: (a, b, c) =>
    `<path d="M0 340L90 190 150 280 215 160 300 320V450H0Z" fill="${a}"/><path d="M90 190l-22 37 22-8 20 12zM215 160l-24 44 22-10 26 16z" fill="${c}"/><path d="M0 390L120 320 300 400V450H0Z" fill="${b}"/>`,
  boat: (a, b, c) =>
    `<path d="M150 150v150M158 165l70 120h-70z" fill="${c}" stroke="${c}" stroke-width="5"/><path d="M60 305h180l-30 45H90z" fill="${a}"/><path d="M0 345Q40 325 80 345T160 345 240 345 320 345V450H0Z" fill="${b}"/>`,
  city: (a, b, c) =>
    `<path d="M20 450V250h50v200zM85 450V180h60v270zM160 450V290h45v160zM220 450V215h60v235z" fill="${a}"/><path d="M100 205h12v16h-12zM120 240h12v16h-12zM235 240h12v16h-12zM255 280h12v16h-12zM35 280h10v14h-10zM100 290h12v16h-12z" fill="${c}"/><path d="M0 410h300v40H0z" fill="${b}"/>`,
  door: (a, b, c) =>
    `<path d="M80 450V230a70 70 0 0 1 140 0v220z" fill="${a}"/><path d="M105 450V235a45 45 0 0 1 90 0v215z" fill="${b}"/><circle cx="178" cy="330" r="7" fill="${c}"/>`,
  rings: (a, b, c) =>
    `<circle cx="150" cy="270" r="120" fill="${a}"/><circle cx="150" cy="270" r="80" fill="${b}"/><circle cx="150" cy="270" r="38" fill="${c}"/>`,
  tree: (a, b, c) =>
    `<path d="M143 250h14v150h-14z" fill="${c}"/><circle cx="150" cy="215" r="75" fill="${a}"/><circle cx="105" cy="250" r="45" fill="${a}"/><circle cx="198" cy="250" r="45" fill="${a}"/><path d="M0 395Q150 365 300 395V450H0Z" fill="${b}"/>`,
};

const escape = (text) => text.replace(/[&<>"]/g, (sign) => `&#${sign.charCodeAt(0)};`);

/** Break a title into lines that fit on a poster. */
function lines(title) {
  const found = [""];
  for (const word of title.split(" ")) {
    const line = `${found.at(-1)} ${word}`.trim();
    if (line.length > 14 && found.at(-1)) found.push(word);
    else found[found.length - 1] = line;
  }
  return found.slice(0, 2);
}

const svg = (width, height, content) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid slice">${content}</svg>`,
  )}`;

function draw(kind, title, { motif, colours }) {
  const [ground, a, b, c] = colours;
  const picture = MOTIFS[motif](a, b, c);
  if (kind === "backdrop") {
    // One landscape for all, in the colours of the title.
    return svg(
      960,
      540,
      `<rect width="960" height="540" fill="${ground}"/><circle cx="730" cy="150" r="58" fill="${c}"/><path d="M0 330Q170 200 360 300T720 270T960 250V540H0Z" fill="${a}"/><path d="M0 430Q240 330 500 410T960 370V540H0Z" fill="${b}"/>`,
    );
  }
  const words = lines(title)
    .map((line, index) => `<text x="24" y="${104 + index * 28}">${escape(line)}</text>`)
    .join("");
  return svg(
    300,
    450,
    `<rect width="300" height="450" fill="${ground}"/>${picture}<g fill="${c}" font-family="Georgia, serif" font-size="27" font-weight="700">${words}</g>`,
  );
}

/* ---------- Titles ---------- */

const LOOKS = [
  { motif: "hills", colours: ["#12263f", "#2f7f86", "#0c1a2b", "#f0dfb4"] },
  { motif: "boat", colours: ["#f3ead7", "#b8472f", "#2b6c8a", "#27404f"] },
  { motif: "door", colours: ["#6d1f2d", "#a83f49", "#3a0f18", "#f1cfa6"] },
  { motif: "tree", colours: ["#dfe6d2", "#5f8150", "#34512d", "#3d2f24"] },
  { motif: "city", colours: ["#232039", "#4c4478", "#15132a", "#f5c668"] },
  { motif: "rings", colours: ["#f2c14e", "#e4783a", "#b23a32", "#4b1b1b"] },
  { motif: "peaks", colours: ["#9fc3cf", "#4d7487", "#26414f", "#f7f7f2"] },
];

let count = 0;
function title(fields, look) {
  count += 1;
  return {
    content_id: `demo-${count}`,
    media_type: "movie",
    ...fields,
    look: LOOKS[look ?? count % LOOKS.length],
  };
}

const film = (name, year, more = {}, look) =>
  title(
    {
      title: name,
      year,
      added_at: ago(30 + count),
      runtime: 96 + ((count * 7) % 50),
      genres: ["Drama", "Adventure"],
      content_rating: "PG-13",
      rating_tmdb: 6.1 + ((count * 3) % 30) / 10,
      overview: "Two people who never meant to stay find that the last ferry has gone, and that the island has other plans for the winter.",
      quality: { resolution: "1080p", audio: "AAC", audio_channels: 2 },
      ...more,
    },
    look,
  );

const HARBOUR = title(
  {
    media_type: "series",
    title: "The Harbour",
    year: 2023,
    added_at: ago(1),
    genres: ["Drama", "Mystery"],
    content_rating: "TV-14",
    rating_tmdb: 8.4,
    unwatched_count: 7,
    watched: false,
    favorite: true,
    overview: "A pilot boat comes back without its pilot. In a town where everybody knows the tides, nobody admits to knowing more.",
  },
  1,
);

const LAMPS = title(
  {
    media_type: "series",
    title: "Lamplighters of the Lower Town and Their Many Apprentices",
    year: 2019,
    added_at: ago(40),
    genres: ["Fantasy"],
    rating_tmdb: 7.7,
    watched: true,
    unwatched_count: 0,
  },
  4,
);

function episode(series, season, number, name, more = {}) {
  return title(
    {
      media_type: "episode",
      title: name,
      series_id: series.content_id,
      series_title: series.title,
      season_number: season,
      episode_number: number,
      air_date: `2023-0${season}-${String(number * 3).padStart(2, "0")}`,
      added_at: ago(12),
      runtime: 48 + number,
      overview: "The fog lifts for an hour, which is long enough to see that one mooring is empty.",
      quality: { resolution: "2160p", hdr: "HDR10", audio: "E-AC-3", audio_channels: 6 },
      ...more,
    },
    (LOOKS.indexOf(series.look) + number) % LOOKS.length,
  );
}

const NAMES = ["Low Tide", "The Empty Mooring", "Salt", "What the Pilot Saw", "Ebb", "Lights Out", "Storm Glass", "Home Water"];
const EPISODES = [1, 2].flatMap((season) =>
  NAMES.slice(0, season === 1 ? 8 : 5).map((name, index) =>
    episode(HARBOUR, season, index + 1, season === 1 ? name : `${name}, Again`, {
      watched: season === 1 && index < 6,
    }),
  ),
);
const STARTED = Object.assign(EPISODES[6], {
  progress: { position: 0.4 * HOUR, duration: 0.9 * HOUR },
  next_up: false,
  spoiler: true,
});
const NEXT = Object.assign(EPISODES[7], { next_up: true, spoiler: true, added_at: ago(1.5) });

const FILMS = [
  film("Northern Lights", 2025, { added_at: ago(0.5), quality: { resolution: "2160p", hdr: "Dolby Vision", audio: "TrueHD", audio_channels: 8 }, rating_tmdb: 7.9 }, 0),
  film("Salt and Paper", 2021, { added_at: ago(2), progress: { position: 4100, duration: 6200 } }, 5),
  film("Orchard", 2024, { watched: true, favorite: true, added_at: ago(5) }, 3),
  film("The Long Way Up", 2018, { rating_tmdb: 8.1 }, 6),
  film("Second Floor, Left", 2022, { no_picture: true }),
  // Watched before, and started again.
  film("Night Tram", 2020, { watched: true, progress: { position: 1500, duration: 6000 } }, 4),
  film("The Extraordinarily Long Journey of a Very Small Suitcase", 2016),
  film("Tinder & Flint <b>1</b>", 2011),
  film("Red Door", 2015, {}, 2),
];
const MORE = [
  "Paper Moons", "Winter Quarters", "A Quiet Engine", "Glasshouse", "The Cartographer", "Six Bells",
  "Copper Rain", "Halfway House", "Marble", "The Swimmer's Map", "Blue Hour", "Ferry Weather",
  "Ink", "Thirteen Steps", "The Beekeeper's Week", "Lighthouse Road", "Chalk", "Afterglow",
  "Borrowed Coats", "The Last Allotment", "Tidewrack", "Understudy", "Snow on the Line", "Kettle",
  "Open Water", "The Clockmaker", "Gravel", "Ninety Days of Rain",
].map((name, index) => film(name, 1994 + index));

const ARRIVALS = [FILMS[0], HARBOUR, NEXT, ...FILMS.slice(1), LAMPS, ...MORE];
const PROFILES = [
  { id: "profile-marta", name: "Marta", default: true },
  { id: "profile-ines", name: "Ines", default: false },
  { id: "profile-paolo", name: "Paolo", default: false },
];
const SOURCES = {
  recently_added: ARRIVALS,
  trending: [FILMS[3], LAMPS, FILMS[0], FILMS[5], HARBOUR, FILMS[1], MORE[2], MORE[5]],
  continue_watching: [STARTED, FILMS[1], FILMS[5], NEXT],
  next_up: [NEXT],
  favorites: [HARBOUR, FILMS[2]],
  library: ARRIVALS.filter((item) => item.media_type !== "episode"),
};
const ALL = [...new Set([...ARRIVALS, ...EPISODES])];

/** The title that the player of the demo page says is being watched. */
export const WATCHED_ID = FILMS[3].content_id;

const LIST_FIELDS = ["look", "no_picture"];

/* ---------- The connection ---------- */

export class LibraryBackend {
  /**
   * `error` fails every reading with that code, `delay` is in milliseconds, or
   * Infinity for an answer that never comes. `failMore` fails further pages,
   * `writes` is what the key may do, `source` replaces the titles.
   */
  constructor({ error, delay = 150, writes = true, failMore, failWrites, brokenPictures, titles, log = () => {} } = {}) {
    Object.assign(this, { error, delay, writes, failMore, failWrites, brokenPictures, titles, log });
    this.connected = true;
    this.requests = [];
    this._changes = new Map();
    this._subscribers = new Set();
    this._ready = new Set();
  }

  /** What `hass.hassUrl` makes of a picture's path here. */
  picture(path) {
    const [, id, kind] = /^\/api\/ha_silo\/image\/demo\/(.+)\/(poster|backdrop)$/.exec(path) ?? [];
    const item = ALL.find((candidate) => candidate.content_id === id);
    if (!item) return undefined;
    if (this.brokenPictures) return "data:image/png;base64,broken";
    return draw(kind, item.series_title ?? item.title, item.look);
  }

  addEventListener(name, listener) {
    if (name === "ready") this._ready.add(listener);
  }

  removeEventListener(name, listener) {
    if (name === "ready") this._ready.delete(listener);
  }

  async subscribeMessage(callback, message) {
    this.requests.push(message);
    await wait(50);
    if (this.error) throw { code: this.error, message: "raw text of the server" };
    this._subscribers.add(callback);
    return async () => this._subscribers.delete(callback);
  }

  /** Say that something changed, as ha-silo does. */
  change(reason = "catalog") {
    for (const subscriber of this._subscribers) subscriber({ reason });
  }

  /** Drop the connection and come back, as after a restart. */
  restart() {
    this._subscribers.clear();
    for (const listener of this._ready) listener();
  }

  async sendMessagePromise(message) {
    this.requests.push(message);
    const command = message.type.replace("ha_silo/library/", "");
    this.log(message.type, { ...message, type: undefined });
    if (this.delay === Infinity) return new Promise(() => {});
    await wait(this.delay);
    if (this.error) throw { code: this.error, message: "raw text of the server" };
    if (!this[`_${command}`]) throw { code: "unknown_command", message: "Unknown command." };
    return structuredClone(this[`_${command}`](message));
  }

  _send(item) {
    const { no_picture: none, ...rest } = item;
    const sent = { ...rest, ...this._changes.get(item.content_id) };
    for (const field of LIST_FIELDS) delete sent[field];
    if (this._changes.get(item.content_id)?.watched !== undefined) delete sent.progress;
    const path = `/api/ha_silo/image/demo/${item.content_id}`;
    return {
      ...sent,
      images: none ? {} : { poster: `${path}/poster`, backdrop: `${path}/backdrop` },
      open_url: `https://silo.example/item/${item.content_id}`,
    };
  }

  /** The profile that a message names, as ha-silo finds it. */
  _whose({ entity_id: entity, profile }) {
    if (!entity.startsWith("event.")) return { name: "Ana" };
    if (!profile) return PROFILES.find((row) => row.default);
    const same = (name) => name.toLowerCase() === profile.toLowerCase();
    const found = PROFILES.find(({ id, name }) => id === profile || same(name));
    if (!found) throw { code: "not_found", message: "raw text of the server" };
    return found;
  }

  _profiles() {
    return { profiles: PROFILES };
  }

  _overview(message) {
    return {
      profile: { name: this._whose(message).name },
      libraries: [
        { id: "1", name: "Movies", media_type: "movies" },
        { id: "2", name: "Series", media_type: "series" },
      ],
      can_write: this.writes,
    };
  }

  _items(message) {
    const { source, query, media_type: kind, library_id: library } = message;
    const { filter, sort, descending, limit = 20, cursor } = message;
    if (this.failMore && cursor) throw { code: "unknown_error", message: "raw text of the server" };
    let found = this.titles ?? SOURCES[source] ?? ARRIVALS;
    // Another profile, other titles.
    if (this._whose(message).default === false) found = found.toReversed();
    // Silo has this row on its home page only.
    if (source === "trending" && library) found = [];
    if (query) {
      found = ALL.filter((item) =>
        `${item.title} ${item.series_title ?? ""}`.toLowerCase().includes(query.toLowerCase()),
      );
    }
    found = found.map((item) => this._send(item));
    if (kind) found = found.filter((item) => item.media_type === kind);
    if (library) found = found.filter((item) => (item.media_type === "movie") === (library === "1"));
    if (source === "library") {
      if (filter !== "all") found = found.filter((item) => Boolean(item.watched) === (filter === "watched"));
      const field = { added: "added_at", rating: "rating_tmdb", release: "year" }[sort] ?? sort;
      found.sort((a, b) => (a[field] > b[field] ? 1 : -1) * ((descending ?? sort !== "title") ? -1 : 1));
    }
    const start = Number(cursor ?? 0);
    const end = start + limit;
    return {
      items: found.slice(start, end),
      next_cursor: end < found.length ? String(end) : null,
      total: found.length,
      total_exact: true,
    };
  }

  _item({ content_id: id }) {
    const item = ALL.find((candidate) => candidate.content_id === id);
    if (!item) throw { code: "not_in_silo", message: "raw text of the server" };
    const detail = {
      ...this._send(item),
      tagline: item.media_type === "movie" ? "Nobody leaves before spring." : undefined,
      cast: [
        { name: "Mira Vogrin", role: "The pilot" },
        { name: "Tobias Lund", role: "Harbour master" },
        { name: "Ines Carvalho" },
      ],
      studios: ["Grey Pier Pictures"],
      trailer_url: item.media_type === "movie" ? "https://video.example/trailer" : undefined,
      versions: item.media_type === "movie" ? ["2160p HDR10", "1080p"] : undefined,
    };
    if (item.media_type !== "series") return { item: detail };
    const own = EPISODES.filter((entry) => entry.series_id === id);
    const seasons = [...new Set(own.map((entry) => entry.season_number))].map((number) => {
      const episodes = own.filter((entry) => entry.season_number === number).map((entry) => this._send(entry));
      return {
        season_number: number,
        title: `Season ${number}`,
        episode_count: episodes.length,
        watched_count: episodes.filter((entry) => entry.watched).length,
        images: {},
      };
    });
    return { item: detail, seasons };
  }

  _episodes({ series_id: id, season_number: season }) {
    return {
      items: EPISODES.filter((item) => item.series_id === id && item.season_number === season).map(
        (item) => this._send(item),
      ),
    };
  }

  _set_state({ content_id: id, watched, favorite }) {
    if (this.failWrites) throw { code: this.failWrites, message: "raw text of the server" };
    const change = {
      ...this._changes.get(id),
      ...(watched !== undefined && { watched }),
      ...(favorite !== undefined && { favorite }),
    };
    this._changes.set(id, change);
    setTimeout(() => this.change("progress"), 300);
    return {};
  }
}
