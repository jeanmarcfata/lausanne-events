// Offline checks for the "Intéressé·e" counts API (functions/api/[[route]].js). D1 is played by Node's
// built-in SQLite with the tables from migrations/. Run by selftest.py when Node.js is installed.
// Usage: node selftest_functions.mjs
import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
let sqlite;
try { sqlite = await import("node:sqlite"); } catch (_) {
  console.log("  skip interest API tests (this Node.js has no node:sqlite; 22.13+ has it)");
  process.exit(0);
}
const api = await import(pathToFileURL(path.join(root, "functions", "api", "[[route]].js")).href);
const site = createRequire(import.meta.url)(path.join(root, "docs", "app.js"));
let fails = 0;
const ok = (c, m) => { console.log((c ? "  ok   " : "  FAIL ") + m); if (!c) fails++; };

// A stand-in for Cloudflare D1: prepare().bind().first() / .all() / .run(), and batch() in one transaction.
class FakeD1 {
  constructor() {
    this.db = new sqlite.DatabaseSync(":memory:");
    for (const f of readdirSync(path.join(root, "migrations")).filter(f => f.endsWith(".sql")).sort()) {
      this.db.exec(readFileSync(path.join(root, "migrations", f), "utf8"));
    }
    this.queries = 0;
  }
  prepare(sql) {
    const self = this;
    const stmt = args => ({
      bind: (...a) => stmt(a),
      async first(col) { self.queries++; const r = self.db.prepare(sql).get(...args); return r === undefined ? null : col ? r[col] : { ...r }; },
      async all() { self.queries++; return { success: true, results: self.db.prepare(sql).all(...args).map(r => ({ ...r })) }; },
      async run() { self.queries++; const i = self.db.prepare(sql).run(...args); return { success: true, meta: { changes: Number(i.changes) } }; },
    });
    return stmt([]);
  }
  async batch(stmts) {
    this.db.exec("BEGIN");
    try { const out = []; for (const s of stmts) out.push(await s.all()); this.db.exec("COMMIT"); return out; }
    catch (e) { this.db.exec("ROLLBACK"); throw e; }
  }
  rows(table) { return this.db.prepare(`SELECT * FROM ${table}`).all().map(r => ({ ...r })); }
}

const EVENTS = [
  { id: 1, post_url: "https://www.instagram.com/p/AAA/", date: "2026-12-03", start_time: "18:00", title: "Quiz" },
  { id: 2, post_url: "https://www.instagram.com/p/AAA/", date: "2026-12-03", start_time: "21:00", title: "Party" },
  { id: 3, post_url: "https://www.instagram.com/p/BBB/", date: "2026-11-19", start_time: null, end_date: "2027-04-24", title: "Expo" },
];
const KEY = api.savedKey(EVENTS[0]), KEY2 = api.savedKey(EVENTS[1]), EXPO = api.savedKey(EVENTS[2]);
const env = (db, events = EVENTS) => ({
  DB: db, ASSETS: { fetch: async () => new Response(JSON.stringify({ events }), { headers: { "content-type": "application/json" } }) },
});
const URL0 = "https://leplan-lausanne.pages.dev/api/";
const dev = n => `0000000${n}-aaaa-4bbb-8ccc-${String(n).padStart(12, "0")}`.slice(-36);
const post = (body, { ip = "198.51.100.7", type = "application/json" } = {}) => new Request(URL0 + "interest", {
  method: "POST", headers: { "content-type": type, "cf-connecting-ip": ip },
  body: typeof body === "string" ? body : JSON.stringify(body),
});
const NOW = Date.parse("2026-12-01T10:00:00Z");
const call = async (req, e, now = NOW) => { const r = await api.handle(req, e, now); return [r.status, await r.json(), r]; };
const tap = (key, on, n, opts, e, now) => call(post({ event_key: key, on, device: dev(n) }, opts), e, now);

ok(EVENTS.every(e => api.savedKey(e) === site.savedKey(e)), "event key = the website's saved-event key (post link|date|time)");

api.resetCaches();
let [s] = await call(post({ event_key: KEY, on: true, device: dev(1) }), env(undefined));
let [s2] = await call(new Request(URL0 + "counts"), env(undefined));
ok(s === 503 && s2 === 503, "no database bound yet: 503 (the site then just hides the counts)");

api.resetCaches();
const db = new FakeD1(), E = env(db);
let r1 = await tap(KEY, true, 1, {}, E), r2 = await tap(KEY, true, 1, {}, E), r3 = await tap(KEY, true, 2, {}, E);
ok(r1[0] === 200 && r1[1].count === 1 && r2[1].count === 1 && r3[1].count === 2,
   "POST on: counted once per device per event (same device again: still 1; another device: 2)");
let r4 = await tap(KEY, false, 1, {}, E), r5 = await tap(KEY, false, 1, {}, E);
ok(r4[1].count === 1 && r5[0] === 200 && r5[1].count === 1, "POST on=false removes that device's row (twice: no harm)");

let [cs, cb, cr] = await call(new Request(URL0 + "counts"), E);
ok(cs === 200 && JSON.stringify(cb) === JSON.stringify({ counts: { [KEY]: 1 } })
   && /max-age=60/.test(cr.headers.get("cache-control")), "GET /api/counts: every count in one answer, cacheable 60 s");
