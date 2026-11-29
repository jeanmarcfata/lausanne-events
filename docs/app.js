// The events website. Reads events.json (written by export.py) and shows it; no build step.
(function () {
  "use strict";

  const SITE = Object.assign({ name: "What's on · EPFL & UNIL", instagram: "", reportUrl: "", goatcounter: "" },
                             (typeof window !== "undefined" && window.SITE) || {});
  const TZ = "Europe/Zurich";
  const VIEWS = { today: 1, week: 7, month: 31 };   // how many days each view shows, starting today
  const VIEW_WORDS = { today: "today", week: "this week", month: "this month" };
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

  function zurichToday(now) {
    const p = {};
    new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(now || new Date()).forEach(x => { p[x.type] = x.value; });
    return `${p.year}-${p.month}-${p.day}`;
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
    // in a day: timed events by time, then quiet ones (unconfirmed by time, then all-day);
    // ongoing: the ones ending soonest first
    const key = (e, g) => (g === ONGOING ? e.end_date : (isQuiet(e, g) ? "1" : "0") + (e.start_time || "99:98"));
    return [...groups.keys()].sort().map(g => [g, groups.get(g).sort((a, b) =>   // "ongoing" sorts after dates
      key(a, g).localeCompare(key(b, g)) || a.title.localeCompare(b.title))]);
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
  function avatarHue(handle) {          // FNV-1a hash of the handle -> 0..359. Don't change: colours would move.
    let h = 2166136261;
    for (const ch of String(handle || "").toLowerCase()) { h ^= ch.codePointAt(0); h = Math.imul(h, 16777619); }
    return (h >>> 0) % 360;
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
  function summaryText(n, free, view) {
    const when = VIEW_WORDS[view] || "";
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
  function icsText(e, now) {
    const compact = iso => iso.replace(/-/g, "");
    const two = n => String(n).padStart(2, "0");
    const stamp = (now || new Date()).toISOString().replace(/[-:]/g, "").replace(/\.\d+/, "");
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
    return ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//lausanne-events//EN", "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH", ...VTIMEZONE, "BEGIN:VEVENT", `UID:event-${e.id}-${compact(e.date)}@lausanne-events`,
      `DTSTAMP:${stamp}`, ...when, `SUMMARY:${icsEscape(e.title)}`, e.venue && `LOCATION:${icsEscape(e.venue)}`,
      `DESCRIPTION:${icsEscape(desc)}`, /^https:\/\//.test(e.post_url || "") && `URL:${e.post_url}`,
      "END:VEVENT", "END:VCALENDAR"].filter(Boolean).map(icsFold).join("\r\n") + "\r\n";
  }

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
  const logic = { zurichToday, addDays, dayLabel, shownOn, isQuiet, groupEvents, shortVenue, campusMatch, catOf,
                  orgLabel, initials, avatarHue, avatar, summaryText, ago, icsText, esc, safeUrl, norm };
  if (typeof module !== "undefined" && module.exports) { module.exports = logic; return; }

  // ---------- the page

  const $ = id => document.getElementById(id);
  const list = $("list"), filtersEl = $("filters"), qEl = $("q"), clearEl = $("clear");
  const typeBtn = $("type-btn"), menuEl = $("type-menu"), searchBtn = $("search-btn");
  const state = { view: "week", free: false, campus: new Set(), cats: new Set(), q: "", open: new Set(), pin: null };
  let events = [], byId = new Map(), today = zurichToday();

  const filtersOn = () => state.free || state.campus.size > 0 || state.cats.size > 0 || state.q !== "";

  function keep(e) {
    if (state.free && e.is_free !== true) return false;
    if (state.campus.size && !campusMatch(e.organizer.campus, state.campus)) return false;
    if (state.cats.size && !state.cats.has(catOf(e))) return false;
    if (state.q && !state.q.split(/\s+/).every(w => e._hay.includes(w))) return false;
    return true;
  }

  function dayHeading(d) {
    if (d === ONGOING) return `Ongoing <span class="sub">· running now</span>`;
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

  function render() {
    const groups = groupEvents(events, today, VIEWS[state.view], keep, state.pin);
    const shown = groups.flatMap(g => g[1]);
    $("summary").textContent = summaryText(shown.length, shown.filter(e => e.is_free === true).length, state.view);
    clearEl.hidden = !filtersOn();
    list.innerHTML = groups.length ? groups.map(([d, evs]) =>
      `<section class="day-group"><h2 class="day">${dayHeading(d)}</h2>\n${evs.map(e => card(e, d)).join("\n")}</section>`
    ).join("\n") : `<p class="state">Nothing here yet — try another filter.</p>`;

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
    state.view = VIEWS[v] ? v : "week";
    document.querySelectorAll("[data-view]").forEach(b => b.setAttribute("aria-pressed", b.dataset.view === state.view));
    if (fromUser) {
      state.pin = null;
      const url = new URL(location.href);
      url.searchParams.set("view", state.view);
      url.hash = "";
      history.replaceState(null, "", url);
    }
  }

  function downloadIcs(e) {
    const url = URL.createObjectURL(new Blob([icsText(e)], { type: "text/calendar;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = (norm(e.title).replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50) || "event") + ".ics";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function say(btn, text) {
    const old = btn.textContent;
    btn.textContent = text;
    setTimeout(() => { btn.textContent = old; }, 2000);
  }

  async function share(e, btn) {
    const url = `${location.origin}${location.pathname}#event-${e.id}`;
    const text = [e.title, shortLabel(e.date) + (e.start_time ? ` ${e.start_time}` : ""), e.venue].filter(Boolean).join(" · ");
    if (navigator.share) {
      try { await navigator.share({ title: e.title, text, url }); } catch (_) { /* closed by the user */ }
      return;
    }
    try { await navigator.clipboard.writeText(url); say(btn, "Link copied"); }
    catch (_) { window.prompt("Copy this link:", url); }
  }

  // A shared link (…#event-42): show that event, open, even if it's outside the chosen range.
  function openFromHash() {
    const m = location.hash.match(/^#event-(\d+)$/);
    const e = m && byId.get(Number(m[1]));
    const d = e && shownOn(e, today);
    if (!d) return;
    const fits = Object.keys(VIEWS).find(v => d <= addDays(today, VIEWS[v] - 1));
    if (!fits || VIEWS[fits] > VIEWS[state.view]) setView(fits || "month");
    state.pin = e.id;
    state.open.add(e.id);
    render();
    const art = $(`event-${e.id}`);
    if (art) {
      art.scrollIntoView({ block: "start" });
      art.classList.add("flash");
      setTimeout(() => art.classList.remove("flash"), 2500);
    }
  }

  function wire() {
    document.querySelectorAll("[data-view]").forEach(b => b.addEventListener("click", () => {
      setView(b.dataset.view, true);
      render();
      const top = document.querySelector(".top").offsetHeight;   // where the bar sits before it sticks
      if (window.scrollY > top) window.scrollTo({ top });
    }));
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
      const art = ev.target.closest(".ev");
      if (!art) return;
      const act = ev.target.closest("[data-act]");
      if (act) {
        const e = byId.get(Number(art.dataset.id));
        act.dataset.act === "ics" ? downloadIcs(e) : share(e, act);
        return;
      }
      if (ev.target.closest("a") || ev.target.closest(".ev-details")) return;
      toggle(art);
    });
    list.addEventListener("error", ev => {               // a picture that won't load: the initials instead
      const img = ev.target;
      if (img.tagName === "IMG" && img.classList.contains("avatar")) img.outerHTML = initialsBadge(img.dataset.i, img.dataset.h);
    }, true);
    window.addEventListener("hashchange", openFromHash);
    document.addEventListener("visibilitychange", () => {   // page left open past midnight
      if (!document.hidden && zurichToday() !== today) { today = zurichToday(); render(); }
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
    const when = ago(data.generated_at);
    $("updated").textContent = when ? `Updated ${when}` : "";
    buildTypeMenu();
    render();
    openFromHash();
  }

  function start() {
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
