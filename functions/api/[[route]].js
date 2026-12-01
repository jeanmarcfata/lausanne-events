// "Intéressé·e · Interested" counts for the website: a Cloudflare Pages Function (deployed with the site on
// every push) and a D1 database bound as DB (tables: migrations/). Same address as the site:
//
//   POST /api/interest  {"event_key": "...", "on": true|false, "device": "<random UUID>"}  -> {"ok", "on", "count"}
//        one row per (event, device); on=false removes it. event_key = the saved-event key of docs/app.js
//        (post link|date|start time) and must be in the current events.json.
//   GET  /api/counts    -> {"counts": {"<event_key>": N, ...}}  events of events.json only, cached ~60 s
//
// Anonymous by design: no accounts, no cookies. The device id is a random UUID made by the browser; only a
// hash of it with the event key is stored, so one device's interests can't be linked together. The IP is
// never stored: only an HMAC of it with a random salt that changes every day, for the day's rate limits
// (earlier days' salts and counters are deleted). Without the DB binding every call answers 503 and the
// site just hides the counts.

export const LIMITS = {
  perHour: 120,          // POSTs per IP per hour (campus Wi-Fi puts many students behind one IP: keep it generous)
  perEventPerDay: 10,    // "on" taps per IP per event per day: one person can't inflate an event
};
const TTL_MS = 60_000;   // events.json keys and the counts are reused this long
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Same key as savedKey() in docs/app.js (the selftest checks they agree).
export function savedKey(e) { return `${e.post_url || "#" + e.id}|${e.date}|${e.start_time || ""}`; }
const keyDate = k => (/\|(\d{4}-\d{2}-\d{2})\|[^|]*$/.exec(k) || [])[1] || "";

let keysCache = null, countsCache = null, saltCache = null;
export function resetCaches() { keysCache = countsCache = saltCache = null; }

const enc = new TextEncoder();
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");
const sha256 = async s => hex(await crypto.subtle.digest("SHA-256", enc.encode(s))).slice(0, 32);
async function hmac(key, s) {
  const k = await crypto.subtle.importKey("raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", k, enc.encode(s))).slice(0, 32);
}
const isoDay = ms => new Date(ms).toISOString().slice(0, 10);
const addDays = (day, n) => isoDay(Date.parse(day + "T00:00:00Z") + n * 86400000);

function json(body, status = 200, headers = {}) {
  return new Response(JSON.stringify(body), {
    status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...headers },
  });
}

// The keys of the events in the site's current events.json (read through the static files, not the web).
async function eventKeys(env, request, now) {
  if (keysCache && now - keysCache.at < TTL_MS) return keysCache.keys;
  const r = await env.ASSETS.fetch(new URL("/events.json", request.url).toString());
  if (!r.ok) throw new Error(`events.json: HTTP ${r.status}`);
  const data = await r.json();
  const keys = new Set((data.events || []).filter(e => e && e.date).map(savedKey));
  keysCache = { at: now, keys };
  return keys;
}

// The day's random salt for the IP hashes. The day's first request makes it and deletes the earlier
// salts, the earlier rate counters, and the interests in events that are over.
async function dailySalt(db, day, keys) {
  if (saltCache && saltCache.day === day) return saltCache.salt;
  let row = await db.prepare("SELECT salt FROM salt WHERE day = ?").bind(day).first();
  if (!row) {
    await db.batch([
      db.prepare("INSERT OR IGNORE INTO salt (day, salt) VALUES (?, ?)").bind(day, hex(crypto.getRandomValues(new Uint8Array(32)))),
      db.prepare("DELETE FROM salt WHERE day < ?").bind(day),
      db.prepare("DELETE FROM rate WHERE day < ?").bind(day),
    ]);
    if (keys.size) {        // over = dated before yesterday and gone from events.json (exhibitions stay)
      const old = (await db.prepare("SELECT DISTINCT event_key FROM interest WHERE event_date < ?")
        .bind(addDays(day, -1)).all()).results.map(r => r.event_key).filter(k => !keys.has(k));
      if (old.length) await db.batch(old.map(k => db.prepare("DELETE FROM interest WHERE event_key = ?").bind(k)));
    }
    row = await db.prepare("SELECT salt FROM salt WHERE day = ?").bind(day).first();
  }
  saltCache = { day, salt: row.salt };
  return row.salt;
}