const q = db.queries;
await tap(KEY2, true, 3, {}, E);
const q2 = db.queries;
[, cb] = await call(new Request(URL0 + "counts"), E, NOW + 30_000);
ok(db.queries === q2 && cb.counts[KEY2] === 1 && q2 > q, "counts reused for 60 s (no database query), and a tap shows in them at once");
[, cb] = await call(new Request(URL0 + "counts"), E, NOW + 61_000);
ok(db.queries > q2 && cb.counts[KEY] === 1 && cb.counts[KEY2] === 1, "after 60 s the counts are read again");

const bad = [
  [post({ event_key: "https://www.instagram.com/p/ZZZ/|2026-12-03|18:00", on: true, device: dev(4) }), 404, "an event not in events.json"],
  [post({ event_key: KEY, on: true, device: "my-phone" }), 400, "a device id that isn't a UUID"],
  [post({ event_key: KEY, on: "yes", device: dev(4) }), 400, "'on' not true/false"],
  [post("event_key=x", { type: "application/x-www-form-urlencoded" }), 415, "a form post (not JSON)"],
  [post("{nope"), 400, "broken JSON"],
  [post({ event_key: KEY, on: true, device: dev(4), pad: "x".repeat(3000) }), 413, "a huge body"],
  [new Request(URL0 + "interest"), 405, "GET /api/interest"],
  [new Request(URL0 + "counts", { method: "POST" }), 405, "POST /api/counts"],
  [new Request(URL0 + "other"), 404, "another /api/ address"],
];
const got = [];
for (const [req, want] of bad) got.push((await api.handle(req, E, NOW)).status === want);
ok(got.every(Boolean), "refused: " + bad.map(b => b[2]).join(", ") + (got.every(Boolean) ? "" : ` (${got})`));

// abuse limits: per IP and event per day, per IP per hour
api.resetCaches();
const db2 = new FakeD1(), E2 = env(db2);
const st = [];
for (let n = 10; n < 21; n++) st.push((await tap(KEY, true, n, { ip: "203.0.113.9" }, E2))[0]);
let other = await tap(KEY, true, 99, { ip: "192.0.2.44" }, E2);
ok(st.slice(0, 10).every(x => x === 200) && st[10] === 429 && other[0] === 200 && other[1].count === 11,
   `one IP adds at most ${api.LIMITS.perEventPerDay} interests to an event a day (11th: 429); other IPs aren't affected`);
const saved = api.LIMITS.perHour;
api.LIMITS.perHour = 3;
const hr = [];
for (let n = 30; n < 34; n++) hr.push((await tap(KEY2, n % 2 === 0, n, { ip: "198.51.100.200" }, E2))[0]);
const nextHour = await tap(KEY2, true, 40, { ip: "198.51.100.200" }, E2, NOW + 3600_000);
api.LIMITS.perHour = saved;
ok(hr.join() === "200,200,200,429" && nextHour[0] === 200, "and at most LIMITS.perHour requests per IP per hour (on or off)");

const dump = JSON.stringify([db2.rows("interest"), db2.rows("rate"), db2.rows("salt")]);
ok(!/203\.0\.113\.9|198\.51\.100|192\.0\.2\.44/.test(dump) && !dump.includes(dev(10)) && !dump.includes("aaaa-4bbb"),
   "the database holds no IP address and no device id (only salted hashes)");
await tap(KEY2, true, 10, { ip: "192.0.2.1" }, E2);          // device 10 again, on another event
const rows = db2.rows("interest");
const onKey = rows.filter(r => r.event_key === KEY).map(r => r.voter), onKey2 = rows.filter(r => r.event_key === KEY2).map(r => r.voter);
ok(onKey.length === 11 && onKey2.length > 0 && !onKey2.some(v => onKey.includes(v)),
   "one device's rows for two events have unrelated hashes (its interests can't be linked together)");

// the next day: new salt, yesterday's counters gone, old events' interests deleted, running exhibitions kept
const ipKeysBefore = new Set(db2.rows("rate").map(r => r.k.split("|")[0]));
db2.db.prepare("INSERT INTO interest (event_key, voter, event_date) VALUES (?, 'x', '2026-11-20')").run("https://www.instagram.com/p/OLD/|2026-11-20|20:00");
db2.db.prepare("INSERT INTO interest (event_key, voter, event_date) VALUES (?, 'y', '2026-11-19')").run(EXPO);
const tomorrow = NOW + 86400_000;
await tap(KEY, true, 50, { ip: "203.0.113.9" }, E2, tomorrow);
const rate = db2.rows("rate"), salts = db2.rows("salt"), keys = new Set(db2.rows("interest").map(r => r.event_key));
ok(salts.length === 1 && salts[0].day === "2026-12-02" && rate.every(r => r.day === "2026-12-02")
   && !rate.some(r => ipKeysBefore.has(r.k.split("|")[0])),
   "a new day: new random salt (the same IP hashes differently), yesterday's salt and counters deleted");
ok(!keys.has("https://www.instagram.com/p/OLD/|2026-11-20|20:00") && keys.has(EXPO) && keys.has(KEY),
   "interests in events that are over are deleted; a running exhibition (old date, still in events.json) keeps its");
let tomorrowTap = await tap(KEY, true, 51, { ip: "203.0.113.9" }, E2, tomorrow);
ok(tomorrowTap[0] === 200, "the per-event limit starts again each day");

api.resetCaches();
const db3 = new FakeD1();
await tap(KEY, true, 1, {}, env(db3));
api.resetCaches();
[, cb] = await call(new Request(URL0 + "counts"), env(db3, EVENTS.slice(1)));
ok(JSON.stringify(cb.counts) === "{}", "counts only for events still in events.json");

console.log(fails ? `\n${fails} check(s) FAILED` : "\nAll interest API checks passed");
process.exit(fails ? 1 : 0);
