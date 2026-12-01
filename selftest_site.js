// Offline checks for the website logic in docs/app.js (run by selftest.py when Node.js is installed).
// Usage: node selftest_site.js docs/app.js
const path = require("path");
const L = require(path.resolve(process.argv[2]));
let fails = 0;
const ok = (c, m) => { console.log((c ? "  ok   " : "  FAIL ") + m); if (!c) fails++; };

// today in Zurich, not the machine's zone: 23:30 UTC on 28 Nov = 00:30 on 29 Nov in Lausanne (winter)
ok(L.zurichToday(new Date("2026-11-28T23:30:00Z")) === "2026-11-29", "today follows Lausanne time (winter, +1)");
ok(L.zurichToday(new Date("2026-06-30T22:30:00Z")) === "2026-07-01", "today follows Lausanne time (summer, +2)");
ok(L.addDays("2026-12-31", 1) === "2027-01-01" && L.addDays("2026-03-28", 2) === "2026-03-30", "adding days across year end / DST");
ok(L.dayLabel("2026-12-02") === "Wednesday 2 December", "day label 'Wednesday 2 December'");

const T = "2026-11-28";
const ev = (id, date, t, extra) => Object.assign({ id, title: "E" + id, date, start_time: t, end_date: null, organizer: {} }, extra);
const evs = [
  ev(1, "2026-11-27", "19:00"),                                  // yesterday: hidden
  ev(2, "2026-11-19", null, { end_date: "2027-04-24" }),          // running exhibition: "Ongoing" section
  ev(3, T, null),                                                 // all day today
  ev(4, T, "21:00"), ev(5, T, "09:30"),
  ev(6, "2026-12-04", "20:00"), ev(7, "2026-12-20", "20:00"),     // in week / only in month
  ev(8, "2027-02-01", "20:00"),                                   // beyond a month
  ev(9, "2026-11-20", null, { end_date: "2026-11-27" }),          // finished multi-day: hidden
  ev(10, T, "08:00", { unconfirmed: true }),                      // unconfirmed: bottom of the day
  ev(11, "2026-11-01", "18:00", { end_date: "2026-12-01" }),      // running, ends sooner than #2
  ev(12, "2026-12-02", null, { end_date: "2026-12-03" }),         // multi-day starting later: on its own day
];
const all = () => true;
const ids = groups => groups.flatMap(x => x[1]).map(e => e.id);
const g = (days, keep, pin) => L.groupEvents(evs, T, days, keep || all, pin);
const week = g(7);
ok(week.map(x => x[0]).join() === "2026-11-28,2026-12-02,2026-12-04,ongoing",
   "week: days in order, empty days and past events left out, 'Ongoing' section last");
ok(week[0][1].map(e => e.id).join() === "5,4,10,3",
   "within a day: timed first; then unconfirmed and all-day at the bottom; no running events");
ok(week[3][1].map(e => e.id).join() === "11,2", "Ongoing section: events that started earlier, ending soonest first");
ok(L.isQuiet(evs[9], T) && L.isQuiet(evs[2], T) && L.isQuiet(evs[1], "ongoing") && !L.isQuiet(evs[3], T),
   "unconfirmed / all-day / ongoing events are the muted ones");
ok(ids(g(1)).join() === "5,4,10,3,11,2", "today: only today, plus what is still running");
ok(ids(g(31)).includes(7) && !ids(week).includes(7), "month includes 20 Dec, week doesn't");
ok(!ids(g(31)).includes(8) && ids(g(31, all, 8)).includes(8), "event from a shared link shown even beyond the range");
ok(ids(g(7, e => e.id === 6)).join() === "6", "filter applied");

