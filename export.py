"""Write the website's data file: docs/events.json (upcoming events, newest data).

    python export.py                 # -> docs/events.json
    python export.py --out some.json

The website reads only this file. Its shape is described in BUILD_BRIEF.md ("Data contract").
"""
import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone

from eventsbot import config, db, fetch

HORIZON_DAYS = 90
BOTH = "EPFL + UNIL"


def short_name(name):
    """'Satellite (campus bar)' -> 'Satellite': the website shows names without the description."""
    short = re.sub(r"\s*\([^()]*\)", "", name or "").strip()
    return short or (name or "")


def merge_campuses(campuses):
    """Several campus labels -> one: {'EPFL'} -> 'EPFL', {'EPFL', 'UNIL'} -> 'EPFL + UNIL', none -> ''."""
    found = set()
    for c in campuses:
        found |= {"EPFL", "UNIL"} if c == BOTH else ({c} if c else set())
    return BOTH if found == {"EPFL", "UNIL"} else (found.pop() if found else "")


def guess_campus(handle, info, also=()):
    """Campus of an account: from accounts.txt; else 'epfl' / 'unil' in the handle (e.g. a collab post by
    @fbm_unil); else the campus of the accounts that also posted the event. '' if still unknown
    (the website then shows the event under both EPFL and UNIL)."""
    h = (handle or "").lower()
    known = info.get(h, {}).get("campus", "")
    if known:
        return known
    from_handle = merge_campuses(c for c in ("EPFL", "UNIL") if c.lower() in h)
    return from_handle or merge_campuses(guess_campus(o, info) for o in also)


def build(con, accounts_path=None, today=None):
    today = today or date.today()
    info = fetch.load_account_info(accounts_path or config.ROOT / "accounts.txt")

    def who(handle, also=()):
        i = info.get((handle or "").lower(), {})
        o = {"handle": handle, "name": short_name(i.get("name", handle)), "campus": guess_campus(handle, info, also),
             "instagram": f"https://www.instagram.com/{handle}/"}
        logo = f"{(handle or '').lower()}.jpg"            # profile picture saved by logos.py (or by hand)
        if handle and (config.LOGO_DIR / logo).is_file():
            o["logo"] = f"logos/{logo}"
        return o

    rows = con.execute(
        "SELECT * FROM events WHERE duplicate_of IS NULL AND date IS NOT NULL "
        "AND (date >= ? OR (end_date IS NOT NULL AND end_date >= ?)) AND date <= ? "
        "ORDER BY date, COALESCE(start_time,'99:99'), title",
        ((today - timedelta(days=1)).isoformat(), today.isoformat(),
         (today + timedelta(days=HORIZON_DAYS)).isoformat())).fetchall()
    events = []
    for r in rows:
        also = [h for h in (r["also_posted_by"] or "").split(",") if h]
        events.append({
            "id": r["id"],
            "title": r["title"],
            "date": r["date"],
            "start_time": r["start_time"],
            "end_date": r["end_date"] if r["end_date"] and r["end_date"] != r["date"] else None,
            "venue": r["venue"],
            "price": "Free" if r["is_free"] == 1 else (r["price_text"] or None),
            "is_free": None if r["is_free"] is None else bool(r["is_free"]),
            "open_to": r["open_to"],
            "category": r["category"],
            "summary": r["summary"],
            "organizer": who(r["owner"], also),
            "also_posted_by": [who(h) for h in also],
            "post_url": r["post_url"],
            "unconfirmed": bool(r["needs_check"]),
            "unconfirmed_reason": r["check_reason"] or None,
        })
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "timezone": "Europe/Zurich",
        "events": events,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(config.SITE_DIR / "events.json"))
    args = ap.parse_args()
    data = build(db.connect())
    from pathlib import Path
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(data['events'])} upcoming event(s) written to {out}")


if __name__ == "__main__":
    main()