async function interest(request, env, now) {
  if (!env.DB) return json({ error: "not set up yet" }, 503);
  if (!/^application\/json\b/i.test(request.headers.get("content-type") || "")) return json({ error: "send JSON" }, 415);
  const text = await request.text();
  if (text.length > 2000) return json({ error: "too big" }, 413);
  let body;
  try { body = JSON.parse(text); } catch (_) { return json({ error: "not JSON" }, 400); }
  const { event_key: key, on, device } = body || {};
  if (typeof key !== "string" || key.length > 600 || typeof on !== "boolean" || typeof device !== "string" || !UUID.test(device)) {
    return json({ error: "expected {event_key, on, device}" }, 400);
  }
  const keys = await eventKeys(env, request, now);
  if (!keys.has(key)) return json({ error: "unknown event" }, 404);

  const db = env.DB, day = isoDay(now), hour = new Date(now).toISOString().slice(0, 13);
  const ip = await hmac(await dailySalt(db, day, keys), request.headers.get("cf-connecting-ip") || "?");
  const bump = k => db.prepare("INSERT INTO rate (k, day, n) VALUES (?, ?, 1) ON CONFLICT (k) DO UPDATE SET n = n + 1 RETURNING n")
    .bind(k, day);
  const seen = await db.batch(on ? [bump(`${ip}|h|${hour}`), bump(`${ip}|e|${key}`)] : [bump(`${ip}|h|${hour}`)]);
  if (seen[0].results[0].n > LIMITS.perHour || (on && seen[1].results[0].n > LIMITS.perEventPerDay)) {
    return json({ error: "too many, try again later" }, 429, { "retry-after": "3600" });
  }

  const voter = await sha256(`${device.toLowerCase()}|${key}`);
  const [, counted] = await db.batch([
    on ? db.prepare("INSERT OR IGNORE INTO interest (event_key, voter, event_date) VALUES (?, ?, ?)").bind(key, voter, keyDate(key))
       : db.prepare("DELETE FROM interest WHERE event_key = ? AND voter = ?").bind(key, voter),
    db.prepare("SELECT COUNT(*) AS n FROM interest WHERE event_key = ?").bind(key),
  ]);
  const count = counted.results[0].n;
  if (countsCache) {                    // this instance's cached counts follow at once
    if (count) countsCache.counts[key] = count; else delete countsCache.counts[key];
  }
  return json({ ok: true, on, count });
}

async function counts(request, env, now) {
  if (!env.DB) return json({ error: "not set up yet" }, 503);
  if (!countsCache || now - countsCache.at >= TTL_MS) {
    const keys = await eventKeys(env, request, now);
    const rows = (await env.DB.prepare("SELECT event_key, COUNT(*) AS n FROM interest GROUP BY event_key").all()).results;
    const c = {};
    for (const r of rows) if (keys.has(r.event_key)) c[r.event_key] = r.n;
    countsCache = { at: now, counts: c };
  }
  return json({ counts: countsCache.counts }, 200, { "cache-control": "public, max-age=60" });
}

// Everything under /api/ comes here. now: for the tests.
export async function handle(request, env, now = Date.now()) {
  const path = new URL(request.url).pathname.replace(/\/+$/, "");
  try {
    if (path === "/api/counts") {
      return request.method === "GET" ? await counts(request, env, now) : json({ error: "use GET" }, 405, { allow: "GET" });
    }
    if (path === "/api/interest") {
      return request.method === "POST" ? await interest(request, env, now) : json({ error: "use POST" }, 405, { allow: "POST" });
    }
    return json({ error: "not found" }, 404);
  } catch (err) {
    console.error("interest api:", err && err.message);
    return json({ error: "unavailable" }, 503);
  }
}

export const onRequest = context => handle(context.request, context.env);