// month grid (same sample events; today = Sat 28 Nov 2026)
const cells = weeks => weeks.flat().filter(Boolean);
const ofDay = (weeks, iso) => cells(weeks).find(c => c.iso === iso);
const dec = L.monthGrid("2026-12", T, evs, all);
ok(dec.length === 5 && dec.every(w => w.length === 7) && dec[0][0] === null && dec[0][1].iso === "2026-12-01"
   && dec[4][3].iso === "2026-12-31" && dec[4][4] === null && cells(dec).length === 31,
   "December 2026: 5 rows Monday to Sunday, 1 Dec on Tuesday, 31 Dec on Thursday");
ok(ofDay(dec, "2026-12-02").events.map(e => e.id).join() === "12" && ofDay(dec, "2026-12-03").events.length === 0
   && ofDay(dec, "2026-12-04").events.length === 1 && ofDay(dec, "2026-12-20").events.length === 1
   && cells(dec).reduce((n, c) => n + c.events.length, 0) === 3, "day counts: a 2-day event only on its first day");
ok(!cells(dec).some(c => c.events.some(e => e.id === 2 || e.id === 11))
   && L.monthOngoing("2026-12", T, evs, all).map(e => e.id).join() === "11,2",
   "running exhibitions aren't drawn on every day: they're listed once under the grid ('Ongoing')");
const nov = L.monthGrid("2026-11", T, evs, all);
ok(nov.length === 6 && nov[0].slice(0, 6).every(c => c === null) && nov[0][6].iso === "2026-11-01",
   "November 2026: 6 rows (1 Nov is a Sunday)");
ok(L.monthGrid("2027-02", T, evs, all).length === 4 && L.monthGrid("2027-02", T, evs, all)[0][0].iso === "2027-02-01",
   "February 2027 starts on a Monday: 4 rows, no empty cell before it");
const n27 = ofDay(nov, "2026-11-27"), n28 = ofDay(nov, T);
ok(n27.past && !n27.events.length && n28.today && !n28.past && n28.events.map(e => e.id).join() === "5,4,10,3",
   "past days: greyed, no events; today: highlighted, its events in the list order");
ok(L.monthOngoing("2026-11", T, evs, all).map(e => e.id).join() === week[3][1].map(e => e.id).join()
   && !cells(nov).some(c => c.events.some(e => e.id === 2 || e.id === 11 || e.id === 9)),
   "this month: same 'Ongoing' list as the week view, never repeated in the grid");
ok(cells(L.monthGrid("2026-12", T, evs, e => e.id === 6)).reduce((n, c) => n + c.events.length, 0) === 1
   && ofDay(L.monthGrid("2026-12", T, evs, e => e.id === 6, 7), "2026-12-20").events.length === 1
   && L.monthOngoing("2026-10", T, evs, all).length === 0, "filters/search apply to the grid; a shared event still shows");
ok(L.addMonths("2026-12", 1) === "2027-01" && L.addMonths("2027-01", -1) === "2026-12" && L.monthLabel("2027-01") === "January 2027",
   "month arrows: December -> January 2027 and back");
ok(L.summaryText(14, 5, "month", "December") === "14 events in December · 5 free", "month summary: '14 events in December'");

// saved events (☆) in localStorage
function fakeStorage(fail) {
  const m = new Map();
  return { m, getItem: k => (m.has(k) ? m.get(k) : null),
           setItem: (k, v) => { if (fail && fail(k)) throw new Error("QuotaExceededError"); m.set(k, String(v)); },
           removeItem: k => m.delete(k) };
}
const post = (id, date, extra) => Object.assign({ id, title: "S" + id, date, start_time: "20:00", end_date: null,
  post_url: `https://www.instagram.com/p/P${id}/`, organizer: {} }, extra);
