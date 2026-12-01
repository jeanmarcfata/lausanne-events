// The events website. Reads events.json (written by export.py) and shows it; no build step.
(function () {
  "use strict";

  const SITE = Object.assign({ name: "Le Plan · EPFL & UNIL", instagram: "", reportUrl: "", goatcounter: "",
                               COUNT_THRESHOLD: 5, IOS_HAPTIC_OVERLAY: true },
                             (typeof window !== "undefined" && window.SITE) || {});
  const TZ = "Europe/Zurich";
  const VIEWS = { today: 1, week: 7 };              // the list views: how many days they show, starting today
  const ALL_VIEWS = ["today", "week", "month", "saved"];   // + the month grid and the saved events
  const VIEW_WORDS = { today: "today", week: "this week", month: "this month", tonight: "tonight" };
  // category -> [filter label, card label, emoji]
  const CATS = {
    party: ["Parties", "Party", "🎉"], concert: ["Concerts", "Concert", "🎵"], talk: ["Talks", "Talk", "🎤"],
    workshop: ["Workshops", "Workshop", "🛠️"], sport: ["Sport", "Sport", "⚽"], culture: ["Culture", "Culture", "🎭"],
    food: ["Food", "Food", "🍕"], social: ["Social", "Social", "🤝"], career: ["Career", "Career", "💼"],
    games: ["Games", "Games", "🎲"], other: ["Other", "Other", "✨"],
  };
  const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                  "October", "November", "December"];

  // ---------- dates (all as "YYYY-MM-DD" strings; "today" is today in Lausanne, whatever the phone's zone)

  function zurichToday(now) { return zurichClock(now).day; }
  function zurichClock(now) {                        // -> { day: "YYYY-MM-DD", time: "HH:MM" } in Lausanne
    const p = {};
    new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
                                       hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(now || new Date()).forEach(x => { p[x.type] = x.value; });
    return { day: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
  }

  // ---------- "Ce soir": from 17:00 to 05:00 (Lausanne), Today shows the evening: what started at most 30 min
  // ago, until 05:00 the next morning. After midnight it's still the same night ("01:30" -> "25:30").
  const EVENING = "17:00", NIGHT_END = "05:00";
  const late = t => String(Number(t.slice(0, 2)) + 24) + t.slice(2);
  function isEvening(now) { const t = zurichClock(now).time; return t >= EVENING || t < NIGHT_END; }
  function tonight(events, now) {
    let { day, time } = zurichClock(now);
    if (time < NIGHT_END) { day = addDays(day, -1); time = late(time); }
    const [h, m] = time.split(":").map(Number), ago = Math.max(0, h * 60 + m - 30);
    const from = `${String(Math.floor(ago / 60)).padStart(2, "0")}:${String(ago % 60).padStart(2, "0")}`;
    const next = addDays(day, 1);
    const at = e => (e.date === day ? e.start_time : e.date === next && e.start_time < NIGHT_END ? late(e.start_time) : null);
    return events.filter(e => e.start_time && at(e) && at(e) >= from)
      .sort((a, b) => at(a).localeCompare(at(b)) || a.title.localeCompare(b.title));
  }
  function utc(iso) { const [y, m, d] = iso.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d)); }
  function addDays(iso, n) { const d = utc(iso); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
  function dayLabel(iso) { const d = utc(iso); return `${DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; }
  function shortLabel(iso) { const d = utc(iso); return `${DAYS[d.getUTCDay()].slice(0, 3)} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()].slice(0, 3)}`; }
  function dayMonth(iso) { const d = utc(iso); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()].slice(0, 3)}`; }

  // The day an event is listed under: its own date, or today if it started earlier and is still running.
  // null = it's over.
  function shownOn(e, today) {
    if (e.date >= today) return e.date;
    if (e.end_date && e.end_date >= today) return today;
    return null;
  }

  // Events that started on an earlier day and are still running (exhibitions...) get their own
  // "Ongoing" section at the end of the list. In a day, all-day and unconfirmed events are "quiet":
  // at the bottom of the day, muted.
  const ONGOING = "ongoing";
  function isQuiet(e, day) { return day === ONGOING || !e.start_time || !!e.unconfirmed; }

  // In a day: timed events by time, then quiet ones (unconfirmed by time, then all-day);
  // ongoing: the ones ending soonest first.
  function sortDay(evs, g) {
    const key = e => (g === ONGOING ? e.end_date : (isQuiet(e, g) ? "1" : "0") + (e.start_time || "99:98"));
    return evs.sort((a, b) => key(a).localeCompare(key(b)) || a.title.localeCompare(b.title));
  }

  // Events to show: [[day, [events...]], ..., ["ongoing", [events...]]]. pinId: an event shown whatever
  // the range and filters (one opened from a shared link).
  function groupEvents(events, today, days, keep, pinId) {
    const last = addDays(today, days - 1);
    const groups = new Map();
    for (const e of events) {
      const d = shownOn(e, today);
      if (!d || (e.id !== pinId && (d > last || !keep(e)))) continue;
      const g = e.date < today ? ONGOING : d;
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(e);
    }
    return [...groups.keys()].sort().map(g => [g, sortDay(groups.get(g), g)]);   // "ongoing" sorts after dates
  }

  // ---------- month view: a Monday-to-Sunday grid ("YYYY-MM" months). An event is drawn on its start date
  // only, and only from today on: events that started earlier and still run (exhibitions) aren't repeated
  // on every day, they stay in the "Ongoing" list under the grid.

  function monthOf(iso) { return iso.slice(0, 7); }
  function addMonths(month, n) { const d = utc(`${month}-01`); d.setUTCMonth(d.getUTCMonth() + n); return d.toISOString().slice(0, 7); }
  function monthLabel(month) { const d = utc(`${month}-01`); return `${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`; }

  // Weeks of 7 cells, Monday first (null = a day of the month before / after);
  // each day: { iso, past, today, events (sorted as in the list) }.
  function monthGrid(month, today, events, keep, pinId) {
    const byDay = new Map();
    for (const e of events) {
      if (monthOf(e.date) !== month || e.date < today || (e.id !== pinId && !keep(e))) continue;
      if (!byDay.has(e.date)) byDay.set(e.date, []);
      byDay.get(e.date).push(e);
    }
    const first = `${month}-01`, cells = Array((utc(first).getUTCDay() + 6) % 7).fill(null);
    for (let d = first; monthOf(d) === month; d = addDays(d, 1)) {
      cells.push({ iso: d, past: d < today, today: d === today, events: sortDay(byDay.get(d) || [], d) });
    }
    while (cells.length % 7) cells.push(null);
    const weeks = [];
    for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
    return weeks;
  }
  // Under the grid: events that started before the month's first day still to come (today, for this
  // month) and still run then. For this month that's the same "Ongoing" list as in the list views.
  function monthOngoing(month, today, events, keep, pinId) {
    const first = `${month}-01`, start = first > today ? first : today;
    if (monthOf(start) !== month) return [];                   // a month that's over
    return sortDay(events.filter(e => e.date < start && e.end_date && e.end_date >= start
                                      && (e.id === pinId || keep(e))), ONGOING);
  }

  // ---------- saved events (☆), in this browser's localStorage only. Keyed by post link + date + start time,
  // which stay the same from one run to the next (the database id can change if the Actions cache is lost);
  // the time tells apart two events of one post on the same day.
  const SAVE_KEY = "lausanne-events:saved";
  function savedKey(e) { return `${e.post_url || "#" + e.id}|${e.date}|${e.start_time || ""}`; }
  const keyDate = k => (/\|(\d{4}-\d{2}-\d{2})\|[^|]*$/.exec(k) || [])[1];   // undefined: not a key of this shape
  // storage: window.localStorage (or a stand-in in the tests). Every access is in try/catch: private
  // browsing and blocked storage throw. ok = false: storage unusable, the page hides the ☆ buttons.
  function savedStore(storage) {
    let keys = new Set(), ok = false;
    function read() {
      let v = [];
      try { v = JSON.parse(storage.getItem(SAVE_KEY) || "[]"); } catch (err) { if (!(err instanceof SyntaxError)) return false; }
      keys = new Set(Array.isArray(v) ? v.filter(k => typeof k === "string") : []);
      return true;
    }
    function write() {
      try { storage.setItem(SAVE_KEY, JSON.stringify([...keys])); return true; } catch (_) { return false; }
    }
    try {
      storage.setItem(`${SAVE_KEY}:test`, "1");
      storage.removeItem(`${SAVE_KEY}:test`);
      ok = read();
    } catch (_) { ok = false; }
    return {
      get ok() { return ok; },
      has: e => keys.has(savedKey(e)),
      list: () => [...keys],
      add(list) { const n = keys.size; list.forEach(k => keys.add(k)); if (keys.size !== n && !write()) ok = false; },
      reload() { if (ok) ok = read(); },                       // another tab changed it
      toggle(e) {                                               // -> saved now?
        const k = savedKey(e), on = !keys.has(k);
        if (on) keys.add(k); else keys.delete(k);
        if (!write()) { if (on) keys.delete(k); else keys.add(k); ok = false; }
        return keys.has(k);
      },
      // Forget the saved events that are over. One missing from events.json is just not shown (it may come
      // back on the next run) and is forgotten once its date has passed (a key of another shape: at once).
      prune(events, today) {
        if (!ok) return;
        const live = new Map();
        for (const e of events) live.set(savedKey(e), live.get(savedKey(e)) || !!shownOn(e, today));
        const n = keys.size;
        for (const k of [...keys]) {
          if (live.has(k) ? !live.get(k) : !(keyDate(k) >= today)) keys.delete(k);
        }
        if (keys.size !== n) write();
      },
    };
  }

  // ---------- "Intéressé·e": the ☆ saves on this device AND counts, anonymously (functions/api/, Cloudflare
  // D1). The count shows next to the star ("★ 12") from COUNT_THRESHOLD on (config.js).
  function countLabel(n, threshold) { return n >= Math.max(1, threshold) ? String(n) : ""; }
  // "🔥 Populaire": the 3 events of the coming week (today + 6 days, as in the week view) with the most
  // interest, if at or above the threshold. Equal counts: the sooner one first. -> Set of event keys
  function popularKeys(events, counts, today, threshold, top = 3) {
    const last = addDays(today, 6), min = Math.max(1, threshold), n = e => (counts && counts[savedKey(e)]) || 0;
    const when = e => `${shownOn(e, today)} ${e.start_time || "99:99"}`;
    return new Set(events.filter(e => shownOn(e, today) && shownOn(e, today) <= last && n(e) >= min)
      .sort((a, b) => n(b) - n(a) || when(a).localeCompare(when(b)) || a.title.localeCompare(b.title))
      .slice(0, top).map(savedKey));
  }
  // This browser's random id (a UUID kept in localStorage): one count per device per event. null: no storage.
  const DEVICE_KEY = "lausanne-events:device";
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  function newUuid(c) {
    if (c.randomUUID) return c.randomUUID();
    const b = c.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;                  // version 4
    const h = [...b].map(x => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  }
  function deviceId(storage, c) {
    try {
      let id = storage.getItem(DEVICE_KEY);
      if (!UUID.test(id || "")) { id = newUuid(c || crypto); storage.setItem(DEVICE_KEY, id); }
      return storage.getItem(DEVICE_KEY) === id ? id : null;
    } catch (_) { return null; }
  }

  // ---------- in-app browsers (Instagram, Facebook, TikTok) keep their own storage, apart from the phone's
  // browser. The page's address carries the saves and the device id ("#adopt=..."), so "Open in browser"
  // hands both over: the saves stay and nothing is counted twice.
  function inAppName(ua) {
    ua = String(ua || "");
    return /Instagram/.test(ua) ? "Instagram" : /FBAN|FBAV|FB_IAB/.test(ua) ? "Facebook"
      : /musical_ly|trill_/.test(ua) ? "TikTok" : "";
  }
  function encodeAdopt(device, keys) {
    const bytes = new TextEncoder().encode(JSON.stringify({ d: device, s: keys }));
    return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function decodeAdopt(hash) {                       // "#adopt=..." -> { device, keys } or null
    const m = /^#adopt=([A-Za-z0-9_-]{10,20000})$/.exec(hash || "");
    if (!m) return null;
    try {
      const bin = atob(m[1].replace(/-/g, "+").replace(/_/g, "/"));
      const v = JSON.parse(new TextDecoder().decode(Uint8Array.from(bin, c => c.charCodeAt(0))));
      if (!v || !UUID.test(v.d || "") || !Array.isArray(v.s)) return null;
      return { device: v.d.toLowerCase(), keys: v.s.filter(k => typeof k === "string" && k.length < 600 && keyDate(k)).slice(0, 300) };
    } catch (_) { return null; }
  }
  // The phone's browser takes over the in-app browser's saves and device id. If it had another id with its own
  // saves, those are moved to the new id: -> [{ key, on, device }] to send, in order (null: storage unusable).
  function adopt(storage, incoming) {
    let old = null;
    try { old = storage.getItem(DEVICE_KEY); } catch (_) { /* blocked */ }
    const store = savedStore(storage);
    if (!store.ok) return null;
    const moves = [], theirs = new Set(incoming.keys);
    if (UUID.test(old || "") && old.toLowerCase() !== incoming.device) {
      for (const k of store.list()) {
        moves.push({ key: k, on: false, device: old });                        // take it back from the old id
        if (!theirs.has(k)) moves.push({ key: k, on: true, device: incoming.device });
      }
    }
    store.add(incoming.keys);
    try { storage.setItem(DEVICE_KEY, incoming.device); } catch (_) { return null; }
    return moves;
  }

  // The card shows the venue up to the first comma only when the rest looks like an address (has a digit):
  // "Padel One, Route de la Venoge 20" -> "Padel One", but "Unil, Synathlon" stays whole.
  function shortVenue(v) {
    const s = String(v || "").trim(), i = s.indexOf(",");
    if (i < 1 || !/\d/.test(s.slice(i + 1))) return s;
    const head = s.slice(0, i).trim();
    const open = head.lastIndexOf("(");                     // "Refuge (Chem. des Trois-Ponts 1" -> "Refuge"
    return open > 0 && head.indexOf(")", open) < 0 ? head.slice(0, open).trim() : head;
  }
  // EPFL / UNIL filter. An organizer whose campus is unknown ("") is shown under both.
  function campusMatch(campus, wanted) {
    const c = campus || "EPFL + UNIL";
    return [...wanted].some(w => c.includes(w));
  }
  function catOf(e) { return CATS[e.category] ? e.category : "other"; }
  // "Culture UNIL · UNIL" -> "Culture UNIL": the campus is left out when the name already says it.
  function orgLabel(o) {
    const name = o.name || o.handle || "", campus = o.campus || "";
    const said = campus && campus.split(" + ").every(c => new RegExp(`\\b${c}\\b`, "i").test(name));
    return campus && !said ? `${name} · ${campus}` : name;
  }
  // The organiser's round picture: docs/logos/<handle>.jpg when export.py found one, else a circle with
  // the club's initials, coloured from the handle (so a club always keeps the same colour).
  function initials(name, handle) {
    const words = String(name || handle || "").match(/[\p{L}\p{N}]+/gu) || [];
    const chars = words.length > 1 ? [Array.from(words[0])[0], Array.from(words[1])[0]]
                                   : Array.from(words[0] || "?").slice(0, 2);
    return chars.join("").toUpperCase();
  }
  function fnv1a(s) {                   // small stable hash of a text -> unsigned 32-bit number
    let h = 2166136261;
    for (const ch of String(s)) { h ^= ch.codePointAt(0); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function avatarHue(handle) {          // hash of the handle -> 0..359. Don't change: colours would move.
    return fnv1a(String(handle || "").toLowerCase()) % 360;
  }
  function initialsBadge(ini, hue) {
    return `<span class="avatar initials" style="--h:${Number(hue) || 0}" aria-hidden="true">${esc(ini)}</span>`;
  }
  function avatar(o) {
    const ini = initials(o.name, o.handle), hue = avatarHue(o.handle || o.name);
    if (!/^logos\/[a-z0-9._]+\.jpg$/.test(o.logo || "")) return initialsBadge(ini, hue);
    return `<img class="avatar" src="${o.logo}" alt="" width="32" height="32" loading="lazy" decoding="async" ` +
           `data-i="${esc(ini)}" data-h="${hue}">`;
  }
  function summaryText(n, free, view, monthName) {      // monthName: "in December" in the month grid
    const when = monthName ? `in ${monthName}` : VIEW_WORDS[view] || "";
    if (!n) return `No events ${when}`;
    return `${n} event${n === 1 ? "" : "s"} ${when}${free ? ` · ${free} free` : ""}`;
  }

  function ago(iso, now) {
    const s = ((now || Date.now()) - Date.parse(iso)) / 1000;
    if (!isFinite(s)) return "";
    const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
    if (s < 90) return "just now";
    if (s < 3600) return rtf.format(-Math.round(s / 60), "minute");
    if (s < 86400) return rtf.format(-Math.round(s / 3600), "hour");
    return rtf.format(-Math.round(s / 86400), "day");
  }

  // ---------- calendar file (.ics)

  const VTIMEZONE = ["BEGIN:VTIMEZONE", "TZID:Europe/Zurich",
    "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200", "TZNAME:CEST", "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
    "BEGIN:STANDARD", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100", "TZNAME:CET", "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD", "END:VTIMEZONE"];

  function icsEscape(s) {
    return String(s).replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");
  }
  function icsFold(line) {           // lines longer than 75 bytes are continued on the next line
    const enc = new TextEncoder();
    let out = "", bytes = 0;
    for (const ch of line) {
      const b = enc.encode(ch).length;
      if (bytes + b > 75) { out += "\r\n "; bytes = 1; }
      out += ch; bytes += b;
    }
    return out;
  }
  const compact = iso => iso.replace(/-/g, "");
  const two = n => String(n).padStart(2, "0");
  function icsEvent(e, stamp) {
    let when;
    if (e.start_time) {               // known time: 2 hours, Lausanne time
      const [h, m] = e.start_time.split(":").map(Number);
      const end = h * 60 + m + 120;
      const endDay = addDays(e.date, Math.floor(end / 1440));
      when = [`DTSTART;TZID=${TZ}:${compact(e.date)}T${two(h)}${two(m)}00`,
              `DTEND;TZID=${TZ}:${compact(endDay)}T${two(Math.floor(end % 1440 / 60))}${two(end % 60)}00`];
    } else {                          // no time: all day (until end_date for multi-day events)
      const lastDay = e.end_date && e.end_date > e.date ? e.end_date : e.date;
      when = [`DTSTART;VALUE=DATE:${compact(e.date)}`, `DTEND;VALUE=DATE:${compact(addDays(lastDay, 1))}`];
    }
    const desc = [e.summary, e.price && `Price: ${e.price}`, e.organizer.name && `By ${e.organizer.name}`,
                  `Check the original post before going: ${e.post_url}`].filter(Boolean).join("\n");
    // UID from the post link + date + time (+ title, for several events of one post): the same event
    // keeps its UID from one run to the next, so importing it again updates it instead of doubling it.
    // (Same string as before the saved key had the time in it, so UIDs didn't change.)
    const uid = fnv1a(`${savedKey(e)}|${e.title}`).toString(36);
    return ["BEGIN:VEVENT", `UID:event-${uid}-${compact(e.date)}@lausanne-events`,
      `DTSTAMP:${stamp}`, ...when, `SUMMARY:${icsEscape(e.title)}`, e.venue && `LOCATION:${icsEscape(e.venue)}`,
      `DESCRIPTION:${icsEscape(desc)}`, /^https:\/\//.test(e.post_url || "") && `URL:${e.post_url}`, "END:VEVENT"];
  }
  // One calendar file for one or several events (the Lausanne time zone defined once).
  function icsCalendar(evs, now) {
    const stamp = (now || new Date()).toISOString().replace(/[-:]/g, "").replace(/\.\d+/, "");
    return ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//lausanne-events//EN", "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH", ...VTIMEZONE, ...evs.flatMap(e => icsEvent(e, stamp)), "END:VCALENDAR"]
      .filter(Boolean).map(icsFold).join("\r\n") + "\r\n";
  }
  function icsText(e, now) { return icsCalendar([e], now); }

  // ---------- small helpers

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }
  function safeUrl(u, allowMail) {
    u = String(u || "");
    return /^https?:\/\//i.test(u) || (allowMail && /^mailto:/i.test(u)) ? esc(u) : "#";
  }
  function norm(s) { return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

  // Exposed for testing with Node (selftest_site.js); the page itself doesn't use it.
  const logic = { zurichToday, addDays, dayLabel, shownOn, isQuiet, groupEvents, monthGrid, monthOngoing, addMonths,
                  monthLabel, savedKey, savedStore, shortVenue, campusMatch, catOf, orgLabel, initials, avatarHue, avatar,
                  summaryText, ago, icsText, icsCalendar, esc, safeUrl, norm, countLabel, popularKeys, deviceId, SITE,
                  zurichClock, isEvening, tonight, inAppName, encodeAdopt, decodeAdopt, adopt };
  if (typeof module !== "undefined" && module.exports) { module.exports = logic; return; }

  // ---------- the page

  const $ = id => document.getElementById(id);
  const list = $("list"), filtersEl = $("filters"), qEl = $("q"), clearEl = $("clear");
  const typeBtn = $("type-btn"), menuEl = $("type-menu"), searchBtn = $("search-btn");
  // month: the month shown in the grid ("YYYY-MM"); day: the day picked in it (its events under the grid)
  const state = { view: "week", free: false, campus: new Set(), cats: new Set(), q: "", open: new Set(), pin: null,
                  month: null, day: null };
  let events = [], byId = new Map(), today = zurichToday(), lastMonth = monthOf(today);
  let storage = null;
  try { storage = window.localStorage; } catch (_) { /* blocked: no saving */ }
  const saved = savedStore(storage);
  const savedEvents = () => (saved.ok ? events.filter(e => saved.has(e) && shownOn(e, today)) : []);
  let counts = null, countsAt = 0;          // {event key: n} from /api/counts; null: not (yet) available, none shown
  const threshold = () => (Number.isFinite(+SITE.COUNT_THRESHOLD) ? Math.max(1, +SITE.COUNT_THRESHOLD) : 5);
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const smooth = () => (reduced() ? "auto" : "smooth");
  const UA = navigator.userAgent, IN_APP = inAppName(UA), ANDROID = /Android/i.test(UA);
  const IOS = /iPhone|iPad|iPod/.test(UA) || (/Macintosh/.test(UA) && navigator.maxTouchPoints > 1);
  // iPhone haptic: a label over the star with a hidden native switch in it; the user's own tap toggles the
  // switch, which makes iOS (17.4+) tick. IOS_HAPTIC_OVERLAY: false in config.js turns it off.
  const HAPTIC = IOS && SITE.IOS_HAPTIC_OVERLAY !== false
    ? `<label class="haptic" aria-hidden="true"><input type="checkbox" switch tabindex="-1"></label>` : "";
  const TONIGHT = "tonight";
  const KEYS = { hinted: "lausanne-events:hinted", inAppClosed: "lausanne-events:in-app-closed" };

  const filtersOn = () => state.free || state.campus.size > 0 || state.cats.size > 0 || state.q !== "";

  function keep(e) {
    if (state.free && e.is_free !== true) return false;
    if (state.campus.size && !campusMatch(e.organizer.campus, state.campus)) return false;
    if (state.cats.size && !state.cats.has(catOf(e))) return false;
    if (state.q && !state.q.split(/\s+/).every(w => e._hay.includes(w))) return false;
    return true;
  }

  function dayHeading(d, later) {
    if (d === ONGOING) return `Ongoing <span class="sub">· ${later ? "started earlier, still running" : "running now"}</span>`;
    if (d === TONIGHT) return `<span class="hot">Ce soir</span> <span class="sub">· tonight, until 05:00</span>`;
    const dt = utc(d), date = `<span class="sub">${DAYS[dt.getUTCDay()]} ${dt.getUTCDate()} ${MONTHS[dt.getUTCMonth()]}</span>`;
    if (d === today) return `<span class="hot">Today</span> ${date}`;
    if (d === addDays(today, 1)) return `Tomorrow ${date}`;
    return `${DAYS[dt.getUTCDay()]} <span class="sub">${dt.getUTCDate()} ${MONTHS[dt.getUTCMonth()]}</span>`;
  }

  function igLink(o) {
    return `<a href="${safeUrl(o.instagram)}" target="_blank" rel="noopener">${esc(o.name)}</a>`;
  }

  function card(e, day) {
    const open = state.open.has(e.id), quiet = isQuiet(e, day), c = catOf(e), [, catLabel, emoji] = CATS[c];
    const ongoing = day === ONGOING;
    const time = ongoing ? `<div class="ev-time word">Until<br>${dayMonth(e.end_date)}</div>`
      : e.start_time ? `<div class="ev-time">${esc(e.start_time)}</div>`
      : `<div class="ev-time word">All day</div>`;

    const tags = [`<span class="cat">${emoji} ${catLabel}</span>`];
    if (e.open_to === "students") tags.push(`<span class="tag">Students only</span>`);
    if (e.open_to === "members") tags.push(`<span class="tag">Members only</span>`);
    if (e.end_date && !ongoing) tags.push(`<span class="tag">until ${dayMonth(e.end_date)}</span>`);
    if (e.unconfirmed) {
      tags.push(`<span class="tag warn" title="${esc(e.unconfirmed_reason || "some details may be wrong")}">Unconfirmed</span>`);
    }
    // top-right corner: ☆ / ★ and the count; the 🔥 tab sits on the card's top edge. Both are positioned
    // out of the flow, so nothing moves when the counts arrive.
    const k = savedKey(e), on = saved.has(e);
    const star = saved.ok ? `<span class="fav-wrap"><button type="button" class="fav" data-act="save" aria-pressed="${on}" ` +
      `aria-label="Intéressé·e" title="Intéressé·e"><span class="star" aria-hidden="true">${on ? "★" : "☆"}</span>` +
      `<span class="fav-n">${countLabel((counts && counts[k]) || 0, threshold())}</span></button>${on ? "" : HAPTIC}</span>` : "";
    const pop = `<span class="pop"${popular.has(k) ? "" : " hidden"}>🔥 Populaire</span>`;

    const venue = shortVenue(e.venue);
    const where = [venue && `<span class="v">📍 ${esc(venue)}</span>`,
                   e.is_free ? `<span class="pill-free">Free</span>` : e.price && `<span class="v price">${esc(e.price)}</span>`]
      .filter(Boolean).join(`<span class="dot" aria-hidden="true">·</span>`);
    const org = e.organizer;

    const facts = [];
    if (e.venue && e.venue !== venue) facts.push(`<li><span aria-hidden="true">📍</span> ${esc(e.venue)}</li>`);
    if (e.price && !e.is_free) facts.push(`<li><span aria-hidden="true">🎟️</span> ${esc(e.price)}</li>`);
    if (e.end_date) facts.push(`<li><span aria-hidden="true">🗓️</span> ${shortLabel(e.date)} – ${shortLabel(e.end_date)}</li>`);
    const also = e.also_posted_by.length ? ` · also posted by ${e.also_posted_by.map(igLink).join(", ")}` : "";

    return `<article class="ev cat-${c}${quiet ? " quiet" : ""}${open ? " open" : ""}" id="event-${e.id}" data-id="${e.id}">
  ${pop}${star}
  <div class="ev-main">
    ${time}
    <div class="ev-body">
      <div class="ev-tags">${tags.join("")}</div>
      <h3 class="ev-title"><button type="button" class="ev-toggle" aria-expanded="${open}" aria-controls="d-${e.id}"><span>${esc(e.title)}</span></button></h3>
      ${where ? `<p class="ev-where">${where}</p>` : ""}
      <p class="ev-org">${avatar(org)}<span>${esc(orgLabel(org))}</span></p>
    </div>
  </div>
  <div class="ev-details" id="d-${e.id}"${open ? "" : " hidden"}>
    ${e.summary ? `<p class="ev-summary">${esc(e.summary)}</p>` : ""}
    ${facts.length ? `<ul class="facts">${facts.join("")}</ul>` : ""}
    ${e.unconfirmed ? `<p class="warn-text">Unconfirmed${e.unconfirmed_reason ? ` (${esc(e.unconfirmed_reason)})` : ""}: check the original post.</p>` : ""}
    <p class="by">By ${igLink(org)} on Instagram${also}</p>
    <div class="actions">
      <a class="btn primary" href="${safeUrl(e.post_url)}" target="_blank" rel="noopener">See the original post</a>
      <button type="button" class="btn" data-act="ics">Add to calendar</button>
      <button type="button" class="btn" data-act="share">Share</button>
    </div>
  </div>
</article>`;
  }

  function groupsHtml(groups, later) {
    return groups.map(([d, evs]) =>
      `<section class="day-group"><h2 class="day">${dayHeading(d, later)}</h2>\n${evs.map(e => card(e, d)).join("\n")}</section>`
    ).join("\n");
  }

  // One day of the month grid. Phones: coloured dots (one per category) + the count; wide screens: up to 3
  // titles + "+N more". The day's button covers the whole cell; the titles sit on top of it.
  function dayCell(c) {
    const n = c.events.length, num = Number(c.iso.slice(8)), sel = c.iso === state.day;
    const cls = ["cd", c.past && "past", c.today && "today", sel && "sel"].filter(Boolean).join(" ");
    if (c.past) return `<li class="${cls}"><span class="cd-num">${num}</span></li>`;
    const label = `${dayLabel(c.iso)}${c.today ? ", today" : ""}: ${n ? `${n} event${n === 1 ? "" : "s"}` : "no events"}`;
    const dots = [...new Set(c.events.map(catOf))].slice(0, 3).map(k => `<i class="cat-${k}"></i>`).join("");
    const titles = c.events.slice(0, 3).map(e =>
      `<button type="button" class="cd-ev cat-${catOf(e)}" data-open="${e.id}" title="${esc([e.start_time, e.title].filter(Boolean).join(" · "))}">${esc(e.title)}</button>`)
      .join("") + (n > 3 ? `<button type="button" class="cd-more" data-day="${c.iso}">+${n - 3} more</button>` : "");
    return `<li class="${cls}"><button type="button" class="cd-hit" data-day="${c.iso}" aria-pressed="${sel}" aria-label="${label}"></button>` +
      `<span class="cd-num" aria-hidden="true">${num}</span>` +
      (n ? `<span class="cd-dots" aria-hidden="true">${dots}<b>${n}</b></span><span class="cd-titles">${titles}</span>` : "") + `</li>`;
  }

  // -> [html, events shown, summary words]
  function monthView() {
    const m = state.month, weeks = monthGrid(m, today, events, keep, state.pin);
    const ongoing = monthOngoing(m, today, events, keep, state.pin);
    const days = weeks.flat().filter(Boolean), pick = days.find(c => c.iso === state.day && !c.past);
    const nav = (n, label, ok) => `<button type="button" class="cal-nav" data-month="${n}" aria-label="${label}"${ok ? "" : " disabled"}>${n < 0 ? "‹" : "›"}</button>`;
    const grid = `<section class="cal" aria-label="${monthLabel(m)}">
  <div class="cal-head">${nav(-1, "Previous month", m > monthOf(today))}<h2 class="cal-title">${monthLabel(m)}</h2>${nav(1, "Next month", m < lastMonth)}</div>
  <ol class="cal-wd" aria-hidden="true">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d => `<li>${d}</li>`).join("")}</ol>
  <ol class="cal-grid">${weeks.flat().map(c => (c ? dayCell(c) : `<li class="cd out" aria-hidden="true"></li>`)).join("")}</ol>
</section>`;
    const panel = !pick ? `<p class="state small" id="cal-day">Pick a day to see its events.</p>`
      : `<section class="day-group" id="cal-day"><h2 class="day">${dayHeading(pick.iso)}</h2>\n` +
        (pick.events.length ? pick.events.map(e => card(e, pick.iso)).join("\n")
          : `<p class="state small">Nothing on this day${filtersOn() ? " with these filters" : ""}.</p>`) + `</section>`;
    const html = grid + panel + (ongoing.length ? groupsHtml([[ONGOING, ongoing]], m > monthOf(today)) : "");
    return [html, days.flatMap(c => c.events).concat(ongoing), MONTHS[Number(m.slice(5)) - 1]];
  }

  function savedView() {
    const evs = savedEvents();
    const head = `<div class="saved-head"><p class="saved-note">Saved on this device (and counted anonymously).</p>` +
      (evs.length ? `<button type="button" class="btn primary" data-act="ics-all">Add all to my calendar</button>` : "") + `</div>`;
    return head + (evs.length ? groupsHtml(groupEvents(evs, today, 36500, () => true))
      : `<p class="state">Nothing saved yet. Tap ☆ on an event to keep it here.</p>`);
  }

  function updateSavedTab() {
    const n = savedEvents().length;
    $("saved-tab").hidden = !saved.ok;
    $("saved-n").textContent = n ? ` (${n})` : "";
  }

  let popular = new Set();                 // keys of the "🔥 Populaire" events
  function render() {
    popular = popularKeys(events, counts, today, threshold());
    if (state.view === "saved" && !saved.ok) setView("week");
    if (state.view === "month") {                   // keep the grid between this month and the last with events
      if (!state.month || state.month < monthOf(today)) state.month = monthOf(today);
      if (state.month > lastMonth) state.month = lastMonth;
    }
    updateSavedTab();
    const onSaved = state.view === "saved";
    filtersEl.hidden = onSaved;
    clearEl.hidden = onSaved || !filtersOn();
    if (onSaved) {
      const n = savedEvents().length;
      $("summary").textContent = n ? `${n} saved event${n === 1 ? "" : "s"}` : "No saved events";
      list.innerHTML = savedView();
    } else {
      let html, shown, monthName, evening = false;
      if (state.view === "month") {
        [html, shown, monthName] = monthView();
      } else {
        // Today after 17:00: "Ce soir" (unless a shared link points at an earlier event of the day)
        const night = state.view === "today" && isEvening() ? tonight(events).filter(e => keep(e) || e.id === state.pin) : null;
        evening = !!night && (!state.pin || night.some(e => e.id === state.pin));
        const groups = evening ? (night.length ? [[TONIGHT, night]] : [])
          : groupEvents(events, today, VIEWS[state.view], keep, state.pin);
        shown = groups.flatMap(g => g[1]);
        html = groups.length ? groupsHtml(groups) : evening
          ? `<p class="state">Nothing more tonight. <button type="button" class="clear" data-goto="week">See this week</button></p>`
          : `<p class="state">Nothing here yet — try another filter.</p>`;
      }
      $("summary").textContent = summaryText(shown.length, shown.filter(e => e.is_free === true).length,
                                             evening ? TONIGHT : state.view, monthName);
      list.innerHTML = html;
    }

    document.querySelectorAll("[data-chip]").forEach(b => {
      const [kind, val] = b.dataset.chip.split(":");
      b.setAttribute("aria-pressed", kind === "free" ? state.free : state.campus.has(val));
    });
    const n = state.cats.size;
    $("type-label").textContent = n === 0 ? "Type" : n === 1 ? CATS[[...state.cats][0]][0] : `${n} types`;
    typeBtn.classList.toggle("on", n > 0);
    searchBtn.classList.toggle("on", state.q !== "");
    menuEl.querySelectorAll("[data-cat]").forEach(b => b.setAttribute("aria-pressed", state.cats.has(b.dataset.cat)));
  }

  function buildTypeMenu() {
    const present = new Set(events.filter(e => shownOn(e, today)).map(catOf));
    $("type-options").innerHTML = Object.keys(CATS).filter(k => present.has(k)).map(k =>
      `<button type="button" class="opt cat-${k}" data-cat="${k}" aria-pressed="false">` +
      `<span aria-hidden="true">${CATS[k][2]}</span> ${CATS[k][0]}</button>`).join("");
  }

  function setMenu(open) {
    menuEl.hidden = !open;
    typeBtn.setAttribute("aria-expanded", open);
  }
  function openSearch() {
    setMenu(false);
    filtersEl.classList.add("searching");
    searchBtn.setAttribute("aria-expanded", true);
    qEl.focus();
  }
  function closeSearch(refocus) {
    filtersEl.classList.remove("searching");
    searchBtn.setAttribute("aria-expanded", false);
    if (qEl.value) { qEl.value = ""; state.q = ""; render(); }
    if (refocus) searchBtn.focus();
  }

  function toggle(art) {
    const id = Number(art.dataset.id), open = !state.open.has(id);
    open ? state.open.add(id) : state.open.delete(id);
    art.classList.toggle("open", open);
    art.querySelector(".ev-details").hidden = !open;
    art.querySelector(".ev-toggle").setAttribute("aria-expanded", open);
  }

  function setView(v, fromUser) {
    state.view = ALL_VIEWS.includes(v) && (v !== "saved" || saved.ok) ? v : "week";
    if (state.view === "month" && (fromUser || !state.month)) { state.month = monthOf(today); state.day = today; }
    if (state.view === "saved") setMenu(false);
    document.querySelectorAll("[data-view]").forEach(b => b.setAttribute("aria-pressed", b.dataset.view === state.view));
    if (fromUser) {
      state.pin = null;
      const url = new URL(location.href);
      url.searchParams.set("view", state.view);
      url.hash = "";
      history.replaceState(null, "", url);
      syncAdoptHash();                                    // in-app browsers: keep the saves in the address
    }
  }

  // Today / This week / Month / Saved, with a short cross-fade where the browser has View Transitions.
  function switchView(v) {
    const go = () => {
      setView(v, true);
      render();
      const top = document.querySelector(".top").offsetHeight;   // where the bar sits before it sticks
      if (window.scrollY > top) window.scrollTo({ top });
    };
    if (document.startViewTransition && !reduced()) document.startViewTransition(go);
    else go();
  }

  function downloadIcs(evs, name) {
    const url = URL.createObjectURL(new Blob([icsCalendar(evs)], { type: "text/calendar;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = (norm(name).replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50) || "event") + ".ics";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  // A short message at the bottom (one at a time), with an optional button. role=status: read out politely.
  function toast(text, actionLabel, onAction, ms = 3500) {
    let box = $("toast");
    if (!box) {
      box = document.createElement("div");
      box.id = "toast";
      box.setAttribute("role", "status");
      document.body.appendChild(box);
    }
    box.innerHTML = `<span></span>${actionLabel ? `<button type="button">${esc(actionLabel)}</button>` : ""}`;
    box.firstChild.textContent = text;
    const hide = () => box.classList.remove("show");
    if (actionLabel) box.querySelector("button").onclick = () => { hide(); onAction(); };
    box.classList.add("show");
    clearTimeout(box._t);
    box._t = setTimeout(hide, ms);
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* older or in-app browsers */ }
    const t = document.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(t);
    t.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { /* not allowed */ }
    t.remove();
    return ok;
  }

  // The phone's share sheet when there is one (not in Android in-app browsers), else copy the link.
  async function share(e) {
    const url = `${location.origin}${location.pathname}#event-${e.id}`;
    const text = [e.title, shortLabel(e.date) + (e.start_time ? ` ${e.start_time}` : ""), e.venue].filter(Boolean).join(" · ");
    if (navigator.share) {
      try { await navigator.share({ title: e.title, text, url }); return; }
      catch (err) { if (err && err.name === "AbortError") return; }       // closed by the user; else copy instead
    }
    if (await copyText(url)) toast("Lien copié · Link copied");
    else window.prompt("Copy this link:", url);
  }

  // Open an event's card and bring it into view.
  function showCard(id) {
    state.open.add(id);
    render();
    const art = $(`event-${id}`);
    if (art) {
      art.scrollIntoView({ block: "start" });
      art.classList.add("flash");
      setTimeout(() => art.classList.remove("flash"), 2500);
    }
  }

  // A shared link (…#event-42): show that event, open, even if it's outside the chosen range.
  function openFromHash() {
    const m = location.hash.match(/^#event-(\d+)$/);
    const e = m && byId.get(Number(m[1]));
    const d = e && shownOn(e, today);
    if (!d) return;
    const fits = v => VIEWS[v] && d <= addDays(today, VIEWS[v] - 1);
    if (!fits(state.view) && state.view !== "month" && !(state.view === "saved" && saved.has(e))) {
      setView(fits("week") ? "week" : "month");
    }
    if (state.view === "month") { state.month = monthOf(d); state.day = d; }
    state.pin = e.id;
    showCard(e.id);
  }

  // Month grid: a day picked (its events go under the grid), or the month changed.
  function pickDay(iso) {
    state.day = iso;
    render();
    const hit = list.querySelector(`.cd-hit[data-day="${iso}"]`);
    if (hit) hit.focus({ preventScroll: true });
    const panel = $("cal-day");                         // low on the screen (phones): bring the day's events up
    if (panel && panel.getBoundingClientRect().top > innerHeight / 2) panel.scrollIntoView({ block: "start", behavior: smooth() });
  }
  function shiftMonth(n) {
    state.month = addMonths(state.month, n);
    state.day = state.month === monthOf(today) ? today : null;
    render();
    const btn = list.querySelector(`.cal-nav[data-month="${n}"]:not([disabled])`) || list.querySelector(".cal-nav:not([disabled])");
    if (btn) btn.focus({ preventScroll: true });
  }

  // Counts and "🔥 Populaire" on the cards already shown (no re-render: scroll and open cards stay as they are).
  // roll: the key whose number rolls up or down (the one just tapped).
  function paintCounts(roll) {
    popular = popularKeys(events, counts, today, threshold());
    list.querySelectorAll(".ev").forEach(art => {
      const e = byId.get(Number(art.dataset.id)), n = art.querySelector(".fav-n"), pop = art.querySelector(".pop");
      if (!e) return;
      const k = savedKey(e), text = countLabel((counts && counts[k]) || 0, threshold());
      if (n && n.textContent !== text) {
        const up = Number(text || 0) > Number(n.textContent || 0);
        n.textContent = text;
        if (k === roll && text && !reduced()) {
          n.animate([{ transform: `translateY(${up ? 70 : -70}%)`, opacity: 0 }, { transform: "none", opacity: 1 }],
                    { duration: 260, easing: "cubic-bezier(.2,.8,.3,1)" });
        }
      }
      if (pop) pop.hidden = !popular.has(k);
    });
  }

  // ---------- the tap on ☆: everything on screen at once, the network after (it only corrects the count)
  function popStar(btn, on) {
    if (reduced()) return;                                // reduced motion: the colour change only
    btn.querySelector(".star").animate(on
      ? [{ transform: "scale(1)" }, { transform: "scale(1.35) rotate(-8deg)", offset: 0.3 },
         { transform: "scale(.9) rotate(4deg)", offset: 0.55 }, { transform: "scale(1.06)", offset: 0.75 },
         { transform: "scale(1)" }]
      : [{ transform: "scale(1)" }, { transform: "scale(.85)", offset: 0.4 }, { transform: "scale(1)" }],
      { duration: on ? 420 : 200, easing: "cubic-bezier(.2,.8,.3,1)" });
  }
  function burst(star) {                                  // 8 dots in the site's warm colours, on save only
    if (reduced()) return;
    for (let i = 0; i < 8; i++) {
      const d = document.createElement("i");
      d.className = `spark b${i % 4}`;
      star.appendChild(d);
      const a = (i / 8) * 2 * Math.PI + Math.random() * 0.35, r = 16 + Math.random() * 10;
      d.animate([{ transform: "translate(0,0) scale(1)", opacity: 1 },
                 { transform: `translate(${(Math.cos(a) * r).toFixed(1)}px,${(Math.sin(a) * r).toFixed(1)}px) scale(.3)`, opacity: 0 }],
                { duration: 480, easing: "cubic-bezier(.15,.7,.3,1)" }).onfinish = () => d.remove();
    }
  }
  function setStar(btn, on) {
    btn.setAttribute("aria-pressed", on);
    btn.querySelector(".star").textContent = on ? "★" : "☆";
    // iPhone: the ticking overlay only on ☆ (a tick on save, none on undo). Changed a bit later, so the tap
    // that is ticking right now isn't cut short.
    if (HAPTIC) setTimeout(() => {
      const wrap = btn.parentElement, label = wrap && wrap.querySelector(".haptic");
      if (on && label) label.remove();
      else if (!on && !label && wrap) wrap.insertAdjacentHTML("beforeend", HAPTIC);
    }, 150);
  }

  // In an in-app browser the address carries the saves ("#adopt=..."), so "Open in browser" takes them along.
  function syncAdoptHash() {
    if (!IN_APP || !saved.ok) return;
    const keys = saved.list(), device = deviceId(storage), url = new URL(location.href);
    if (!keys.length && !/^#adopt=/.test(url.hash)) return;
    url.hash = keys.length && device ? `adopt=${encodeAdopt(device, keys)}` : "";
    history.replaceState(null, "", url);
  }
  function inAppBanner() {
    if (!IN_APP || $("in-app") || !saved.list().length) return;
    try { if (storage.getItem(KEYS.inAppClosed)) return; } catch (_) { return; }
    const box = document.createElement("aside");
    box.id = "in-app";
    box.className = "in-app";
    box.setAttribute("aria-label", "Ouvrir dans le navigateur");
    box.innerHTML = `<p><strong>${IN_APP} garde tes events à part.</strong> Ouvre Le Plan dans ton navigateur pour les retrouver.</p>` +
      `<p class="how">${ANDROID ? "⋮" : "⋯"} → Ouvrir dans le navigateur</p>` +
      (ANDROID ? `<a class="btn primary" id="to-chrome" href="#">Ouvrir dans Chrome</a>` : "") +
      `<button type="button" class="x" aria-label="Fermer">×</button>`;
    document.body.appendChild(box);
    document.body.style.setProperty("--in-app-h", `${box.offsetHeight}px`);
    document.body.classList.add("has-in-app");
    box.querySelector(".x").onclick = () => {
      box.remove();
      document.body.classList.remove("has-in-app");
      try { storage.setItem(KEYS.inAppClosed, "1"); } catch (_) { /* fine */ }
    };
    const chrome = $("to-chrome");                         // Android: straight to Chrome, with the saves
    if (chrome) chrome.onclick = () => {
      syncAdoptHash();
      const target = `${location.host}${location.pathname}${location.hash}`;
      chrome.href = `intent://${target}#Intent;scheme=https;package=com.android.chrome;` +
        `S.browser_fallback_url=${encodeURIComponent(`https://${target}`)};end`;
    };
  }
  function firstSaveToast() {
    try {
      if (storage.getItem(KEYS.hinted)) return;
      storage.setItem(KEYS.hinted, "1");
    } catch (_) { return; }
    toast("★ Ajouté à tes events", "Voir", () => { setView("saved", true); render(); window.scrollTo({ top: 0 }); });
  }
  async function loadCounts() {
    try {
      const r = await fetch("api/counts");
      const data = r.ok && /json/.test(r.headers.get("content-type") || "") ? await r.json() : null;
      if (data && data.counts && typeof data.counts === "object") { counts = data.counts; countsAt = Date.now(); paintCounts(); }
    } catch (_) { /* API down or not set up: saving works, counts just aren't shown */ }
  }
  async function postInterest(key, on, device) {         // -> the event's count, or null
    try {
      const r = await fetch("api/interest", { method: "POST", headers: { "content-type": "application/json" },
                                              body: JSON.stringify({ event_key: key, on, device }) });
      const data = r.ok ? await r.json() : null;
      return data && Number.isInteger(data.count) ? data.count : null;
    } catch (_) { return null; }                          // offline: saved on this device anyway
  }
  async function sendInterest(e, on) {
    const device = storage && deviceId(storage), k = savedKey(e);
    if (!device) return;
    const n = await postInterest(k, on, device);
    if (counts && n !== null && n !== counts[k]) { counts[k] = n; paintCounts(); }
  }

  function toggleSaved(e, btn) {
    const on = saved.toggle(e), k = savedKey(e);
    if (!saved.ok) { render(); return; }                  // storage failed: no stars any more
    const tapped = !navigator.userActivation || navigator.userActivation.isActive;   // a real tap (vibrate needs one)
    if (on && tapped && typeof navigator.vibrate === "function") {   // Android: one short tick on save, none on undo
      try { navigator.vibrate(12); } catch (_) { /* not allowed */ }
    }
    if (counts) counts[k] = Math.max(0, (counts[k] || 0) + (on ? 1 : -1));   // at once; the server corrects it
    if (state.view === "saved") render();                 // the card leaves (or stays in) the list
    else {
      setStar(btn, on);
      popStar(btn, on);
      if (on) burst(btn.querySelector(".star"));
      paintCounts(k);
    }
    updateSavedTab();
    sendInterest(e, on);
    syncAdoptHash();
    if (on) { firstSaveToast(); inAppBanner(); }
  }

  function wire() {
    document.querySelectorAll("[data-view]").forEach(b => b.addEventListener("click", () => switchView(b.dataset.view)));
    document.querySelectorAll("[data-chip]").forEach(b => b.addEventListener("click", () => {
      state.pin = null;
      const [kind, val] = b.dataset.chip.split(":");
      if (kind === "free") state.free = !state.free;
      else state.campus.has(val) ? state.campus.delete(val) : state.campus.add(val);
      render();
    }));
    typeBtn.addEventListener("click", () => setMenu(menuEl.hidden));
    $("type-options").addEventListener("click", ev => {
      const b = ev.target.closest("[data-cat]");
      if (!b) return;
      state.pin = null;
      state.cats.has(b.dataset.cat) ? state.cats.delete(b.dataset.cat) : state.cats.add(b.dataset.cat);
      render();
    });
    $("type-clear").addEventListener("click", () => { state.cats.clear(); render(); });
    $("type-done").addEventListener("click", () => { setMenu(false); typeBtn.focus(); });
    document.addEventListener("click", ev => {          // tap outside the menu closes it
      if (!menuEl.hidden && !ev.target.closest("#type-menu, #type-btn")) setMenu(false);
    });
    document.addEventListener("keydown", ev => {
      if (ev.key !== "Escape") return;
      if (!menuEl.hidden) { setMenu(false); typeBtn.focus(); }
      else if (filtersEl.classList.contains("searching")) closeSearch(true);
    });

    searchBtn.addEventListener("click", openSearch);
    $("search-close").addEventListener("click", () => closeSearch(true));
    qEl.addEventListener("input", () => { state.pin = null; state.q = norm(qEl.value.trim()); render(); });
    qEl.addEventListener("keydown", ev => { if (ev.key === "Enter") qEl.blur(); });
    qEl.addEventListener("blur", () => setTimeout(() => {      // tapped away with nothing typed: fold back
      if (!qEl.value && document.activeElement !== qEl) closeSearch(false);
    }, 200));

    clearEl.addEventListener("click", () => {
      state.free = false; state.campus.clear(); state.cats.clear(); state.pin = null;
      closeSearch(false);
      render();
    });
    list.addEventListener("click", ev => {
      const t = ev.target, nav = t.closest("[data-month]"), title = t.closest("[data-open]"), day = t.closest("[data-day]");
      if (nav) return shiftMonth(Number(nav.dataset.month));
      if (title) { state.day = byId.get(Number(title.dataset.open)).date; return showCard(Number(title.dataset.open)); }
      if (day) return pickDay(day.dataset.day);
      if (t.closest('[data-act="ics-all"]')) return downloadIcs(savedEvents(), "saved-events");
      const go = t.closest("[data-goto]");
      if (go) return switchView(go.dataset.goto);
      const art = t.closest(".ev");
      if (!art) return;
      const e = byId.get(Number(art.dataset.id));
      if (t.closest(".fav-wrap")) {                       // the star never opens the card
        if (t.tagName === "INPUT") return;                // iPhone overlay: the label's own click on its switch
        return toggleSaved(e, art.querySelector(".fav"));
      }
      const act = t.closest("[data-act]");
      if (act) {
        if (act.dataset.act === "ics") downloadIcs([e], e.title);
        else share(e);
        return;
      }
      if (t.closest("a") || t.closest(".ev-details")) return;
      toggle(art);
    });
    list.addEventListener("error", ev => {               // a picture that won't load: the initials instead
      const img = ev.target;
      if (img.tagName === "IMG" && img.classList.contains("avatar")) img.outerHTML = initialsBadge(img.dataset.i, img.dataset.h);
    }, true);
    window.addEventListener("hashchange", openFromHash);
    document.addEventListener("visibilitychange", () => {   // back to the page: fresh counts; past midnight: new day
      if (document.hidden) return;
      if (zurichToday() !== today) { today = zurichToday(); saved.prune(events, today); render(); }
      if (counts && Date.now() - countsAt > 60000) loadCounts();
    });
    window.addEventListener("storage", ev => {             // saved in another tab
      if (ev.key === SAVE_KEY || ev.key === null) { saved.reload(); render(); }
    });
  }

  async function load() {
    list.innerHTML = `<p class="state">Loading events…</p>`;
    let data;
    try {
      const r = await fetch("events.json", { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      data = await r.json();
    } catch (err) {
      list.innerHTML = `<div class="state"><p>Couldn't load the events right now.</p>` +
                       `<p><button type="button" class="btn" id="retry">Try again</button></p></div>`;
      $("retry").addEventListener("click", load);
      return;
    }
    events = (data.events || []).filter(e => e && e.date && e.title).map(e => {
      e.organizer = e.organizer || {};
      e.also_posted_by = e.also_posted_by || [];
      e._hay = norm([e.title, e.venue, e.organizer.name, e.organizer.handle].join(" "));
      return e;
    });
    byId = new Map(events.map(e => [e.id, e]));
    lastMonth = events.reduce((m, e) => (monthOf(e.date) > m ? monthOf(e.date) : m), monthOf(today));
    saved.prune(events, today);                      // saved events that are over disappear quietly
    const when = ago(data.generated_at);
    $("updated").textContent = when ? `Updated ${when}` : "";
    buildTypeMenu();
    render();
    openFromHash();
    await loadCounts();
    if (IN_APP) { syncAdoptHash(); inAppBanner(); }
    if (moving.length) {                                  // counts follow the adopted device id
      for (const m of moving.splice(0)) await postInterest(m.key, m.on, m.device);
      loadCounts();
    }
  }

  // Arriving from an in-app browser ("#adopt=..."): take over its saves and device id, clean the address
  // (before the visit counter can see it), and later move the counts so nothing is counted twice.
  const moving = [];
  function adoptFromLink() {
    const incoming = decodeAdopt(location.hash);
    if (!/^#adopt=/.test(location.hash)) return;
    history.replaceState(null, "", location.pathname + location.search);
    if (!incoming || !storage) return;
    const moves = adopt(storage, incoming);
    if (!moves) return;
    saved.reload();
    moving.push(...moves);
    if (incoming.keys.length) {
      setTimeout(() => toast(`★ ${incoming.keys.length} event${incoming.keys.length > 1 ? "s" : ""} retrouvé${incoming.keys.length > 1 ? "s" : ""}`,
                             "Voir", () => switchView("saved")), 600);
    }
  }

  function start() {
    adoptFromLink();
    document.title = SITE.name;
    $("site-name").textContent = SITE.name;
    const links = [];
    if (SITE.reportUrl) {
      links.push(`<a href="${safeUrl(SITE.reportUrl, true)}" target="_blank" rel="noopener">Report a mistake or a missing event</a>`);
    }
    if (SITE.instagram) links.push(`<a href="${safeUrl(SITE.instagram)}" target="_blank" rel="noopener">Follow us on Instagram</a>`);
    $("foot-links").innerHTML = links.join(" · ");
    const removal = SITE.reportUrl || SITE.instagram;    // where an association asks for its logo to go
    if (removal) {
      $("foot-logos").innerHTML = `Logos belong to their associations. Want yours removed? ` +
        `<a href="${safeUrl(removal, true)}" target="_blank" rel="noopener">Tell us</a>`;
    }
    if (/^[a-z0-9-]+$/i.test(SITE.goatcounter)) {          // privacy-friendly visit counter, no cookies
      const s = document.createElement("script");
      s.async = true;
      s.src = "https://gc.zgo.at/count.js";
      s.dataset.goatcounter = `https://${SITE.goatcounter}.goatcounter.com/count`;
      document.head.appendChild(s);
    }
    setView(new URLSearchParams(location.search).get("view") || "week");
    wire();
    load();
  }

  start();
})();
