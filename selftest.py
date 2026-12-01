"""Offline self-test: no keys, no internet, costs nothing.

    python selftest.py

Feeds fake scraper results and fake AI answers through the whole pipeline
(storage, sanity checks, duplicate merging, digest) and checks the output.
"""
import argparse
import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from datetime import datetime, timezone

import requests

import ci_guard
import export
import icons
import logos
import run
import share
from eventsbot import config, db, dedupe, digest, extract, fetch

TODAY = date.today()
THU = digest.next_thursday(TODAY)
FRI = THU + timedelta(days=1)
SAT = THU + timedelta(days=2)
POSTED = (THU - timedelta(days=3)).isoformat() + "T12:00:00.000Z"

# What the Apify scraper returns (same field names as apify/instagram-post-scraper)
FAKE_ITEMS = [
    {"id": "1", "shortCode": "AAA", "url": "https://www.instagram.com/p/AAA/", "ownerUsername": "barsatellite",
     "timestamp": POSTED, "caption": "Concert ce vendredi ! Les Pommes Rouges live, entrée libre 🎸",
     "displayUrl": "https://cdn.example/1.jpg", "type": "Image"},
    {"id": "2", "shortCode": "BBB", "url": "https://www.instagram.com/p/BBB/", "ownerUsername": "agepoly",
     "timestamp": POSTED, "caption": "Venez au concert des Pommes Rouges au Sat vendredi 🔥",
     "displayUrl": "https://cdn.example/2.jpg", "images": ["https://cdn.example/2.jpg", "https://cdn.example/2b.jpg"],
     "type": "Sidecar"},
    {"id": "3", "shortCode": "CCC", "url": "https://www.instagram.com/p/CCC/", "ownerUsername": "clicepfl",
     "timestamp": POSTED, "caption": "Merci à tous d'être venus à notre soirée de la semaine passée !",
     "displayUrl": "https://cdn.example/3.jpg", "type": "Image"},
    {"id": "4", "shortCode": "DDD", "url": "https://www.instagram.com/p/DDD/", "ownerUsername": "esn_epfl_unil",
     "timestamp": POSTED, "caption": "This week: Fondue night Thursday 19:00 at Zelig (10 CHF) + hike Saturday",
     "displayUrl": "https://cdn.example/4.jpg", "type": "Image"},
    {"id": "5", "shortCode": "EEE", "ownerUsername": "lauzhack", "timestamp": POSTED,
     "caption": "Hackathon soon, date TBA!", "type": "Image"},
    {"id": "6", "shortCode": "FFF", "url": "https://www.instagram.com/p/FFF/", "ownerUsername": "grange_unil",
     "timestamp": POSTED, "caption": "Intolérances & Paralysie: me 19h, je 19h, ve 20h. Expo au foyer jusqu'en mars.",
     "displayUrl": "https://cdn.example/6.jpg", "type": "Image"},
    {"error": "not_found", "username": "deleted_account"},
]

# What the AI would answer for each post
FAKE_ANSWERS = {
    "1": {"is_event_post": True, "events": [
        {"title": "Les Pommes Rouges live", "date": FRI.isoformat(), "start_time": "21h", "venue": "Satellite",
         "price_text": "Entrée libre", "is_free": True, "open_to": "everyone", "category": "concert",
         "summary": "Free rock concert at Satellite", "confidence": 0.95}]},
    "2": {"is_event_post": True, "events": [
        {"title": "Concert Les Pommes Rouges", "date": FRI.isoformat(), "start_time": "21:00", "venue": "Sat",
         "price_text": None, "is_free": None, "open_to": "unknown", "category": "concert",
         "summary": "Concert at Satellite", "confidence": 0.9}]},
    "3": {"is_event_post": True, "events": [  # the AI wrongly treats a recap as an event: must be dropped
        {"title": "Soirée CLIC", "date": (THU - timedelta(days=10)).isoformat(), "start_time": "22:00",
         "venue": "BC", "confidence": 0.8, "summary": "Past party"}]},
    "4": {"is_event_post": True, "events": [
        {"title": "Fondue night", "date": THU.isoformat(), "start_time": "19:00", "venue": "Zelig",
         "price_text": "10 CHF", "is_free": False, "open_to": "everyone", "category": "food",
         "summary": "ESN fondue evening", "confidence": 0.9},
        {"title": "Hike", "date": SAT.isoformat(), "start_time": None, "venue": None,
         "open_to": "students", "category": "sport", "summary": "Day hike", "confidence": 0.6},
        {"title": "Fondue Night", "date": None, "venue": None, "confidence": 0.3,
         "summary": "Tickets on sale"}]},
    "6": {"is_event_post": True, "events": [
        {"title": "Intolérances & Paralysie", "date": (THU - timedelta(days=1)).isoformat(), "start_time": "19:00",
         "venue": "La Grange", "category": "culture", "summary": "Theatre", "confidence": 0.9},
        {"title": "Intolérances & Paralysie", "date": THU.isoformat(), "start_time": "19:00",
         "venue": "La Grange", "category": "culture", "summary": "Theatre", "confidence": 0.9},
        {"title": "Intolérances & Paralysie", "date": FRI.isoformat(), "start_time": "20:00",
         "venue": "La Grange", "category": "culture", "summary": "Theatre", "confidence": 0.9},
        {"title": "Expo photo", "date": (THU - timedelta(days=5)).isoformat(),
         "end_date": (THU + timedelta(days=100)).isoformat(), "venue": "Foyer de la Grange",
         "category": "culture", "summary": "Exhibition", "confidence": 0.9}]},
    "5": {"is_event_post": True, "events": [
        {"title": "LauzHack hackathon", "date": None, "venue": None, "confidence": 0.3, "summary": "Date TBA"}]},
}


# The fields docs/app.js reads from events.json (BUILD_BRIEF.md, "Data contract")
EVENT_KEYS = {"id", "title", "date", "start_time", "end_date", "venue", "price", "is_free", "open_to", "category",
              "summary", "organizer", "also_posted_by", "post_url", "unconfirmed", "unconfirmed_reason"}
ORG_KEYS = {"handle", "name", "campus", "instagram"}


def fake_model(images, prompt, model=None):
    for pid, ans in FAKE_ANSWERS.items():
        if f'"""\n{next(i for i in FAKE_ITEMS if i.get("id") == pid)["caption"]}' in prompt:
            return "```json\n" + json.dumps(ans) + "\n```" if pid == "2" else json.dumps(ans)
    raise AssertionError("unexpected prompt")


class _Answer:
    def __init__(self, status, data=None):
        self.status_code, self._data = status, data
        self.text = json.dumps(data) if data is not None else "error"

    def json(self):
        return self._data