const sa = post(1, "2026-12-04"), sb = post(2, "2026-11-27"), sc = post(3, "2026-12-10"), sd = post(4, "2026-11-20");
const se = post(5, "2026-11-19", { end_date: "2027-04-24" });
const st = fakeStorage(), S = L.savedStore(st);
ok(S.ok && !S.has(sa) && S.toggle(sa) === true && S.has(sa) && L.savedStore(st).has(sa), "save: kept in storage (a reload still has it)");
ok(S.toggle(sa) === false && !S.has(sa) && !L.savedStore(st).has(sa), "unsave: gone from storage too");
ok(L.savedKey(sa) === "https://www.instagram.com/p/P1/|2026-12-04|20:00" && S.toggle(sa)
   && S.has(Object.assign({}, sa, { id: 999 })) && !S.has(Object.assign({}, sa, { date: "2026-12-05" })),
   "key = post link + date + time: still saved when a new run gives the event another id");
const sa2 = Object.assign({}, sa, { id: 6, title: "Second show", start_time: "22:30" });
ok(!S.has(sa2) && S.toggle(sa2) && S.has(sa) && S.has(sa2) && S.toggle(sa2) === false && S.has(sa),
   "two events of one post on the same day (20:00 and 22:30) are saved separately");
ok(L.savedKey(Object.assign({}, sa, { start_time: null })) === "https://www.instagram.com/p/P1/|2026-12-04|",
   "an event with no time: key ends with an empty time");
[sb, sc, sd, se].forEach(e => S.toggle(e));
st.setItem("lausanne-events:saved", JSON.stringify([...JSON.parse(st.getItem("lausanne-events:saved")),
                                                    "https://www.instagram.com/p/OLD/|2026-12-20"]));
S.reload();
S.prune([sa, sb, se], T);                                   // sc, sd no longer in events.json
const kept = JSON.parse(st.m.get("lausanne-events:saved"));
ok(S.has(sa) && S.has(se) && !S.has(sb) && !S.has(sd) && S.has(sc) && kept.length === 3,
   "over (27 Nov) or gone and past (20 Nov): forgotten; still running: kept; gone but future: kept, not shown");
ok(!kept.includes("https://www.instagram.com/p/OLD/|2026-12-20"), "a key of the old shape (no time) is dropped");
ok(!L.savedStore(null).ok && !L.savedStore({ getItem() { throw new Error("SecurityError"); },
   setItem() { throw new Error("SecurityError"); }, removeItem() {} }).ok, "storage blocked: ok = false (the ☆ buttons are hidden)");
const full = L.savedStore(fakeStorage(k => k === "lausanne-events:saved"));
ok(full.ok && full.toggle(sa) === false && !full.ok, "storage full when saving: nothing saved, ok = false");
const bad = fakeStorage();
bad.setItem("lausanne-events:saved", "{not json");
ok(L.savedStore(bad).ok && !L.savedStore(bad).has(sa), "unreadable saved data: starts empty, saving still works");

// "Add all to my calendar": one file, several events
const nowS = new Date("2026-11-28T10:00:00Z");
const multi = L.icsCalendar([sa, sc, Object.assign(post(6, "2026-12-04"), { start_time: null })], nowS);
const count = (s, x) => s.split(x).length - 1;
ok(count(multi, "BEGIN:VEVENT") === 3 && count(multi, "BEGIN:VTIMEZONE") === 1 && count(multi, "BEGIN:VCALENDAR") === 1
   && multi.includes("DTSTART;TZID=Europe/Zurich:20261210T200000") && multi.includes("DTSTART;VALUE=DATE:20261204"),
   "combined .ics: 3 events, the Europe/Zurich time zone once");
const uids = multi.split("\r\n").filter(l => l.startsWith("UID:"));
ok(new Set(uids).size === 3 && L.icsCalendar([Object.assign({}, sa, { id: 999 })], nowS).includes(uids[0]),
   "event UIDs differ, and don't depend on the database id (importing again updates instead of doubling)");
ok(L.icsCalendar([sa], nowS).includes("UID:event-12z5xbz-20261204@lausanne-events"),
   "UIDs are the same as before the saved key got the time (events already in calendars aren't doubled)");
ok(L.icsText(sa, nowS) === L.icsCalendar([sa], nowS) && multi.endsWith("\r\n")
   && multi.split("\r\n").every(l => Buffer.byteLength(l) <= 75), "single-event file = the same format; lines folded");

