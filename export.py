"""Write the website's data file: docs/events.json (upcoming events, newest data).

    python export.py                 # -> docs/events.json
    python export.py --out some.json

The website reads only this file. Its shape is described in BUILD_BRIEF.md ("Data contract").
"""
import argparse
import json
from datetime import date, datetime, timedelta, timezone

from eventsbot import config, db, fetch

HORIZON_DAYS = 90


def build(con, accounts_path=None, today=None):
    today = today or date.today()
    info = fetch.load_account_info(accounts_path or config.ROOT / "accounts.txt")

    def who(handle):
        i = info.get((handle or "").lower(), {})
        return {"handle": handle, "name": i.get("name", handle), "campus": i.get("campus", ""),
                "instagram": f"https://www.instagram.com/{handle}/"}

    rows = con.execute(
        "SELECT * FROM events WHERE duplicate_of IS NULL AND date IS NOT NULL "
        "AND (date >= ? OR (end_date IS NOT NULL AND end_date >= ?)) AND date <= ? "
        "ORDER BY date, COALESCE(start_time,'99:99'), title",
        ((today - timedelta(days=1)).isoformat(), today.isoformat(),
         (today + timedelta(days=HORIZON_DAYS)).isoformat())).fetchall()
    events = []
    for r in rows:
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
            "organizer": who(r["owner"]),
            "also_posted_by": [who(h) for h in (r["also_posted_by"] or "").split(",") if h],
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
