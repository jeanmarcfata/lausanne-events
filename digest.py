"""Write the digest for the coming week.

    python digest.py                     # next Thursday -> the Wednesday after
    python digest.py --from 2026-12-04   # pick the first day yourself
    python digest.py --days 4            # a shorter window (e.g. Thu-Sun)
"""
import argparse
from datetime import date

from eventsbot import db, digest


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", help="first day, YYYY-MM-DD (default: next Thursday)")
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()
    start = date.fromisoformat(args.start) if args.start else digest.next_thursday()
    res = digest.build(db.connect(), start=start, days=args.days)
    print(f"{res['events']} event(s), {res['flagged']} flagged for review, {res['undated']} without a date.")
    for p in res["files"]:
        print(f"  {p}")


if __name__ == "__main__":
    main()