ok(L.ago("2026-11-28T05:00:00Z", Date.parse("2026-11-28T07:10:00Z")) === "2 hours ago", "'2 hours ago'");
ok(L.ago("2026-11-27T05:00:00Z", Date.parse("2026-11-28T07:10:00Z")) === "yesterday", "'yesterday'");
ok(L.esc('<img src=x onerror="a">') === "&lt;img src=x onerror=&quot;a&quot;&gt;" && L.safeUrl("javascript:alert(1)") === "#",
   "text escaped, javascript: links refused");
ok(L.norm("Soirée Fondue") === "soiree fondue", "search ignores accents and case");
ok(L.shortVenue("Padel One Echandens, Route de la Venoge 20, 1026 Echandens") === "Padel One Echandens"
   && L.shortVenue("Bruxelles Café, Place de la Riponne 1, Lausanne") === "Bruxelles Café",
   "venue cut at the first comma when the rest is an address (has a digit)");
ok(L.shortVenue("Unil, Synathlon") === "Unil, Synathlon" && L.shortVenue("Room BC01, EPFL") === "Room BC01, EPFL"
   && L.shortVenue("Satellite") === "Satellite" && L.shortVenue(null) === "", "'Unil, Synathlon' stays whole");
ok(L.shortVenue("Refuge d’Écublens (Chem. des Trois-Ponts 1, 1024 Ecublens)") === "Refuge d’Écublens",
   "no half-open bracket left after the cut");
ok(L.campusMatch("", new Set(["EPFL"])) && L.campusMatch("", new Set(["UNIL"])) && L.campusMatch("EPFL + UNIL", new Set(["UNIL"]))
   && !L.campusMatch("UNIL", new Set(["EPFL"])) && L.campusMatch("UNIL", new Set(["EPFL", "UNIL"])),
   "EPFL/UNIL filter: unknown campus shown under both");
ok(L.summaryText(22, 9, "week") === "22 events this week · 9 free" && L.summaryText(1, 0, "today") === "1 event today"
   && L.summaryText(0, 0, "month") === "No events this month", "summary line: '22 events this week · 9 free'");
ok(L.orgLabel({ name: "UNIL", campus: "UNIL" }) === "UNIL" && L.orgLabel({ name: "Culture UNIL", campus: "UNIL" }) === "Culture UNIL"
   && L.orgLabel({ name: "ESN EPFL", campus: "EPFL + UNIL" }) === "ESN EPFL · EPFL + UNIL"
   && L.orgLabel({ name: "Satellite", campus: "EPFL" }) === "Satellite · EPFL" && L.orgLabel({ name: "shaag.ch", campus: "" }) === "shaag.ch"
   && L.orgLabel({ name: "transition_ecologique_unil", campus: "UNIL" }) === "transition_ecologique_unil · UNIL"
   && L.orgLabel({ name: "Entrepreneur Club EPFL-UNIL", campus: "EPFL + UNIL" }) === "Entrepreneur Club EPFL-UNIL",
   "organizer line: campus left out when the name already says it ('UNIL · UNIL' -> 'UNIL')");
ok(L.catOf({ category: "concert" }) === "concert" && L.catOf({ category: "weird" }) === "other", "unknown category shown as Other");

// organiser picture, or its initials on a colour from the handle
ok(L.initials("AGEPoly", "agepoly") === "AG" && L.initials("Culture UNIL", "culture_unil") === "CU"
   && L.initials("Balélec", "festival_balelec") === "BA" && L.initials("", "shaag.ch") === "SC" && L.initials("", "") === "?",
   "initials: first letters of the first two words, else the first two letters; the handle if there's no name");
ok(L.avatarHue("agepoly") === 226 && L.avatarHue("AGEPoly") === 226 && L.avatarHue("barsatellite") === 275,
   "colour from the handle never changes (pinned values; case doesn't matter)");
