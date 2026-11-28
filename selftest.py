"""Offline self-test: no keys, no internet, costs nothing.

    python selftest.py

Feeds fake scraper results and fake AI answers through the whole pipeline
(storage, sanity checks, duplicate merging, digest) and checks the output.
"""
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

from datetime import datetime, timezone

import export
import run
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


def fake_model(images, prompt, model=None):
    for pid, ans in FAKE_ANSWERS.items():
        if f'"""\n{next(i for i in FAKE_ITEMS if i.get("id") == pid)["caption"]}' in prompt:
            return "```json\n" + json.dumps(ans) + "\n```" if pid == "2" else json.dumps(ans)
    raise AssertionError("unexpected prompt")


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def main():
    tmp = Path(tempfile.mkdtemp())
    config.OUT_DIR = tmp / "out"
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
    check(fondue["organizer"]["name"] == "ESN EPFL (exchange students)" and fondue["organizer"]["campus"],
          "organizer shown with its real name and campus")
    check(any(e["unconfirmed"] for e in evs) and any(e["end_date"] for e in evs),
          "unconfirmed flag and end dates carried over")
    check([e["date"] for e in evs] == sorted(e["date"] for e in evs), "events sorted by date")
    json.dumps(data)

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
    b, full = run.plan_fetch(c2, hs, now)
    check(len(b) == 1 and b[0][1] == ["agepoly"] and not full, "normal run: only accounts that posted recently")
    db.set_meta(c2, "last_full_fetch_at", "2026-12-03T06:00:00+00:00")
    b, full = run.plan_fetch(c2, hs, now)
    check(len(b) == 2 and b[1][1] == ["barsatellite", "clicepfl"] and full, "every 6 days: quiet accounts too")

    print(f"\nAll good. Sample digest written to {res['files'][0]}\n")
    print(cap)


if __name__ == "__main__":
    main()