class OfflineApify:
    """Apify's API for the whole selftest (no network): answers the credit check (Billing / Usage);
    anything else is a bug, since the tests replace run_scraper. used / fail can be changed by a test."""
    def __init__(self, used=1.0, limit=5.0):
        self.used, self.limit, self.fail, self.calls = used, limit, None, []

    def get(self, url, **kw):
        self.calls.append(url)
        if url.endswith("/users/me/limits"):
            if self.fail:
                return _Answer(self.fail)
            return _Answer(200, {"data": {
                "monthlyUsageCycle": {"startAt": "2026-11-27T00:00:00.000Z", "endAt": "2026-12-26T23:59:59.999Z"},
                "limits": {"maxMonthlyUsageUsd": self.limit}, "current": {"monthlyUsageUsd": self.used}}})
        raise AssertionError(f"unexpected Apify call in the selftest: {url}")

    def post(self, url, **kw):
        raise AssertionError(f"unexpected Apify call in the selftest: {url}")


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def main():
    tmp = Path(tempfile.mkdtemp())
    config.OUT_DIR = tmp / "out"
    # never the network, never your real Apify key: a fake Apify with plenty of credit, unless a test changes it
    apify = OfflineApify()
    fetch.session, fetch.sleep, config.APIFY_TOKEN = apify, (lambda s: None), "selftest-fake-token"
    con = db.connect(":memory:")

    print("Accounts files")
    hs = fetch.load_accounts(config.ROOT / "accounts.txt")
    check(len(hs) > 100 and "agepoly" in hs and all("@" not in h and " " not in h for h in hs),
          f"accounts.txt -> {len(hs)} clean handles")
    csvp = tmp / "sheet.csv"
    csvp.write_text("Organisation,Instagram,Campus\nX,@agepoly,EPFL\nY,https://www.instagram.com/barsatellite/,EPFL\n"
                    "Z,,EPFL\n", encoding="utf-8")
    check(fetch.load_accounts(csvp) == ["agepoly", "barsatellite"], "sheet exported as CSV is read too")

    print("Normalizing scraper results")
    posts = [fetch.normalize(i) for i in FAKE_ITEMS]
    check(posts[-1] is None, "error rows are skipped")
    check(posts[1]["image_urls"] == ["https://cdn.example/2.jpg", "https://cdn.example/2b.jpg"],
          "carousel images collected without duplicates")
    check(posts[4]["url"] == "https://www.instagram.com/p/EEE/", "post URL rebuilt from shortcode")
    new = sum(db.insert_post(con, p) for p in posts if p)
    again = sum(db.insert_post(con, p) for p in posts if p)
    check(new == 6 and again == 0, "posts stored once; re-fetching the same posts adds nothing")

    print("Prompt")
    pr = extract.build_prompt("barsatellite", POSTED, "hello")
    check("Lausanne area" in pr and "graduation" in pr, "prompt skips far-away events and closed ceremonies")
    check(date.fromisoformat(POSTED[:10]).strftime("%A") in pr, "prompt gives the post's weekday (for 'ce jeudi')")
    check("On sale" in pr and "drop-off" in pr and "doors" in pr, "prompt has the rules from the first real test")

    print("AI answers -> events")
    for row in db.unprocessed_posts(con):
        result, raw = extract.extract_post(row, model_call=fake_model, image_loader=lambda urls: [])
        db.mark_processed(con, row["id"], result.is_event_post, raw)
        dedupe.save_events(con, row, extract.review(result, row["posted_at"]))
    check(not db.unprocessed_posts(con), "all posts processed")
    evs = con.execute("SELECT * FROM events").fetchall()
    titles = [e["title"] for e in evs]
    check("Soirée CLIC" not in titles, "recap of a past event dropped")
    check(len([t for t in titles if "Pommes" in t]) == 1, "same concert from @barsatellite and @agepoly merged")
    sat = next(e for e in evs if "Pommes" in e["title"])
    check(sat["also_posted_by"] == "agepoly", "merged event remembers the second account")
    check(sat["start_time"] == "21:00", "'21h' understood as 21:00")
    hike = next(e for e in evs if e["title"] == "Hike")
    check(hike["needs_check"] == 1 and "no venue" in hike["check_reason"], "shaky event flagged for review")

    print("Digest")
    res = digest.build(con, start=THU, days=7)
    md = res["files"][0].read_text(encoding="utf-8")
    cap = res["files"][1].read_text(encoding="utf-8")
    undated_part = md.split("no date")[-1]
    check("Fondue" not in undated_part, "an event that also has a date isn't repeated under 'no date'")
    check(res["events"] == 5, f"5 events in the week (got {res['events']})")
    check(md.index("Fondue night") < md.index("Pommes Rouges") < md.index("Hike"), "events in date order")
    check(md.count("Intolérances") == 1 and "also Fri 4 20:00" in cap,
          "same show on 3 dates listed once, with 'also ...'")
    check("Expo photo" in md and "(until" in md, "running exhibition shown once with its end date")
    check("⚠️ CHECK" in md and "LauzHack hackathon" in md, "flags and undated events listed for review")
    check("@barsatellite (+@agepoly)" in cap and "Free" in cap, "caption text ready to paste")

    print("Website data")
    data = export.build(con, today=THU - timedelta(days=1))
    evs = data["events"]
    check(evs and all(e["date"] for e in evs), f"{len(evs)} dated upcoming events exported")
    fondue = next(e for e in evs if e["title"] == "Fondue night")
    check(fondue["organizer"]["name"] == "ESN EPFL" and fondue["organizer"]["campus"] == "EPFL + UNIL",
          "organizer shown with its short name (no description in brackets) and campus")
    check(export.short_name("Satellite (campus bar)") == "Satellite" and export.short_name("UNIL (official)") == "UNIL"
          and export.short_name("Coaching") == "Coaching" and export.short_name("(x)") == "(x)",
          "'Satellite (campus bar)' -> 'Satellite', 'UNIL (official)' -> 'UNIL'")

    print("Campus of accounts not in accounts.txt (collab posts)")
    info = fetch.load_account_info(config.ROOT / "accounts.txt")
    g = export.guess_campus
    check(g("agepoly", info) == "EPFL" and g("fbm_unil", info) == "UNIL" and g("transition_ecologique_unil", info) == "UNIL"
          and g("xyz_epfl_unil", info) == "EPFL + UNIL", "known accounts from accounts.txt; others from 'epfl'/'unil' in the handle")
    check(g("someclub.ch", info, ["barsatellite"]) == "EPFL" and g("someclub.ch", info, ["barsatellite", "grange_unil"]) == "EPFL + UNIL"
          and g("someclub.ch", info) == "", "else from the accounts that also posted it; else unknown ('')")
    c3 = db.connect(":memory:")
    for owner, also in (("fbm_unil", ""), ("someclub.ch", "barsatellite"), ("someone", "")):
        c3.execute("INSERT INTO events(post_id, owner, post_url, title, date, needs_check, also_posted_by, created_at) "
                   "VALUES (?, ?, 'https://www.instagram.com/p/X/', ?, ?, 0, ?, '')",
                   (owner, owner, f"Event by {owner}", FRI.isoformat(), also))
    camp = {e["organizer"]["handle"]: e["organizer"]["campus"] for e in export.build(c3, today=THU)["events"]}
    check(camp == {"fbm_unil": "UNIL", "someclub.ch": "EPFL", "someone": ""},
          "events.json: guessed campus filled in (the website shows unknown ones under both EPFL and UNIL)")
    check(any(e["unconfirmed"] for e in evs) and any(e["end_date"] for e in evs),
          "unconfirmed flag and end dates carried over")
    check([e["date"] for e in evs] == sorted(e["date"] for e in evs), "events sorted by date")
    json.dumps(data)

    print("Website")
    check(set(data) == {"generated_at", "timezone", "events"} and all(set(e) == EVENT_KEYS for e in evs)
          and all(ORG_KEYS <= set(e["organizer"]) <= ORG_KEYS | {"logo"} for e in evs),
          "events.json has exactly the fields the website reads (BUILD_BRIEF data contract)")
    site_files = ["index.html", "style.css", "app.js", "config.js"]
    check(all((config.SITE_DIR / f).exists() for f in site_files), "website files present in docs/")
    import gzip
    raw = [(config.SITE_DIR / f).read_bytes() for f in site_files]
    size = sum(len(gzip.compress(b, 9)) for b in raw)              # what a phone downloads (served compressed)
    check(size < 32_000, f"website stays small ({size / 1024:.0f} KB compressed, {sum(map(len, raw)) / 1024:.0f} KB raw; "
          "limit 32 KB compressed)")
    html = (config.SITE_DIR / "index.html").read_text(encoding="utf-8")
    cfg = (config.SITE_DIR / "config.js").read_text(encoding="utf-8")
    check(all(f in html for f in site_files[1:])
          and all(f"{k}:" in cfg for k in ("name", "instagram", "reportUrl", "goatcounter", "COUNT_THRESHOLD",
                                           "IOS_HAPTIC_OVERLAY")),
          "index.html loads its files; config.js has its 6 settings")
    hap = (config.SITE_DIR / "share" / "haptics-test.html").read_text(encoding="utf-8")
    check('name="robots" content="noindex"' in hap and share.REDIRECT in hap and 'type="checkbox" switch' in hap
          and "navigator.vibrate" in hap and "#marker=" in hap and "intent://" in hap and "haptics-test" not in html,
          "haptics test page (share/haptics-test.html): unlisted, noindex, vibrate + switch + 'open in browser' tests")
    check("Compteurs anonymes, aucune donnée personnelle · Anonymous counts, no personal data." in html,
          "footer: 'Compteurs anonymes, aucune donnée personnelle · Anonymous counts, no personal data.'")
    node = shutil.which("node")
    if node:
        r = subprocess.run([node, str(config.ROOT / "selftest_site.js"), str(config.SITE_DIR / "app.js")],
                           capture_output=True, text=True, encoding="utf-8")
        check(r.returncode == 0, "website logic: Lausanne dates, grouping, filters, calendar file, interest counts "
              "and badge (selftest_site.js)" + ("" if r.returncode == 0 else "\n" + r.stdout + r.stderr))
        r = subprocess.run([node, str(config.ROOT / "selftest_functions.mjs")], capture_output=True, text=True,
                           encoding="utf-8")
        skipped = "skip interest API tests" in r.stdout
        if skipped:
            print("  skip interest API tests (this Node.js has no built-in SQLite; 22.13+ has it)")
        check(r.returncode == 0, "interest API (functions/): one per device per event, limits, no IPs stored, cache"
              + (" (skipped)" if skipped else "") + ("" if r.returncode == 0 else "\n" + r.stdout + r.stderr))
    else:
        print("  skip website logic and interest API tests (Node.js not installed)")
    for secretish in ("functions/api/[[route]].js", "migrations/0001_interest.sql"):
        text = (config.ROOT / secretish).read_text(encoding="utf-8")
        check(not re.search(r"(api[_-]?token|account_id|database_id|Bearer\s)", text, re.I),
              f"{secretish}: no Cloudflare token or account id in the repo")

    print("Choosing the model / bad answers")
    calls = []

    def recorder(images, prompt, model=None):
        calls.append(model)
        return '{"is_event_post": false, "events": []}'
    row = {"image_urls": json.dumps(["u"] * 6), "owner": "agepoly", "posted_at": POSTED, "caption": "news",
           "location": None}
    extract.extract_post(row, model_call=recorder, image_loader=lambda u: [(b"x", "image/jpeg")] * len(u))
    check(calls[-1] == config.GEMINI_MODEL_STRONG, "post with 6 images (newsletter) goes to the stronger model")
    extract.extract_post(dict(row, image_urls='["u"]'), model_call=recorder,
                         image_loader=lambda u: [(b"x", "image/jpeg")])
    check(calls[-1] == config.GEMINI_MODEL, "single-image post uses the fast model")

    def quota_then_ok(images, prompt, model=None):
        if model == config.GEMINI_MODEL_STRONG:
            raise extract.DailyQuotaError("used up")
        return '{"is_event_post": false, "events": []}'
    st = {}
    extract.extract_post(row, model_call=quota_then_ok, image_loader=lambda u: [(b"x", "image/jpeg")] * 6, stats=st)
    check(st.get("strong_exhausted"), "if the strong model's daily quota is used up, falls back to the fast one")
    answers = iter(['{"is_event_post": true, "events": [{"title" "broken"}]}', '{"is_event_post": false, "events": []}'])
    st = {}
    res2, _ = extract.extract_post(dict(row, image_urls="[]"), model_call=lambda i, p, model=None: next(answers),
                                   image_loader=lambda u: [], stats=st)
    check(st.get("json_retries") == 1 and res2.is_event_post is False, "badly formatted answer is asked again once")
    check(extract._is_daily_quota("429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
          and not extract._is_daily_quota("429 RESOURCE_EXHAUSTED GenerateRequestsPerMinutePerProjectPerModel"),
          "tells the daily quota apart from the per-minute one")

    print("Gemini: no answer, overloaded model")

    class TransportError(Exception):            # same class names as httpx / httpx2
        pass

    class ReadTimeout(TransportError):
        pass
    silent = [ReadTimeout("timed out"), Exception("Server disconnected without sending a response.")]
    try:
        import httpx2
        silent += [httpx2.ReadTimeout("timed out"), httpx2.RemoteProtocolError("Server disconnected")]
    except ImportError:
        pass
    busy = Exception("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing "
                     "high demand.', 'status': 'UNAVAILABLE'}}")

    class FakeGemini:
        def __init__(self, *script):
            self.script, self.calls, self.models = list(script), [], self

        def generate_content(self, model, contents, config):
            self.calls.append(model)
            if self.script:
                raise self.script.pop(0)
            return type("Answer", (), {"text": '{"is_event_post": false, "events": []}'})()

    gwaits = []
    saved_gemini = (extract._client, extract.sleep, config.GEMINI_API_KEY)
    extract.sleep, config.GEMINI_API_KEY = gwaits.append, "selftest-fake-key"
    fast, strong = config.GEMINI_MODEL, config.GEMINI_MODEL_STRONG

    def gemini(fake, model):
        extract._client = fake
        gwaits.clear()
        try:
            return extract.call_gemini([], "prompt", model=model)
        except Exception as e:
            return e
    try:
        check(extract.http_options().timeout == config.GEMINI_TIMEOUT_S * 1000 == 120000,
              "a Gemini request is given up after 120 s (the SDK's default is no limit)")
        check(all(extract._no_answer(e) for e in silent) and not extract._no_answer(busy),
              "timeouts and dropped connections are recognised (httpx / httpx2 names)")
        g = FakeGemini(ReadTimeout("timed out"))
        check(isinstance(gemini(g, fast), str) and g.calls == [fast, fast] and not gwaits,
              "no answer within 120 s: tried once more, at once")
        g = FakeGemini(ReadTimeout("timed out"), silent[1])
        out = gemini(g, strong)
        check(isinstance(out, Exception) and g.calls == [strong, strong],
              "no answer twice: the post fails (it's read again next run)")
        g = FakeGemini(busy)
        out = gemini(g, strong)
        check(isinstance(out, extract.ModelBusyError) and g.calls == [strong] and not gwaits,
              "stronger model overloaded (503): no waiting, ModelBusyError at once")
        g = FakeGemini(busy)
        check(isinstance(gemini(g, fast), str) and g.calls == [fast, fast] and gwaits == [60],
              "fast model overloaded (503): waits and retries as before")
        used, st = [], {}

        def strong_busy(images, prompt, model=None):
            used.append(model)
            if model == strong:
                raise extract.ModelBusyError("busy")
            return '{"is_event_post": false, "events": []}'
        res3, _ = extract.extract_post(dict(row, image_urls=json.dumps(["u1", "u2", "u3", "u4"])), model_call=strong_busy,
                                       image_loader=lambda u: [(b"x", "image/jpeg")] * len(u), stats=st)
        check(used == [strong, fast] and st.get("strong_busy") == 1 and not st.get("strong_used")
              and res3.is_event_post is False, "a newsletter whose stronger model is overloaded is read by Flash Lite instead")
    finally:
        extract._client, extract.sleep, config.GEMINI_API_KEY = saved_gemini

    print("GitHub workflow")
    wf = (config.ROOT / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
    nofetch = next((x for x in wf.splitlines() if x.strip().startswith("NO_FETCH:")), "")
    check("fetch:" in wf and "type: boolean" in wf and "$NO_FETCH" in wf and "--no-fetch" in nofetch
          and "github.event_name == 'workflow_dispatch'" in nofetch,
          "manual run can skip Apify (fetch=false); scheduled runs (empty input) always fetch")
    sched = next((x for x in wf.splitlines() if x.strip().startswith("SCHEDULED:")), "")
    check("--scheduled" in sched and "github.event_name == 'schedule'" in sched and "$SCHEDULED" in wf,
          "only scheduled runs get --scheduled (they honour the holiday pause)")
    check('PYTHONUNBUFFERED: "1"' in wf, "Python prints each line at once (the log shows real times)")
    check('cron: "17 5 */3 * *"' in wf, "scheduled every 3 days at 05:17 UTC")
    texts = {f: (config.ROOT / f).read_text(encoding="utf-8") for f in (".github/workflows/update.yml", "README.md", "CLAUDE.md")}
    check(all("every 3 days" in t and "every 2 days" not in t and "*/2 " not in t for t in texts.values()),
          "comments, README and CLAUDE.md say every 3 days")

    print("Safety net: a second schedule, at most one run a day (ci_guard.py)")
    GH_DAY = "2026-12-04"
    gh_runs = [{"id": 1, "run_number": 40, "created_at": "2026-12-03T09:50:00Z", "event": "schedule", "status": "completed"},
               {"id": 2, "run_number": 41, "created_at": "2026-12-04T05:40:00Z", "event": "schedule", "status": "completed"},
               {"id": 3, "run_number": 42, "created_at": "2026-12-04T09:52:00Z", "event": "schedule", "status": "in_progress"},
               {"id": 4, "run_number": 43, "created_at": "2026-12-04T11:30:00Z", "event": "schedule", "status": "queued"}]
    check(ci_guard.earlier_run_today(gh_runs, 3, 42, GH_DAY)["run_number"] == 41
          and ci_guard.earlier_run_today(gh_runs, 2, 41, GH_DAY) is None
          and ci_guard.earlier_run_today([gh_runs[0], gh_runs[2], gh_runs[3]], 3, 42, GH_DAY) is None,
          "a run stops only if another one started earlier today (UTC); yesterday's and later ones don't count")
    sent = []

    def fake_github(answer):
        def opener(req, timeout=None):
            sent.append(req)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(json.dumps({"total_count": len(answer), "workflow_runs": answer}).encode())
        return opener

    def guard_run(answer, run_id, number):
        outf = tmp / f"gh_output_{len(sent)}"
        env = {"GITHUB_REPOSITORY": "someone/lausanne-events", "GITHUB_TOKEN": "fake-gh-token",
               "GITHUB_RUN_ID": str(run_id), "GITHUB_RUN_NUMBER": str(number), "GITHUB_OUTPUT": str(outf)}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            skip = ci_guard.main(env, now=datetime(2026, 12, 4, 9, 52, tzinfo=timezone.utc), opener=fake_github(answer))
        return skip, outf.read_text(encoding="utf-8"), buf.getvalue()

    skip, out_file, said = guard_run(gh_runs, 3, 42)
    req = sent[-1]
    check(skip and out_file == "skip=true\n" and "#41" in said and "no Apify call, no commit" in said
          and req.full_url.endswith("/repos/someone/lausanne-events/actions/workflows/update.yml/runs?created=%3E%3D2026-12-04&per_page=100")
          and req.get_header("Authorization") == "Bearer fake-gh-token" and "fake-gh-token" not in said,
          "the 09:47 run after a 05:17 run: asks the GitHub API (mocked), then skip=true (green, nothing done)")
    skip, out_file, said = guard_run(gh_runs[:1], 2, 41)
    check(not skip and out_file == "skip=false\n", "the day's first run goes on (skip=false)")
    skip, out_file, said = guard_run(OSError("network down"), 3, 42)
    check(not skip and out_file == "skip=false\n" and "::warning::" in said,
          "GitHub API unreachable: the normal run goes on, with a warning (a possible second run beats a missed day)")
    check('cron: "47 9 */3 * *"' in wf and "if: github.event_name == 'schedule'" in wf and "actions: read" in wf
          and "python3 ci_guard.py" in wf and "GITHUB_TOKEN: ${{ github.token }}" in wf and "needs: guard" in wf
          and "if: ${{ !cancelled() && needs.guard.outputs.skip != 'true' }}" in wf,
          "update.yml: second schedule 09:47 UTC; scheduled runs pass the guard first; manual runs always run")

    print("Weekly carousel (share.py)")
    from PIL import Image
    check(share.week_start(date(2026, 11, 29)) == date(2026, 11, 30)
          and share.week_start(date(2026, 11, 30)) == date(2026, 11, 30)
          and share.week_start(date(2026, 12, 2)) == date(2026, 12, 7),
          "week: made on Sunday -> Monday to Sunday from the next day; on a Monday -> that week; mid-week -> next Monday")
    check(share.week_range(date(2026, 12, 7)) == "7–13 déc." and
          share.week_range(date(2026, 11, 30)) == "30 nov. – 6 déc.", "week dates: '7–13 déc.', '30 nov. – 6 déc.'")

    def sev(i, day, title=None, time="18:00", org="club", **kw):
        e = {"id": i, "title": title or f"Event {i}", "date": day, "start_time": time, "end_date": None,
             "venue": "BC 01", "is_free": None, "unconfirmed": False, "category": "talk", "also_posted_by": [],
             "organizer": {"handle": org, "name": org.capitalize(), "campus": "EPFL",
                           "instagram": f"https://www.instagram.com/{org}/"}}
        e.update(kw)
        return e
    MON = date(2026, 12, 7)
    evs = [sev(1, "2026-12-06"), sev(2, "2026-12-07", time="20:00"), sev(3, "2026-12-07", time="09:00"),
           sev(4, "2026-12-13", time=None), sev(5, "2026-12-14"),
           sev(6, "2026-11-20", end_date="2027-01-10", title="Expo"),
           sev(7, "2026-11-20", end_date="2026-12-06", title="Over"),
           sev(8, "2026-12-09", end_date="2026-12-20", title="Festival")]
    days, ongoing = share.week_events(evs, MON)
    on = {d.isoformat(): [e["id"] for e in es] for d, es in days}
    listed = [i for ids in on.values() for i in ids]
    check(len(days) == 7 and days[0][0] == MON and days[-1][0] == date(2026, 12, 13)
          and on["2026-12-07"] == [3, 2] and on["2026-12-13"] == [4] and on["2026-12-09"] == [8]
          and 1 not in listed and 5 not in listed and [e["id"] for e in ongoing] == [6],
          "week window is Monday-Sunday, by time in a day; started earlier and still running -> 'En cours'")
    check(share.card(evs[7])["until"] == "jusqu’au 20 déc.",
          "an event of several days that starts this week is on its first day, with 'jusqu'au ...'")

    six = share.plan([sev(200 + i, "2026-12-10", org=f"c{i}") for i in range(6)], MON)
    check([len(s["cards"]) for s in six if s["kind"] == "day"] == [6], "6 events with short titles fit on one slide")
    busy = [sev(100 + i, "2026-12-08", org=f"club{i}",
                title=f"A fairly long event title number {i} that needs two lines on the slide") for i in range(8)]
    slides = share.plan(busy, MON)
    dayslides = [s for s in slides if s["kind"] == "day"]
    check([s["kind"] for s in slides] == ["cover", "day", "day", "end"]
          and all(s["day"] == date(2026, 12, 8) for s in dayslides)
          and [(s["part"], s["parts"]) for s in dayslides] == [(1, 2), (2, 2)]
          and all(len(s["cards"]) <= share.MAX_PER_SLIDE for s in dayslides)
          and [c["e"]["id"] for s in dayslides for c in s["cards"]] == [e["id"] for e in busy],
          "a busy day continues on a second slide (6 events at most each; none lost or repeated)")

    out = tmp / "share"
    gen = "2026-12-06T15:00:00+00:00"
    empty = share.build({"events": [sev(1, "2026-11-01")], "generated_at": gen}, MON, out, "leplan.lausanne")
    check([s["kind"] for s in empty["slides"]] == ["cover", "empty"]
          and [p.name for p in empty["files"]] == ["01.png", "02.png"]
          and all(Image.open(p).size == (1080, 1350) for p in empty["files"])
          and "rien d'annoncé" in empty["caption"] and "Organisateurs" not in empty["caption"],
          "empty week: cover + 'nothing announced yet' slide (1080x1350 PNGs), no tags")

    tagged = [sev(1, "2026-12-07", org="agepoly", is_free=True), sev(2, "2026-12-08", org="AGEPoly"),
              sev(3, "2026-12-09", org="barsatellite", also_posted_by=[
                  {"handle": "agepoly", "name": "AGEPoly"}, {"handle": "clicepfl", "name": "CLIC"}]),
              sev(4, "2026-12-10", org="leplan.lausanne", unconfirmed=True),
              sev(5, "2026-11-01", end_date="2027-01-01", org="musee"),
              sev(6, "2026-12-11", org="grange_unil", title="Soirée \U0001f389 Karaoké",
                  organizer={"handle": "grange_unil", "name": "Grange de Dorigny", "campus": "UNIL",
                             "logo": "logos/grange_unil.jpg"})]
    res = share.build({"events": tagged, "generated_at": gen}, MON, out, "leplan.lausanne")
    cap = res["caption"]
    bullets = [x for x in cap.splitlines() if x.startswith("• ")]
    check(bullets == ["• Lundi 18:00 · Event 1 (@agepoly)", "• Mardi 18:00 · Event 2",
                      "• Mercredi 18:00 · Event 3 (@barsatellite)", "• Vendredi 18:00 · Soirée Karaoké (@grange_unil)"],
          "caption: 3-5 highlights (day + time + title, emoji left out), each organiser @mentioned once; "
          "unconfirmed events never among them")
    check("Organisateurs" not in cap and re.findall(r"@[\w.]+", cap) == ["@agepoly", "@barsatellite", "@grange_unil"],
          "caption: no list of every organiser, only the highlights' organisers are @mentioned")
    many = [sev(300 + i, (MON + timedelta(days=i)).isoformat(), org=f"club{i}") for i in range(7)]
    check(len(re.findall(r"@[\w.]+", share.make_caption(share.plan(many, MON), MON))) == share.MAX_MENTIONS == 5,
          "caption: 5 @mentions at most, even with events on every day")
    check(res["tags"] == [[], ["agepoly"], [], ["barsatellite", "clicepfl"], [], ["grange_unil"], ["musee"], []]
          and not res["left"],
          "slides: each organiser to tag once per carousel (co-posters too, any letter case), on the first slide "
          "it's on; never the page's own account; none on the cover or the last slide")
    crowd = [sev(400, "2026-12-07", org="a0", also_posted_by=[{"handle": f"a{i}"} for i in range(1, 25)]),
             sev(401, "2026-12-08", org="a24", also_posted_by=[{"handle": "a1"}, {"handle": "a22"}])]
    tags, left = share.slide_tags(share.plan(crowd, MON))
    check(tags[1] == [f"a{i}" for i in range(20)] and tags[2] == ["a24", "a22"] and left == ["a20", "a21", "a23"],
          "slides: 20 tags at most a slide; one that doesn't fit goes on its next slide, else it's reported")
    fresh = share.refresh_organisers([sev(500, "2026-12-07", org="agepoly",
                                          organizer={"handle": "agepoly", "name": "agepoly", "campus": ""})])
    check(fresh[0]["organizer"]["name"] == "AGEPoly" and fresh[0]["organizer"]["campus"] == "EPFL"
          and fresh[0]["organizer"]["logo"] == "logos/agepoly.jpg",
          "organiser names, campus and picture come from accounts.txt and docs/logos/ (up to date before the next export)")
    check("Programme complet : lien en bio" in cap and cap.rstrip().endswith(share.HASHTAGS)
          and share.HASHTAGS == "#EPFL #UNIL #Lausanne #vieetudiante #studentlife",
          "caption: 'Programme complet : lien en bio' and the 5 hashtags")
    check([s["kind"] for s in res["slides"]] == ["cover"] + ["day"] * 5 + ["ongoing", "end"]
          and sorted(p.name for p in out.glob("*.png")) == [f"{i:02d}.png" for i in range(1, 9)]
          and (out / "caption.txt").read_text(encoding="utf-8") == cap,
          "slides: cover, one per day with events, 'En cours', 'lien en bio'; caption.txt written")
    page = (out / "week.html").read_text(encoding="utf-8")
    check(all(f'src="{i:02d}.png?v=' in page and f'href="{i:02d}.png" download=' in page for i in range(1, 9))
          and "navigator.clipboard" in page and "noindex" in page,
          "week.html: every slide in order with a download link, the caption and a Copy button")
    items = page.split("<li><img ")[1:]
    check(len(items) == 8 and [it.count('class="copy" data-copy=') for it in items] == [len(t) for t in res["tags"]]
          and 'data-copy="clicepfl"' in items[3] and "Tag on this slide" in items[3] and "Tag on this slide" not in items[0],
          "week.html: under each slide, its organisers to tag, each with a Copy button (bare handle)")
    tue = date(2026, 12, 8)
    (tmp / "ev.json").write_text(json.dumps({"events": tagged, "generated_at": gen}), encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        share.main(["--from", "2026-12-08", "--data", str(tmp / "ev.json"), "--out", str(tmp / "share_tue")])
    p = share.plan(tagged, tue)
    check("Week 8–14 déc. (2026-12-08)" in buf.getvalue() and p[0]["per_day"][0][0] == tue
          and [s["day"] for s in p if s["kind"] == "day"] == [date(2026, 12, d) for d in (8, 9, 10, 11)]
          and [e["id"] for e in share.week_events(tagged, tue)[1]] == [5],
          "--from 2026-12-08: the 7 days from that Tuesday (cover '8–14 déc.'); Monday's event is left out")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            share.main(["--from", "2026-13-01", "--data", str(tmp / "ev.json"), "--out", str(tmp / "share_tue")])
        bad = False
    except SystemExit:
        bad = True
    check(bad, "--from with an impossible date stops with a clear error")
    share.build({"events": [], "generated_at": gen}, MON, out, "leplan.lausanne")
    check(sorted(p.name for p in out.glob("*.png")) == ["01.png", "02.png"],
          "slides left over from a longer week are deleted")
    site = "".join((config.SITE_DIR / f).read_text(encoding="utf-8") for f in ("index.html", "app.js"))
    check("share/" not in site and "week.html" not in site, "the carousel page is not linked from the website")
    swf = (config.ROOT / ".github" / "workflows" / "share.yml").read_text(encoding="utf-8")
    check('cron: "0 15 * * 0"' in swf and "workflow_dispatch:" in swf and "python share.py" in swf
          and "git add -A docs/share/" in swf and "git diff --cached --quiet" in swf
          and swf.index("git pull --rebase") < swf.index("git push"),
          "share.yml: Sundays 15:00 UTC + by hand; commits docs/share/ only if changed; pulls before pushing")
    check("      from:" in swf and "type: string" in swf and 'FROM_DAY: ${{ inputs.from }}' in swf
          and 'python share.py ${FROM_DAY:+--from "$FROM_DAY"}' in swf and all("${{" not in x for x in swf.splitlines() if "python share.py" in x),
          "share.yml: optional 'from' input, passed as --from through an env variable (never pasted into the script)")
    check((config.ROOT / "fonts" / "OFL.txt").is_file() and all((share.FONT_DIR / f).is_file() for f in share.FONTS.values()),
          "the font (Inter, SIL Open Font License) is in the repo")

    print("Website icons and link preview (icons.py)")
    made = icons.make(icons.LOGO, tmp / "icons")
    sizes = {f.name: Image.open(f).size for f in made}
    with Image.open(tmp / "icons" / "favicon.ico") as ico:
        ico_sizes = sorted(ico.info.get("sizes", []))
    check(sizes == {"favicon.ico": (48, 48), "apple-touch-icon.png": (180, 180), "icon-192.png": (192, 192),
                    "icon-512.png": (512, 512), "og-image.png": (1200, 630)}
          and ico_sizes == [(16, 16), (32, 32), (48, 48)],
          "icons.py: favicon.ico (16/32/48), apple-touch-icon 180, Android 192/512, og-image 1200x630")
    def same_picture(a, b):          # pixels, not bytes: PNG compression differs between computers
        from PIL import ImageChops
        with Image.open(a) as x, Image.open(b) as y:
            x, y = x.convert("RGB"), y.convert("RGB")
            return x.size == y.size and max(hi for _, hi in ImageChops.difference(x, y).getextrema()) <= 4
    check(all(same_picture(config.SITE_DIR / f.name, f) for f in made),
          "the icons in docs/ are up to date with leplan-logo-1080.png")
    with Image.open(tmp / "icons" / "og-image.png") as og:
        check(og.getpixel((5, 5)) == og.getpixel((1194, 624)) == Image.open(icons.LOGO).convert("RGB").getpixel((2, 2))
              and (tmp / "icons" / "og-image.png").stat().st_size < 300_000,
              "og-image: the logo widened with its own background colour, under 300 KB (WhatsApp's limit)")
    head = (config.SITE_DIR / "index.html").read_text(encoding="utf-8")
    manifest = json.loads((config.SITE_DIR / "site.webmanifest").read_text(encoding="utf-8"))
    check('href="favicon.ico"' in head and 'href="apple-touch-icon.png"' in head and 'href="site.webmanifest"' in head
          and f'<meta property="og:image" content="{config.SITE_URL}/og-image.png">' in head
          and f'<meta property="og:url" content="{config.SITE_URL}/">' in head
          and f'<link rel="canonical" href="{config.SITE_URL}/">' in head
          and 'property="og:title"' in head and 'name="twitter:card" content="summary_large_image"' in head
          and "data:image/svg" not in head
          and all((config.SITE_DIR / i["src"]).is_file() for i in manifest["icons"]),
          "index.html: favicon, iPhone icon, manifest, canonical and og:image on the official address")

    print("Official address (Cloudflare Pages) and the old one (GitHub Pages)")
    check(config.SITE_URL == "https://leplan-lausanne.pages.dev", "official address: https://leplan-lausanne.pages.dev")
    texts = {f: (config.ROOT / f).read_text(encoding="utf-8")
             for f in ("docs/index.html", "README.md", "CLAUDE.md", "share.py", "docs/app.js", "eventsbot/digest.py")}
    stale = [f for f, t in texts.items() if re.search(r"https?://[\w.-]*github\.io", t)]
    check(not stale, "no link to the old github.io address left (only the redirect's host test)" + (f": {stale}" if stale else ""))
    week_page = (out / "week.html").read_text(encoding="utf-8")
    check(share.REDIRECT in head and head.index(share.REDIRECT) < head.index("<title>") < head.index("app.js")
          and share.REDIRECT in week_page and week_page.index(share.REDIRECT) < week_page.index("<title>")
          and f'href="{config.SITE_URL}/"' in week_page,
          "the same redirect runs first in index.html and week.html; week.html links the official address")
    if node:
        cases = [("jeanmarcfata.github.io", "/lausanne-events/", "?view=month", "#event-12"),
                 ("jeanmarcfata.github.io", "/lausanne-events/share/week.html", "?x=1", ""),
                 ("JeanMarcFata.GitHub.IO", "/lausanne-events", "", ""),
                 ("leplan-lausanne.pages.dev", "/", "?view=month", ""),
                 ("leplan-lausanne.pages.dev", "/lausanne-events/share/week.html", "", ""),
                 ("1a2b3c4d.leplan-lausanne.pages.dev", "/", "", ""),
                 ("github.io.example.com", "/lausanne-events/", "", ""),
                 ("localhost", "/lausanne-events/", "", ""), ("", "/C:/site/index.html", "", "")]
        harness = ("const code = require('fs').readFileSync(0, 'utf8');"
                   "console.log(JSON.stringify(" + json.dumps(cases) + ".map(([hostname, pathname, search, hash]) => {"
                   "let to = null; new Function('location', code)({hostname, pathname, search, hash, "
                   "replace(u) { to = u; }}); return to; })));")
        r = subprocess.run([node, "-e", harness], input=share.REDIRECT_JS, capture_output=True, text=True,
                           encoding="utf-8")
        got = json.loads(r.stdout or "null")
        check(got == [f"{config.SITE_URL}/?view=month#event-12", f"{config.SITE_URL}/share/week.html?x=1",
                      f"{config.SITE_URL}/", None, None, None, None, None, None],
              "redirect: *.github.io/lausanne-events/<path>?<query>#<part> -> the same on pages.dev; never on "
              "pages.dev (previews too), localhost, a file, or a look-alike host" + ("" if got else "\n" + r.stderr))
    else:
        print("  skip redirect test (Node.js not installed)")

    print("Holiday pause (FETCH_PAUSE)")
    xmas = "2026-12-20..2027-01-04"
    check(run.paused(date(2026, 12, 20), xmas) and run.paused(date(2027, 1, 4), xmas)
          and not run.paused(date(2026, 12, 19), xmas) and not run.paused(date(2027, 1, 5), xmas),
          "both ends included: paused 20 Dec - 4 Jan, fetching on 19 Dec and 5 Jan")
    check(run.paused(date(2027, 7, 20), xmas + ", 2027-07-15..2027-08-15") and not run.paused(date(2026, 12, 25), ""),
          "several periods separated by commas; empty = no pause")
    try:
        run.paused(TODAY)
        readable = True
    except ValueError:
        readable = False
    bad = []
    for spec in ("2026-12-20", "2026-12-20..2027-13-04"):
        try:
            run.paused(TODAY, spec)
        except ValueError:
            bad.append(spec)
    check(readable and len(bad) == 2, f"the setting in config.py ({config.FETCH_PAUSE}) is readable; a typo is caught")
    check(0.34 < run.fetch_cost(78) < 0.36, "credit guard estimate: 78 accounts ~ $0.35 (0.27 cents a row, +20%, +$0.10)")

    print("Saving Apify credit")
    c2 = db.connect(":memory:")
    now = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
    db.insert_post(c2, {"id": "a", "owner": "agepoly", "url": "", "posted_at": "2026-12-01T10:00:00+00:00",
                        "caption": "", "image_urls": [], "location": None})
    hs = ["agepoly", "barsatellite", "clicepfl"]
    b, full = run.plan_fetch(c2, hs, now)
    check(len(b) == 1 and b[0][1] == hs and full, "first run fetches every account")
    db.set_meta(c2, "last_fetch_at", "2026-12-08T06:00:00+00:00")
    db.set_meta(c2, "last_full_fetch_at", "2026-12-06T06:00:00+00:00")
    run.remember_accounts(c2, hs)
    b, full = run.plan_fetch(c2, hs, now)
    check(len(b) == 1 and b[0][1] == ["agepoly"] and not full, "normal run: only accounts that posted recently")
    db.set_meta(c2, "last_full_fetch_at", "2026-12-03T06:00:00+00:00")
    b, full = run.plan_fetch(c2, hs, now)
    check(len(b) == 2 and b[1][1] == ["barsatellite", "clicepfl"] and full, "every 6 days: quiet accounts too")
    b, full = run.plan_fetch(c2, hs, now, skip_quiet=True)
    check(len(b) == 1 and b[0][1] == ["agepoly"] and not full,
          "low credit: the quiet-account check can be left out (and stays due)")

    print("New accounts in accounts.txt")
    db.set_meta(c2, "last_full_fetch_at", "2026-12-06T06:00:00+00:00")
    b, full = run.plan_fetch(c2, hs + ["polyjapan", "Zelig.Unil"], now)
    check([x[1] for x in b] == [["agepoly"], ["polyjapan", "Zelig.Unil"]] and not full
          and b[1][2] == now - timedelta(days=config.NEW_ACCOUNT_DAYS),
          f"never-fetched accounts get their own batch of the last {config.NEW_ACCOUNT_DAYS} days (no waiting for the weekly check)")
    b, _ = run.plan_fetch(c2, ["clicepfl", "polyjapan"], now, full_list=False)
    check([x[1] for x in b] == [["clicepfl"], ["polyjapan"]], "same with --start-here / another accounts file")
    c5 = db.connect(":memory:")                       # a database from before known accounts were tracked
    db.insert_post(c5, {"id": "p", "owner": "AGEPoly", "url": "", "posted_at": "2026-12-01T10:00:00+00:00",
                        "caption": "", "image_urls": [], "location": None})
    db.set_meta(c5, "last_fetch_at", "2026-12-08T06:00:00+00:00")
    check(run.known_accounts(c5) == {"agepoly"} and run.known_accounts(db.connect(":memory:")) == set(),
          "older database: accounts it has posts from count as known; a new database knows none")

    calls, fail = [], []
    real_scraper = fetch.run_scraper

    def fake_scraper(handles, since, max_items=None, **kw):
        calls.append((list(handles), since))
        if fail and (fail[0] == "all" or fail[0] in handles):
            raise fetch.FetchError("Apify is down")
        return []
    fetch.run_scraper = fake_scraper
    try:
        c4 = db.connect(":memory:")
        acc = tmp / "accounts_test.txt"
        args = argparse.Namespace(start_here=False, accounts=str(acc), days=None)
        acc.write_text("agepoly\nbarsatellite\n", encoding="utf-8")
        outage = run.do_fetch(c4, args)
        check(json.loads(db.get_meta(c4, "known_accounts")) == ["agepoly", "barsatellite"] and outage is None,
              "known accounts kept in the meta table after a fetch")
        acc.write_text("agepoly\nbarsatellite\nPolyJapan\n", encoding="utf-8")
        fail.append("all")
        outage = run.do_fetch(c4, args)
        check(calls[-1][0] == ["PolyJapan"] and "polyjapan" not in json.loads(db.get_meta(c4, "known_accounts")),
              "a failed fetch doesn't mark the account as known (it's tried again next run)")
        check(outage and "all 2 fetch batch(es) failed" in outage, "every fetch batch failed: reported as an Apify outage")
        fail.clear()
        run.do_fetch(c4, args)
        since = datetime.strptime(calls[-1][1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - since
        check(calls[-1][0] == ["PolyJapan"] and timedelta(days=13.9) < age < timedelta(days=14.1)
              and "polyjapan" in json.loads(db.get_meta(c4, "known_accounts")),
              "run.py: new account fetched for 14 days, then remembered")

        db.insert_post(c4, {"id": "recent", "owner": "agepoly", "url": "", "caption": "", "image_urls": [],
                            "posted_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), "location": None})
        acc.write_text("agepoly\nbarsatellite\nPolyJapan\nZelig.Unil\n", encoding="utf-8")
        fail[:] = ["Zelig.Unil"]
        last, n = db.get_meta(c4, "last_fetch_at"), len(calls)
        outage = run.do_fetch(c4, args)
        check([c[0] for c in calls[n:]] == [["agepoly", "barsatellite", "PolyJapan"], ["Zelig.Unil"]] and outage is None
              and db.get_meta(c4, "last_fetch_at") == last,
              "one batch failing next to a working one is a blip: no alarm, its period is fetched again next run")

        # the whole run.py with Apify down: stored posts still read, then ::error:: and exit code 1
        c8 = db.connect(":memory:")
        db.insert_post(c8, {"id": "waiting", "owner": "agepoly", "url": "", "posted_at": POSTED, "caption": "Hello",
                            "image_urls": [], "location": None})
        real_connect, real_extract, real_argv = db.connect, extract.extract_post, sys.argv
        db.connect = lambda *a, **k: c8
        extract.extract_post = lambda row, stats=None: real_extract(
            row, model_call=lambda i, p, model=None: '{"is_event_post": false, "events": []}',
            image_loader=lambda u: [], stats=stats)
        sys.argv = ["run.py", "--accounts", str(acc)]

        def run_main():
            buf, code = io.StringIO(), 0
            with contextlib.redirect_stdout(buf):
                try:
                    run.main()
                except SystemExit as e:
                    code = e.code
            return code, buf.getvalue().strip().splitlines()
        try:
            fail[:] = ["all"]
            code, lines = run_main()
            check(code == 1 and lines[-1].startswith("::error::Apify could not be reached")
                  and c8.execute("SELECT processed FROM posts WHERE id = 'waiting'").fetchone()[0] == 1,
                  "Apify down for every batch: run.py still reads stored posts, then prints ::error:: and exits with 1")
            fail.clear()
            code, lines = run_main()
            check(code == 0 and not any("::error::" in x for x in lines), "Apify back: the run ends green")

            def waiting(pid):
                db.insert_post(c8, {"id": pid, "owner": "agepoly", "url": "", "posted_at": POSTED, "caption": "Hi",
                                    "image_urls": [], "location": None})
                return lambda: c8.execute("SELECT processed FROM posts WHERE id = ?", (pid,)).fetchone()[0] == 1

            today = datetime.now(timezone.utc).date()
            real_pause = config.FETCH_PAUSE
            try:
                config.FETCH_PAUSE = f"{today - timedelta(days=1)}..{today + timedelta(days=1)}"
                read = waiting("in-pause")
                n, apify.calls[:] = len(calls), []
                sys.argv = ["run.py", "--accounts", str(acc), "--scheduled"]
                code, lines = run_main()
                check(code == 0 and len(calls) == n and not apify.calls and read()
                      and any("Holiday pause" in x for x in lines),
                      "holiday pause: a scheduled run makes no Apify call (not even the credit check), "
                      "still reads stored posts, ends green")
                sys.argv = ["run.py", "--accounts", str(acc)]
                n = len(calls)
                code, lines = run_main()
                check(code == 0 and len(calls) > n, "a manual run during the pause still fetches")
                config.FETCH_PAUSE = f"{today + timedelta(days=1)}..{today + timedelta(days=9)}"
                sys.argv = ["run.py", "--accounts", str(acc), "--scheduled"]
                n = len(calls)
                code, lines = run_main()
                check(code == 0 and len(calls) > n, "a scheduled run outside the pause fetches")
            finally:
                config.FETCH_PAUSE = real_pause

            sys.argv = ["run.py", "--accounts", str(acc)]
            apify.used = 4.95                                   # $0.05 left
            read, last, n = waiting("low-credit"), db.get_meta(c8, "last_fetch_at"), len(calls)
            code, lines = run_main()
            check(code == 1 and len(calls) == n and read() and db.get_meta(c8, "last_fetch_at") == last
                  and lines[-1].startswith("::error::Apify credit too low: $0.05 left"),
                  "credit too low: no Apify run, stored posts still read, then '::error::Apify credit too low: "
                  "$0.05 left' and exit 1 (GitHub emails you)")
            check("renews on 27 Dec 2026" in lines[-1], "...and it says when the credit renews")
            apify.used, apify.fail = 1.0, 503                   # the credit can't be checked
            n = len(calls)
            code, lines = run_main()
            check(code == 0 and len(calls) > n and any("Couldn't check the Apify credit" in x for x in lines),
                  "credit can't be checked: fetches anyway (on the free plan Apify stops by itself at its limit)")
            apify.fail = None
            n = len(calls)
            code, lines = run_main()
            check(code == 0 and len(calls) > n and any("Apify credit left this billing period: $4.00" in x for x in lines),
                  "enough credit: fetches as usual (and says how much is left)")

            # credit enough for the active accounts, not for the check of quiet accounts (main accounts.txt only)
            root = tmp / "root"
            root.mkdir()
            quiet = [f"quiet{i:02d}" for i in range(30)]
            (root / "accounts.txt").write_text("".join(h + "\n" for h in ["agepoly"] + quiet), encoding="utf-8")
            c9, now9 = db.connect(":memory:"), datetime.now(timezone.utc).replace(microsecond=0)
            db.insert_post(c9, {"id": "recent9", "owner": "agepoly", "url": "", "caption": "", "image_urls": [],
                                "posted_at": (now9 - timedelta(days=2)).isoformat(), "location": None})
            db.set_meta(c9, "last_fetch_at", (now9 - timedelta(days=3)).isoformat())
            db.set_meta(c9, "last_full_fetch_at", (now9 - timedelta(days=7)).isoformat())   # the check is due
            run.remember_accounts(c9, ["agepoly"] + quiet)
            real_root = config.ROOT
            config.ROOT, db.connect = root, (lambda *a, **k: c9)
            sys.argv = ["run.py", "--accounts", str(root / "accounts.txt")]
            try:
                check(run.fetch_cost(1) < 0.15 < run.fetch_cost(31), "(scenario: $0.15 covers 1 account, not 31)")
                apify.used = 5.0 - 0.15
                n, last, last_full = len(calls), db.get_meta(c9, "last_fetch_at"), db.get_meta(c9, "last_full_fetch_at")
                code, lines = run_main()
                check(code == 0 and [c[0] for c in calls[n:]] == [["agepoly"]]
                      and db.get_meta(c9, "last_fetch_at") != last and db.get_meta(c9, "last_full_fetch_at") == last_full,
                      "credit for the active accounts only: they're fetched, the quiet-account check is skipped "
                      "(still due next run), the run stays green")
                summary = lines[next(i for i, x in enumerate(lines) if x.startswith("3/3 Done")):]
                check(any(x.startswith("::warning::Apify credit low: $0.15 left") and "Skipped only the check of quiet" in x
                          for x in summary), "...and the run summary says so (a GitHub warning, no failure email)")
                apify.used = 5.0 - 0.05
                n = len(calls)
                code, lines = run_main()
                check(code == 1 and len(calls) == n and "even the active accounts alone need about $0.10" in lines[-1]
                      and lines[-1].startswith("::error::Apify credit too low: $0.05 left"),
                      "not even enough for the active accounts: no fetch at all, run ends red")
                apify.used = 1.0
                n = len(calls)
                code, lines = run_main()
                check(code == 0 and [c[0] for c in calls[n:]] == [["agepoly"], quiet]
                      and db.get_meta(c9, "last_full_fetch_at") != last_full
                      and not any("::warning::" in x for x in lines),
                      "credit back: the skipped quiet-account check runs at the next run")
            finally:
                config.ROOT = real_root
        finally:
            db.connect, extract.extract_post, sys.argv = real_connect, real_extract, real_argv
    finally:
        fetch.run_scraper = real_scraper

    many = [f"club{i:02d}" for i in range(95)]
    b, _ = run.plan_fetch(c2, hs + many, now)
    groups = [x for x in b if "new account" in x[0]]
    check([len(x[1]) for x in groups] == [40, 40, 15] and sum((x[1] for x in groups), []) == many
          and all(x[2] == now - timedelta(days=config.NEW_ACCOUNT_DAYS) for x in groups)
          and all(len(x[1]) * config.POSTS_PER_ACCOUNT <= config.MAX_POSTS_PER_RUN for x in groups)
          and "group 1/3" in groups[0][0],
          "95 new accounts fetched in groups of 40, each under the row cap (no posts silently dropped)")

    check(run.out_of_time(0, 38, now=38 * 60 + 1) and not run.out_of_time(0, 38, now=37 * 60)
          and not run.out_of_time(0, None, now=10 ** 6), "--max-minutes: reading stops once the time budget is used")

    print("Private accounts / handles that don't exist")
    # Rows exactly as the real scraper returned them (run of 28 Nov): with a date limit a quiet public
    # account and a private one both come back as "no_items"; without one, the public account's latest
    # post comes back, often a collab post OWNED BY ANOTHER ACCOUNT (only inputUrl says which account was
    # asked); a private account may answer "restricted_page" (with a collab post next to it); requests can
    # be blocked; some accounts get no row at all.
    private, scrapes = {"privclub"}, []

    def url(h):
        return f"https://www.instagram.com/{h}"

    def fake_apify(handles, since, posts_per_account=None, max_items=None, skip_pinned=True):
        scrapes.append({"handles": list(handles), "since": since, "per": posts_per_account, "max": max_items,
                        "pinned_skipped": skip_pinned})
        empty_row = {"error": "no_items", "errorDescription": "Empty or private data for provided input",
                     "requestErrorMessages": []}
        rows = []
        for h in handles:
            post = {"id": f"{h}-{len(scrapes)}", "shortCode": f"S{h}{len(scrapes)}", "inputUrl": url(h),
                    "ownerUsername": h, "timestamp": "2026-11-01T12:00:00.000Z", "caption": "hi", "type": "Image"}
            if h == "typo_club":
                rows.append({"url": url(h), "username": h, "error": "not_found", "errorDescription": "Profile does not exist"})
            elif h == "silentclub" and not since:
                pass                                                        # no row at all
            elif h in private or (since and h in ("quietclub", "lockedclub", "blockedclub", "silentclub")):
                rows.append(dict(empty_row, url=url(h), inputUrl=url(h)))
            elif h == "quietclub":
                rows.append(dict(post, ownerUsername="otherclub"))           # collab post, another owner
            elif h == "lockedclub":
                rows.append(dict(post, ownerUsername="otherclub"))
                rows.append({"url": "https://www.instagram.com/p/X/", "username": h, "error": "restricted_page",
                             "errorDescription": "Restricted access, only partial data available. Reason: The account is private."})
            elif h == "blockedclub":
                rows.append(dict(empty_row, url=url(h), inputUrl=url(h), requestErrorMessages=["Error: Request got blocked."]))
            else:
                rows.append(post)
        return rows
    fetch.run_scraper = fake_apify
    try:
        c6 = db.connect(":memory:")
        acc = tmp / "accounts_private.txt"
        acc.write_text("agepoly\nquietclub\nprivclub\nlockedclub\nblockedclub\nsilentclub\ntypo_club\n", encoding="utf-8")
        args = argparse.Namespace(start_here=False, accounts=str(acc), days=None)
        run.do_fetch(c6, args)
        checks = run.account_checks(c6)
        probe = scrapes[-1]
        check(len(scrapes) == 2 and probe["handles"] == ["blockedclub", "lockedclub", "privclub", "quietclub", "silentclub"]
              and probe["since"] is None and probe["per"] == 1 and probe["max"] >= 5 and probe["pinned_skipped"] is False,
              "accounts that came back empty are checked once more: no date limit, 1 post each, pinned allowed")
        check({h: c["seen"] for h, c in checks.items()} == {"privclub": "private", "lockedclub": "private",
                                                           "quietclub": "public", "typo_club": "not_found"},
              "private ('empty' or 'The account is private'), quiet public, non-existent: told apart, in the meta table")
        check(checks["quietclub"]["seen"] == "public", "a collab post owned by another account still proves the account is public")
        check("blockedclub" not in checks and "silentclub" not in checks,
              "a blocked request or no answer decides nothing (asked again next run)")
        unclear = lambda: json.loads(db.get_meta(c6, "unclear_runs") or "{}")   # noqa: E731
        check(unclear() == {"blockedclub": 1, "silentclub": 1}, "...but it is counted (1st run with no clear answer)")
        check(c6.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 1,
              "the check's post isn't stored (it would be an old post)")
        check({"privclub", "lockedclub", "typo_club"} <= run.known_accounts(c6),
              "a private account counts as known (no 14-day new-account fetch again)")
        report = "\n".join(run.hidden_report(c6, fetch.load_accounts(acc)))
        check(all(f"@{h}" in report for h in ("privclub", "lockedclub", "typo_club"))
              and not any(f"@{h}" in report for h in ("quietclub", "blockedclub", "silentclub", "agepoly")),
              "end of run: list of private / not-found accounts to contact")
        n = len(scrapes)
        run.do_fetch(c6, args)
        later = scrapes[n:]
        check(not any(h in s["handles"] for s in later for h in ("privclub", "lockedclub", "typo_club"))
              and later[-1]["handles"] == ["blockedclub", "silentclub"],
              "next runs skip them, don't re-check the quiet public one, ask the unclear ones again")
        check(unclear() == {"blockedclub": 2, "silentclub": 2} and "blockedclub" not in run.hidden_accounts(c6),
              f"2nd run with no clear answer: still asked (treated as private after {config.UNCLEAR_RUNS})")

        old = (datetime.now(timezone.utc) - timedelta(days=config.PRIVATE_RECHECK_DAYS + 1)).isoformat()
        checks = run.account_checks(c6)
        checks["privclub"]["at"] = old
        db.set_meta(c6, "account_checks", json.dumps(checks))
        private.clear()                               # privclub went public in the meantime
        db.set_meta(c6, "unclear_runs", json.dumps(dict(unclear(), privclub=2)))
        n = len(scrapes)
        run.do_fetch(c6, args)
        later = scrapes[n:]
        check(later[0]["handles"] == ["privclub"] and later[0]["since"] is None
              and any(s["handles"] == ["privclub"] and s["since"] for s in later[1:])
              and run.account_checks(c6)["privclub"]["seen"] == "public",
              f"re-checked after {config.PRIVATE_RECHECK_DAYS} days; public again, so its last 14 days are fetched in the same run")
        checks = run.account_checks(c6)
        check(all(checks[h]["seen"] == "private" and checks[h]["how"] == "unclear" for h in ("blockedclub", "silentclub"))
              and unclear() == {}, f"no clear answer {config.UNCLEAR_RUNS} runs in a row: treated as private "
              "(and a clear answer, here privclub's, ends a streak)")
        report = run.hidden_report(c6, fetch.load_accounts(acc))
        check(any("no clear answer" in x and "@blockedclub" in x and "@silentclub" in x for x in report)
              and not any("make the account public" in x and "@blockedclub" in x for x in report),
              "end of run: they're listed apart from the surely private ones")

        checks = run.account_checks(c6)                # a 'private' saved by the first version (no 'how')
        checks["lockedclub"] = {"seen": "private", "at": datetime.now(timezone.utc).isoformat()}
        db.set_meta(c6, "account_checks", json.dumps(checks))
        n = len(scrapes)
        run.do_fetch(c6, args)
        check(scrapes[n]["handles"] == ["lockedclub"] and scrapes[n]["since"] is None
              and run.account_checks(c6)["lockedclub"].get("how") == "restricted",
              "private marks from the first version (28 Nov) are checked again right away")
        check(not any(h in s["handles"] for s in scrapes[n:] for h in ("blockedclub", "silentclub")),
              "the no-clear-answer ones are skipped now")
        checks = run.account_checks(c6)
        for h in ("blockedclub", "silentclub"):
            checks[h]["at"] = old
        db.set_meta(c6, "account_checks", json.dumps(checks))
        n = len(scrapes)
        run.do_fetch(c6, args)
        check(scrapes[n]["handles"] == ["blockedclub", "silentclub"] and scrapes[n]["since"] is None
              and unclear() == {"blockedclub": 1, "silentclub": 1},
              f"...and re-checked after {config.PRIVATE_RECHECK_DAYS} days like the other private ones")
    finally:
        fetch.run_scraper = real_scraper

    print("Apify hiccups (a 502 must not crash the run)")

    class FakeResponse:
        def __init__(self, status, data=None):
            self.status_code, self._data = status, data
            self.text = "<html>Bad Gateway</html>" if status >= 400 else json.dumps(data)

        def json(self):
            return self._data

    class FakeApi:
        """Stands in for the requests session. GETs are answered from a script: an HTTP status (an error
        answer), an exception (raised), or None / nothing left (a normal answer)."""
        def __init__(self, script=(), start=None):
            self.script, self.start, self.posts, self.gets = list(script), start, 0, []

        def post(self, url, **kw):
            self.posts += 1
            if isinstance(self.start, Exception):
                raise self.start
            if self.start:
                return FakeResponse(self.start)
            return FakeResponse(201, {"data": {"id": "run1", "defaultDatasetId": "ds1", "status": "READY"}})

        def get(self, url, **kw):
            self.gets.append(url.split("/v2/", 1)[1])
            step = self.script.pop(0) if self.script else None
            if isinstance(step, Exception):
                raise step
            if step:
                return FakeResponse(step)
            if "/actor-runs/" in url:
                return FakeResponse(200, {"data": {"status": "SUCCEEDED"}})
            return FakeResponse(200, [{"id": "p1"}])

    waits = []
    real_session, real_sleep, real_token = fetch.session, fetch.sleep, config.APIFY_TOKEN
    fetch.sleep, config.APIFY_TOKEN = waits.append, "fake-token"   # no waiting, no real key

    def scrape(api):
        fetch.session = api
        waits.clear()
        try:
            return fetch.run_scraper(["agepoly"], "2026-11-20")
        except fetch.FetchError as e:
            return e
    try:
        api = FakeApi([502, 502])
        out = scrape(api)
        check(out == [{"id": "p1"}] and api.posts == 1 and api.gets[:3] == ["actor-runs/run1"] * 3 and waits == [5, 10],
              "502 twice, then fine: results returned; the SAME run is polled again (only one run started)")
        api = FakeApi([502] * 6)
        out = scrape(api)
        check(isinstance(out, fetch.FetchError) and api.posts == 1 and len(api.gets) == 6
              and waits == [5, 10, 20, 40] + [60] and all(x in str(out) for x in ("502", "run1", "Apify console")),
              "502 every time: FetchError after 6 tries, waiting 5/10/20/40/60 s (message: status, run id, console)")
        api = FakeApi([requests.ConnectionError("connection reset"), requests.Timeout("read timed out")])
        out = scrape(api)
        check(out == [{"id": "p1"}] and api.posts == 1 and waits == [5, 10], "lost connection / timeout: tried again")
        api = FakeApi([None, 503])
        out = scrape(api)
        check(out == [{"id": "p1"}] and api.gets == ["actor-runs/run1", "datasets/ds1/items", "datasets/ds1/items"],
              "downloading the results is tried again too")
        api = FakeApi([404])
        out = scrape(api)
        check(isinstance(out, fetch.FetchError) and len(api.gets) == 1 and not waits,
              "a real error (404) isn't tried again: FetchError at once")
        for start, what in ((502, "502"), (requests.ConnectionError("down"), "no connection")):
            api = FakeApi(start=start)
            out = scrape(api)
            check(isinstance(out, fetch.FetchError) and api.posts == 1 and not api.gets and not waits,
                  f"starting the run fails ({what}): FetchError, POST sent only once (a retry could bill two runs)")
    finally:
        fetch.session, fetch.sleep, config.APIFY_TOKEN = real_session, real_sleep, real_token

    print("Profile pictures (logos.py)")
    from PIL import Image

    def picture(size, fmt="PNG", mode="RGB", color=(200, 30, 30)):
        b = io.BytesIO()
        Image.new(mode, size, color).save(b, fmt)
        return b.getvalue()

    def shape(p):
        with Image.open(p) as im:
            return im.format, im.size

    class FakePictures:                                  # stands in for the picture downloads
        def get(self, url, timeout=None):
            r = FakeResponse(200 if "cdn.example" in url else 404)
            r.content = picture((150, 150), fmt="JPEG") if r.status_code == 200 else b""
            return r

    def run_logos(*argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            logos.main(list(argv))
        return buf.getvalue()

    asked = []

    def fake_profiles(handles):                         # rows as the real profile scraper returns them
        asked.append(list(handles))
        rows = []
        for h in handles:
            if h == "typo_club":
                rows.append({"url": f"https://www.instagram.com/{h}", "username": h, "error": "not_found",
                             "errorDescription": "Profile does not exist"})
            elif h == "nopic":
                rows.append({"username": h, "inputUrl": f"https://www.instagram.com/{h}", "private": False})
            elif h != "silentclub":                       # silentclub: no row at all
                rows.append({"username": h, "inputUrl": f"https://www.instagram.com/{h}", "private": h == "privclub",
                             "profilePicUrlHD": f"https://cdn.example/{h}_hd.jpg",
                             "profilePicUrl": f"https://cdn.example/{h}.jpg", "biography": "not kept",
                             "fullName": f"{h.capitalize()} Lausanne"})
        return rows, {"id": "run9", "usageTotalUsd": 0.0123}

    ld = tmp / "logos"
    ld.mkdir()
    saved_attrs = (config.LOGO_DIR, logos.ACCOUNTS, logos.OPTOUT, logos.run_profiles, logos.http, logos.sleep)
    config.LOGO_DIR, logos.ACCOUNTS, logos.OPTOUT = ld, tmp / "logo_accounts.txt", tmp / "logos_optout.txt"
    logos.run_profiles, logos.http, logos.sleep = fake_profiles, FakePictures(), lambda s: None
    try:
        logos.ACCOUNTS.write_text("agepoly\nbarsatellite\nClicEPFL\ngrange_unil\nlauzhack\nnewclub\nprivclub\n"
                                  "typo_club\nsilentclub\nnopic\n", encoding="utf-8")
        logos.OPTOUT.write_text("# asked us to remove it\n@lauzhack\n", encoding="utf-8")
        mine = picture((96, 96), fmt="JPEG", color=(10, 120, 10))           # added by hand, already 96x96
        (ld / "agepoly.jpg").write_bytes(mine)
        (ld / "barsatellite.png").write_bytes(picture((300, 200), mode="RGBA", color=(0, 0, 255, 0)))
        (ld / "ClicEPFL.webp").write_bytes(picture((500, 500), fmt="WEBP"))
        (ld / "grange_unil.jpg").write_bytes(picture((200, 300), fmt="JPEG"))
        (ld / "lauzhack.jpg").write_bytes(mine)
        (ld / "notes.txt").write_text("not a picture", encoding="utf-8")

        out = run_logos("--tidy")
        check(not asked, "--tidy makes no Apify call")
        check(shape(ld / "barsatellite.jpg") == ("JPEG", (96, 96)) and not (ld / "barsatellite.png").exists()
              and shape(ld / "grange_unil.jpg") == ("JPEG", (96, 96)),
              "--tidy: a dropped .png (300x200) and a big .jpg become <handle>.jpg, 96x96 JPEG")
        with Image.open(ld / "barsatellite.jpg") as im:
            check(min(im.getpixel((48, 48))) > 240, "--tidy: transparent parts of a .png come out white")
        names = {p.name for p in ld.iterdir()}
        check("clicepfl.jpg" in names and "ClicEPFL.webp" not in names and shape(ld / "clicepfl.jpg")[1] == (96, 96),
              "--tidy: a .webp named with capitals becomes <handle in lower case>.jpg")
        check((ld / "agepoly.jpg").read_bytes() == mine, "--tidy leaves a picture already at 96x96 JPEG as it is")
        check(not (ld / "lauzhack.jpg").exists() and "@lauzhack" in out,
              "logos_optout.txt: the picture of an account in it is deleted")
        check((ld / "notes.txt").exists(), "--tidy ignores files that aren't pictures")
        before = {p.name: p.read_bytes() for p in ld.iterdir()}
        out = run_logos("--tidy")
        check({p.name: p.read_bytes() for p in ld.iterdir()} == before and "Converted" not in out,
              "--tidy a second time changes nothing (the workflow then has nothing to commit)")
        (ld / "dup.png").write_bytes(picture((50, 50)))
        (ld / "dup.webp").write_bytes(picture((50, 50), fmt="WEBP"))
        out = run_logos("--tidy")
        check((ld / "dup.png").exists() and (ld / "dup.webp").exists() and not (ld / "dup.jpg").exists()
              and "keep only one" in out, "two pictures dropped for one account: neither is touched, it says so")
        (ld / "dup.png").unlink()
        (ld / "dup.webp").unlink()

        out = run_logos()
        check(asked == [["newclub", "privclub", "typo_club", "silentclub", "nopic"]],
              "Apify is only asked about accounts with no picture yet, never about opted-out ones")
        check(shape(ld / "newclub.jpg") == ("JPEG", (96, 96)) and shape(ld / "privclub.jpg") == ("JPEG", (96, 96))
              and "1 of them from private accounts" in out, "pictures saved as 96x96 JPEG, private accounts included")
        check((ld / "agepoly.jpg").read_bytes() == mine, "a picture added by hand is never overwritten")
        check(not logos.save_new(ld / "agepoly.jpg", b"new") and (ld / "agepoly.jpg").read_bytes() == mine,
              "save_new() refuses to replace an existing file")
        check({p.name for p in ld.iterdir()} == {"agepoly.jpg", "barsatellite.jpg", "clicepfl.jpg", "grange_unil.jpg",
                                                  "newclub.jpg", "privclub.jpg", "notes.txt"}
              and not any(b"cdn.example" in p.read_bytes() or b"instagram" in p.read_bytes() for p in ld.iterdir()),
              "only <handle>.jpg pictures are written: no Instagram links stored anywhere")
        check("@typo_club: not found" in out and "@silentclub: no answer" in out and "@nopic: no profile picture" in out
              and "$0.0123" in out, "end of run: accounts that got no picture (and why), and the run's cost")
        check('@newclub: Instagram name "Newclub Lausanne"' in out and "not kept" not in out,
              "the log shows each new account's Instagram name (for accounts.txt), not its biography")
        n = len(asked)
        run_logos()
        check(asked[n:] == [["typo_club", "silentclub", "nopic"]], "the next run only asks about the ones still missing")

        data = export.build(con, today=THU - timedelta(days=1))
        orgs = [e["organizer"] for e in data["events"]] + [a for e in data["events"] for a in e["also_posted_by"]]
        logo = {o["handle"]: o.get("logo") for o in orgs}
        check(logo["grange_unil"] == "logos/grange_unil.jpg" and logo["agepoly"] == "logos/agepoly.jpg"
              and logo["esn_epfl_unil"] is None
              and all(("logo" in o) == (ld / f"{o['handle'].lower()}.jpg").exists() for o in orgs),
              "export.py: organizer gets \"logo\": \"logos/<handle>.jpg\" only when that file exists")
    finally:
        (config.LOGO_DIR, logos.ACCOUNTS, logos.OPTOUT, logos.run_profiles, logos.http, logos.sleep) = saved_attrs

    class RecordingApi(FakeApi):                         # the real run_profiles(), on the fake Apify of above
        def post(self, url, **kw):
            self.sent = (url, kw.get("json"), kw.get("params"))
            return super().post(url, **kw)
    fetch.sleep, config.APIFY_TOKEN = waits.append, "fake-token"
    try:
        api = RecordingApi([502])
        fetch.session = api
        waits.clear()
        rows, _ = logos.run_profiles(["agepoly", "barsatellite"])
        check(api.sent[0].endswith("/acts/apify~instagram-profile-scraper/runs")
              and api.sent[1] == {"usernames": ["agepoly", "barsatellite"]} and api.sent[2] == {"maxItems": 2}
              and rows == [{"id": "p1"}] and api.posts == 1 and waits == [5],
              "logos.py: profile scraper asked with 'usernames', maxItems = accounts asked; 502 retried by fetch's helper")
        api = RecordingApi(start=502)
        fetch.session = api
        try:
            logos.run_profiles(["agepoly"])
            started = None
        except fetch.FetchError as e:
            started = e
        check(started and api.posts == 1 and not api.gets, "logos.py: a failed start is not retried (no second billed run)")
    finally:
        fetch.session, fetch.sleep, config.APIFY_TOKEN = real_session, real_sleep, real_token

    print(f"\nAll good. Sample digest written to {res['files'][0]}\n")
    print(cap)


if __name__ == "__main__":
    main()