const hues = ["agepoly", "barsatellite", "clicepfl", "culture_unil", "grange_unil", "lauzhack"].map(L.avatarHue);
ok(hues.every(h => Number.isInteger(h) && h >= 0 && h < 360) && new Set(hues).size >= 5, "different clubs get different colours");
const noLogo = L.avatar({ handle: "culture_unil", name: "Culture UNIL" });
ok(!noLogo.includes("<img") && noLogo.includes(">CU<") && noLogo.includes(`--h:${L.avatarHue("culture_unil")}`)
   && noLogo.includes('aria-hidden="true"'), "no logo: a coloured circle with the initials");
const withLogo = L.avatar({ handle: "agepoly", name: "AGEPoly", logo: "logos/agepoly.jpg" });
ok(withLogo.startsWith("<img") && withLogo.includes('src="logos/agepoly.jpg"') && withLogo.includes('alt=""')
   && withLogo.includes('loading="lazy"') && withLogo.includes('data-i="AG"'), "logo: lazy <img> with empty alt (initials kept for a failed load)");
ok(["https://evil.example/a.jpg", 'logos/a.jpg" onerror="x', "logos/../a.jpg", "javascript:alert(1)"]
   .every(bad => !L.avatar({ handle: "x", name: "X", logo: bad }).includes("<img")), "a logo path not under logos/ is ignored");

const BS = String.fromCharCode(92);  // one backslash
const base = { id: 42, title: `Concert, live; ${BS} "A"`, venue: "Satellite", price: "Free", summary: "Line1\nLine2",
               organizer: { name: "Satellite" }, post_url: "https://www.instagram.com/p/X/" };
const now = new Date("2026-11-28T10:00:00Z");
const timed = L.icsText(Object.assign({ date: "2026-12-04", start_time: "23:00" }, base), now);
ok(timed.includes("DTSTART;TZID=Europe/Zurich:20261204T230000") && timed.includes("DTEND;TZID=Europe/Zurich:20261205T010000"),
   "timed event: Lausanne time zone, 2 hours, past midnight rolls to next day");
ok(timed.includes("BEGIN:VTIMEZONE") && timed.includes("TZID:Europe/Zurich"), "time zone definition included");
ok(timed.includes(`SUMMARY:Concert${BS}, live${BS}; ${BS}${BS} "A"`), "commas, semicolons, backslashes escaped");
ok(timed.includes(`DESCRIPTION:Line1${BS}nLine2`), "newlines escaped");
const allday = L.icsText(Object.assign({ date: "2026-12-04", start_time: null, end_date: "2026-12-06" }, base), now);
ok(allday.includes("DTSTART;VALUE=DATE:20261204") && allday.includes("DTEND;VALUE=DATE:20261207"), "no time: all-day (end exclusive)");
ok(timed.endsWith("\r\n") && timed.split("\r\n").every(l => Buffer.byteLength(l) <= 75), "CRLF lines, none longer than 75 bytes");
const long = L.icsText(Object.assign({ date: "2026-12-04", start_time: "20:00" }, base, { summary: "é".repeat(200) }), now);
ok(long.split("\r\n").every(l => Buffer.byteLength(l) <= 75), "long accented text folded by bytes");

// "Intéressé·e" counts: threshold, "🔥 Populaire", device id
ok(L.countLabel(0, 1) === "" && L.countLabel(1, 1) === "1" && L.countLabel(12, 1) === "12",
   "count next to the star: '★ 12'; nothing at 0");
ok(L.countLabel(4, 5) === "" && L.countLabel(5, 5) === "5" && L.countLabel(0, 0) === "",
   "count shown only from COUNT_THRESHOLD on (4 with threshold 5: hidden)");
ok(L.SITE.COUNT_THRESHOLD === 5 && L.SITE.IOS_HAPTIC_OVERLAY === true,
   "without config.js: COUNT_THRESHOLD 5, IOS_HAPTIC_OVERLAY on");
