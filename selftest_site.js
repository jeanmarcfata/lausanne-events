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
console.log(fails ? `\n${fails} FAILED` : "\nAll JS checks passed");
process.exit(fails ? 1 : 0);