const P = "2026-12-01";                                     // a Tuesday; the week view goes to Mon 7 Dec
const pe = (id, date, time, extra) => post(id, date, Object.assign({ start_time: time }, extra));
const pop = [pe(1, "2026-12-01", "18:00"), pe(2, "2026-12-02", "18:00"), pe(3, "2026-12-03", "18:00"),
             pe(4, "2026-12-04", "18:00"), pe(5, "2026-12-08", "18:00"),               // next Tuesday: not this week
             pe(6, "2026-11-19", null, { end_date: "2027-04-24" }),                    // running exhibition: this week too
             pe(7, "2026-11-30", "18:00"),                                             // yesterday: over
             pe(8, "2026-12-05", "21:00")];
const cnt = (...pairs) => Object.fromEntries(pairs.map(([i, n]) => [L.savedKey(pop.find(e => e.id === i)), n]));
const keysOf = s => pop.filter(e => s.has(L.savedKey(e))).map(e => e.id).sort((a, b) => a - b).join();
ok(keysOf(L.popularKeys(pop, cnt([1, 4], [2, 9], [3, 6], [4, 2], [5, 50], [7, 40], [6, 5]), P, 1)) === "2,3,6",
   "🔥 Populaire: the 3 most-interested events of this week (not next week's, not yesterday's; exhibitions count)");
ok(keysOf(L.popularKeys(pop, cnt([1, 4], [2, 9], [3, 6]), P, 5)) === "2,3",
   "🔥 Populaire: only events at or above the threshold (4 with threshold 5: no badge), so fewer than 3 is fine");
ok(keysOf(L.popularKeys(pop, cnt([1, 3], [2, 3], [3, 3], [8, 3]), P, 1)) === "1,2,3" && L.popularKeys(pop, null, P, 1).size === 0,
   "🔥 Populaire: equal counts -> the sooner events; no counts (API down) -> no badge");
const ds = fakeStorage(), id1 = L.deviceId(ds);
ok(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id1) && L.deviceId(ds) === id1
   && L.deviceId(fakeStorage()) !== id1, "device id: a random UUID, kept in localStorage (same next time; another browser: another)");
const noRandomUUID = { getRandomValues: a => require("crypto").getRandomValues(a) };
ok(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(L.deviceId(fakeStorage(), noRandomUUID)),
   "device id also made on older browsers (no crypto.randomUUID)");
ds.setItem("lausanne-events:device", "tampered");
ok(L.deviceId(ds) !== "tampered" && /^[0-9a-f-]{36}$/.test(L.deviceId(ds)), "a bad stored id is replaced");
ok(L.deviceId(fakeStorage(() => true)) === null && L.deviceId(null) === null,
   "storage blocked: no device id (nothing counted; the page still works)");

// "Ce soir": after 17:00 in Lausanne, Today = the evening (30 min ago -> 05:00 next morning)
const night = [ev(21, "2026-12-04", "12:00"), ev(22, "2026-12-04", "18:00"), ev(23, "2026-12-04", "18:45"),
               ev(24, "2026-12-04", "21:00"), ev(25, "2026-12-05", "01:00"), ev(26, "2026-12-05", "10:00"),
               ev(27, "2026-12-04", null), ev(28, "2026-12-05", "03:30"), ev(29, "2026-12-05", "05:00")];
const tn = iso => L.tonight(night, new Date(iso)).map(e => e.id).join();
ok(L.zurichClock(new Date("2026-12-04T16:10:00Z")).time === "17:10" && L.zurichClock(new Date("2026-07-04T16:10:00Z")).time === "18:10",
   "Lausanne clock: UTC+1 in winter, +2 in summer");
ok(!L.isEvening(new Date("2026-12-04T15:59:00Z")) && L.isEvening(new Date("2026-12-04T16:00:00Z"))
   && L.isEvening(new Date("2026-12-05T03:59:00Z")) && !L.isEvening(new Date("2026-12-05T04:00:00Z")),
   "evening = 17:00 to 05:00 Lausanne time (16:59 no, 17:00 yes, 04:59 yes, 05:00 no)");
ok(tn("2026-12-04T16:10:00Z") === "22,23,24,25,28", "17:10: what started at most 30 min ago until 05:00 (after-midnight ones last)");
ok(tn("2026-12-04T18:10:00Z") === "23,24,25,28", "19:10: the 18:00 one started 70 min ago: gone");
ok(tn("2026-12-05T00:30:00Z") === "25,28" && tn("2026-12-05T01:10:00Z") === "28",
   "01:30 the next morning: still the same night; 02:10: the 01:00 one is gone");

// in-app browsers and handing the saves over to the phone's browser
ok(L.inAppName("Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) ... Instagram 400.0.0.21.83 (iPhone16,2; iOS 26_1)") === "Instagram"
   && L.inAppName("Mozilla/5.0 (Linux; Android 16; wv) ... [FB_IAB/FB4A;FBAV/500.0.0.1;]") === "Facebook"
   && L.inAppName("... musical_ly_42.1.0 ...") === "TikTok" && L.inAppName("... trill_42 ...") === "TikTok"
   && L.inAppName("Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 Version/26.1 Mobile Safari/604.1") === "",
   "in-app browser: Instagram, Facebook (FBAN/FBAV/FB_IAB), TikTok (musical_ly/trill_); Safari: none");
const dev = "1b4e28ba-2fa1-4d2b-883f-0016d3cca427", k1 = L.savedKey(sa), k2 = L.savedKey(sc);
const link = L.encodeAdopt(dev, [k1, k2]), back = L.decodeAdopt("#adopt=" + link);
ok(/^[A-Za-z0-9_-]+$/.test(link) && back && back.device === dev && back.keys.join() === [k1, k2].join(),
   "the address carries the saves and the device id (#adopt=..., URL-safe), and they come back intact");
ok(L.decodeAdopt("#adopt=bm9wZQ") === null && L.decodeAdopt("#event-12") === null && L.decodeAdopt("") === null
   && L.decodeAdopt("#adopt=" + L.encodeAdopt("not-a-uuid", [k1])) === null
   && L.decodeAdopt("#adopt=" + L.encodeAdopt(dev, [k1, 42, "junk", "x".repeat(700)])).keys.join() === k1,
   "a broken or tampered link is ignored; only well-formed event keys are taken");
const fresh = fakeStorage(), moves1 = L.adopt(fresh, back);
ok(moves1.length === 0 && fresh.getItem("lausanne-events:device") === dev && L.savedStore(fresh).has(sa) && L.savedStore(fresh).has(sc),
   "a fresh browser takes over the saves and the device id (no count to move: nothing counted twice)");
const mine = fakeStorage(), other = "9d8c7b6a-5f4e-4d3c-8b2a-112233445566";
mine.setItem("lausanne-events:device", other);
L.savedStore(mine).toggle(sa);                               // saved here too (counted under "other")
L.savedStore(mine).toggle(sb);                               // only here
const moves2 = L.adopt(mine, back);
ok(JSON.stringify(moves2) === JSON.stringify([{ key: k1, on: false, device: other },
                                              { key: L.savedKey(sb), on: false, device: other },
                                              { key: L.savedKey(sb), on: true, device: dev }])
   && mine.getItem("lausanne-events:device") === dev && ["sa", "sb", "sc"].every((_, i) => L.savedStore(mine).has([sa, sb, sc][i])),
   "a browser with its own saves: all kept, its counts move to the adopted id (one counted twice is taken back)");
ok(L.adopt(fakeStorage(() => true), back) === null, "storage blocked: nothing adopted");
console.log(fails ? `\n${fails} FAILED` : "\nAll JS checks passed");
process.exit(fails ? 1 : 0);
