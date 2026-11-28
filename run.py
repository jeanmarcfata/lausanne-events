"""Fetch new posts, let the AI read them, store the events.

    python run.py                  # normal run (saves Apify credit, see below)
    python run.py --start-here     # only the ~30 start-here accounts
    python run.py --days 7         # all accounts, last 7 days (counts as a full sweep)
    python run.py --no-fetch       # skip Apify, just read posts already stored
    python run.py --limit 20       # read at most 20 posts with the AI this run
    python run.py --no-fetch --redo  # forget all events and re-read every stored post
                                     # (use after changing the AI rules; no Apify cost)

Normal run: accounts that posted in the last 30 days are checked every time; quiet accounts
only once every 6 days. Apify bills a row even for an account with nothing new, so this keeps
the free $5/month credit from running out. An account newly added to accounts.txt gets its own
fetch of the last 14 days on the next run.
"""
import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from eventsbot import config, db, dedupe, extract, fetch

OVERLAP = timedelta(hours=2)


def active_handles(con, handles, now):
    """Accounts with at least one stored post in the last ACTIVE_DAYS days."""
    since = (now - timedelta(days=config.ACTIVE_DAYS)).isoformat()
    owners = {r[0].lower() for r in con.execute(
        "SELECT DISTINCT owner FROM posts WHERE posted_at >= ? AND owner IS NOT NULL", (since,))}
    return [h for h in handles if h.lower() in owners]


def known_accounts(con):
    """Accounts fetched at least once, kept in the meta table ('known_accounts', a JSON list).
    A database from before this was tracked counts the accounts it has posts from as known."""
    raw = db.get_meta(con, "known_accounts")
    if raw is not None:
        return set(json.loads(raw))
    if not db.get_meta(con, "last_fetch_at"):
        return set()
    return {r[0].lower() for r in con.execute("SELECT DISTINCT owner FROM posts WHERE owner IS NOT NULL")}


def remember_accounts(con, handles, forget=()):
    known = (known_accounts(con) | {h.lower() for h in handles}) - {h.lower() for h in forget}
    db.set_meta(con, "known_accounts", json.dumps(sorted(known)))


# ---- accounts the logged-out scraper can't see (private, or a handle that doesn't exist)
# meta 'account_checks' = {handle: {"seen": "public" | "private" | "not_found", "at": iso time}}

def account_checks(con):
    return json.loads(db.get_meta(con, "account_checks") or "{}")


def hidden_accounts(con):
    """Private accounts and handles that don't exist: skipped in normal runs."""
    return {h: c for h, c in account_checks(con).items() if c["seen"] != "public"}


def recheck_due(check, now):
    return now - datetime.fromisoformat(check["at"]) >= timedelta(days=config.PRIVATE_RECHECK_DAYS)


def check_accounts(con, now, empty, not_found, due):
    """Find out which accounts are private. For a private account the scraper answers "Empty or private
    data", but it says the same for a public account with no posts in the asked period. So accounts that
    came back empty (and that we have no posts from) are asked once more without a date limit, for 1 post
    each: still nothing means private (or no public posts). An account found public isn't asked again for
    PRIVATE_RECHECK_DAYS days; private ones (due) are re-checked after that long."""
    checks, stamp = account_checks(con), now.isoformat()
    for h in not_found:
        checks[h] = {"seen": "not_found", "at": stamp}
    have_posts = {r[0].lower() for r in con.execute("SELECT DISTINCT owner FROM posts WHERE owner IS NOT NULL")}
    recently_public = {h for h, c in checks.items() if c["seen"] == "public" and not recheck_due(c, now)}
    probe = sorted((set(empty) - have_posts - recently_public - set(not_found)) | {h.lower() for h in due})
    if probe:
        print(f"    {len(probe)} account(s) showed nothing: checking which are private (1 row each)...")
        try:
            items = fetch.run_scraper(probe, None, posts_per_account=1, max_items=len(probe), skip_pinned=False)
        except fetch.FetchError as e:
            print(f"    Apify problem, they'll be checked next time: {e}")
            items = None
        if items is not None:
            public = {(p["owner"] or "").lower() for it in items if (p := fetch.normalize(it))}
            missing = {err[0].lower() for it in items if (err := fetch.account_error(it)) and err[1] == "not_found"}
            back = [h for h in probe if h in public and checks.get(h, {}).get("seen", "public") != "public"]
            for h in probe:
                checks[h] = {"seen": "public" if h in public else "not_found" if h in missing else "private", "at": stamp}
            # private ones count as known (no new-account fetch again); one that became public is
            # treated as new, so its recent posts get fetched on the next run
            remember_accounts(con, [h for h in probe if h not in public], forget=back)
            if back:
                print(f"    Visible again, fetched next run: {', '.join('@' + h for h in back)}")
    db.set_meta(con, "account_checks", json.dumps(checks, sort_keys=True))


def hidden_report(con, handles):
    """Lines for the end of the run: the accounts we can't see, so you know whom to contact."""
    listed = {h.lower() for h in handles}
    hidden = {h: c for h, c in hidden_accounts(con).items() if h in listed}
    private = sorted(h for h, c in hidden.items() if c["seen"] == "private")
    missing = sorted(h for h, c in hidden.items() if c["seen"] == "not_found")
    lines = []
    if private:
        lines.append(f"    {len(private)} private account(s) (or no public posts), skipped and re-checked every "
                     f"{config.PRIVATE_RECHECK_DAYS} days. Ask them to make the account public: "
                     + ", ".join("@" + h for h in private))
    if missing:
        lines.append(f"    {len(missing)} account(s) not found on Instagram (renamed? fix them in accounts.txt): "
                     + ", ".join("@" + h for h in missing))
    return lines


def plan_fetch(con, handles, now, days=None, full_list=True):
    """Decide which accounts to fetch and from when. Returns (batches, is_full_sweep)
    where batches is a list of (label, handles, since_datetime)."""
    last = db.get_meta(con, "last_fetch_at")
    last_full = db.get_meta(con, "last_full_fetch_at") or last   # before v2.1, every run was a full one
    if days:
        return [("all accounts", handles, now - timedelta(days=days))], full_list
    if not last:
        return [("all accounts (first run)", handles, now - timedelta(days=config.FIRST_RUN_DAYS))], full_list

    known = known_accounts(con)
    new = [h for h in handles if h.lower() not in known]          # added to the list, never fetched
    handles = [h for h in handles if h.lower() in known]
    batches = []
    if not full_list:
        if handles:
            batches.append(("chosen accounts", handles, datetime.fromisoformat(last) - OVERLAP))
        sweep = False
    else:
        active = active_handles(con, handles, now)
        quiet = [h for h in handles if h not in active]
        if active:
            batches.append((f"{len(active)} active accounts", active, datetime.fromisoformat(last) - OVERLAP))
        sweep = now - datetime.fromisoformat(last_full) >= timedelta(days=config.FULL_SWEEP_DAYS)
        if sweep and quiet:
            batches.append((f"{len(quiet)} quiet accounts (weekly check)", quiet,
                            datetime.fromisoformat(last_full) - OVERLAP))
    # new accounts in groups of NEW_ACCOUNT_CHUNK, each with its own row cap, so a big group of
    # additions can't hit MAX_POSTS_PER_RUN and silently lose posts
    size = max(1, config.NEW_ACCOUNT_CHUNK)
    parts = [new[i:i + size] for i in range(0, len(new), size)]
    for n, part in enumerate(parts, 1):
        label = f"{len(part)} new account(s) (last {config.NEW_ACCOUNT_DAYS} days" + \
                (f", group {n}/{len(parts)})" if len(parts) > 1 else ")")
        batches.append((label, part, now - timedelta(days=config.NEW_ACCOUNT_DAYS)))
    return batches, sweep


def do_fetch(con, args):
    path = config.ROOT / "accounts_start_here.txt" if args.start_here else args.accounts
    handles = fetch.load_accounts(path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if not db.get_meta(con, "last_full_fetch_at") and db.get_meta(con, "last_fetch_at"):
        # database from before v2.1: its last run covered every account
        db.set_meta(con, "last_full_fetch_at", db.get_meta(con, "last_fetch_at"))
    # a "full" run covers the whole default list; --start-here or another file never counts as one
    full_list = (not args.start_here) and Path(path).resolve() == (config.ROOT / "accounts.txt").resolve()
    hidden = hidden_accounts(con)            # private / not found: skipped, re-checked every 30 days
    due = [h for h in handles if h.lower() in hidden and recheck_due(hidden[h.lower()], now)]
    batches, full = plan_fetch(con, [h for h in handles if h.lower() not in hidden], now,
                               days=args.days, full_list=full_list)
    ok = True
    empty, not_found = set(), set()
    for label, hs, since in batches:
        max_posts = min(config.MAX_POSTS_PER_RUN, len(hs) * config.POSTS_PER_ACCOUNT)
        print(f"1/3 Fetching posts since {since:%Y-%m-%d %H:%M} UTC from {label} "
              f"(at most {max_posts} rows billed by Apify)...")
        try:
            items = fetch.run_scraper(hs, since.strftime("%Y-%m-%dT%H:%M:%SZ"), max_items=max_posts)
        except fetch.FetchError as e:
            print(f"    Apify problem, skipping the fetch this time: {e}")
            ok = False
            continue
        new = sum(1 for it in items if (p := fetch.normalize(it)) and db.insert_post(con, p))
        print(f"    {len(items)} rows returned, {new} new post(s).")
        remember_accounts(con, hs)
        for it in items:
            if err := fetch.account_error(it):
                (not_found if err[1] == "not_found" else empty).add(err[0].lower())
    if not batches and not due:
        print("1/3 Nothing to fetch right now.")
    check_accounts(con, now, empty, not_found, due)
    if ok and batches:
        db.set_meta(con, "last_fetch_at", now.isoformat())
        if full:
            db.set_meta(con, "last_full_fetch_at", now.isoformat())


def out_of_time(started, max_minutes, now=None):
    """True once the run has used its time budget (--max-minutes); None = no budget."""
    return bool(max_minutes) and ((time.monotonic() if now is None else now) - started) > max_minutes * 60


def main():
    started = time.monotonic()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--accounts", default=str(config.ROOT / "accounts.txt"),
                    help="accounts file (.txt, or the sheet exported as .csv)")
    ap.add_argument("--start-here", action="store_true", help="use accounts_start_here.txt")
    ap.add_argument("--days", type=int, help="fetch all accounts' posts from the last N days")
    ap.add_argument("--no-fetch", action="store_true", help="don't call Apify this time")
    ap.add_argument("--limit", type=int, help="max posts to read with the AI this run")
    ap.add_argument("--max-minutes", type=float,
                    help="stop reading posts once the run has taken this long (the rest wait for the next run)")
    ap.add_argument("--redo", action="store_true", help="delete extracted events and re-read all stored posts")
    args = ap.parse_args()

    con = db.connect()
    if args.redo:
        n = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        con.execute("DELETE FROM events")
        con.execute("UPDATE posts SET processed=0, attempts=0, is_event_post=NULL, ai_raw=NULL, error=NULL")
        con.commit()
        print(f"Redo: events cleared, {n} stored post(s) will be read again.")

    # 1. fetch
    if not args.no_fetch:
        do_fetch(con, args)

    # 2. read with the AI
    todo = db.unprocessed_posts(con, limit=args.limit)
    print(f"2/3 Reading {len(todo)} post(s) with {config.GEMINI_MODEL}"
          + (f" (newsletters with {config.GEMINI_MODEL_STRONG})" if config.GEMINI_MODEL_STRONG else "")
          + f", ~{config.SECONDS_BETWEEN_AI_CALLS:.0f}s apart to stay under the free limits...")
    events_new = events_merged = event_posts = failed = 0
    stats = {}
    for i, row in enumerate(todo, 1):
        if out_of_time(started, args.max_minutes):
            print(f"    Time budget of {args.max_minutes:g} min reached. {len(todo) - i + 1} post(s) left for the next run.")
            break
        try:
            result, raw = extract.extract_post(row, stats=stats)
        except extract.DailyQuotaError:
            left = len(todo) - i + 1
            print(f"    Gemini's free quota for today is used up. {left} post(s) left for the next run.")
            break
        except Exception as e:
            failed += 1
            db.mark_processed(con, row["id"], None, None, error=str(e)[:1000])
            print(f"    [{i}/{len(todo)}] @{row['owner']}: failed ({str(e)[:120]})")
            if "API key" in str(e) or "API_KEY" in str(e) or "PERMISSION_DENIED" in str(e):
                sys.exit("Stopped: the Gemini key was refused. Check GEMINI_API_KEY in .env.")
            if "not found" in str(e).lower() and "model" in str(e).lower():
                sys.exit("Stopped: a Gemini model name wasn't found. Check GEMINI_MODEL / GEMINI_MODEL_STRONG in .env.")
        else:
            db.mark_processed(con, row["id"], result.is_event_post, raw)
            if result.is_event_post and result.events:
                event_posts += 1
                n, m = dedupe.save_events(con, row, extract.review(result, row["posted_at"]))
                events_new += n
                events_merged += m
                if n or m:
                    print(f"    [{i}/{len(todo)}] @{row['owner']}: {n} new event(s)"
                          + (f", {m} already known" if m else ""))
                else:
                    print(f"    [{i}/{len(todo)}] @{row['owner']}: only past events (recap), skipped")
            else:
                print(f"    [{i}/{len(todo)}] @{row['owner']}: not an event")
        if i < len(todo):
            time.sleep(config.SECONDS_BETWEEN_AI_CALLS)

    # 3. summary
    upcoming = con.execute("SELECT COUNT(*) FROM events WHERE duplicate_of IS NULL AND date >= ?",
                           (date.today().isoformat(),)).fetchone()[0]
    print(f"3/3 Done: {event_posts} event post(s), {events_new} new event(s), {events_merged} merged duplicate(s), "
          f"{failed} failed. {upcoming} upcoming event(s) stored.")
    if stats.get("strong_used"):
        print(f"    {stats['strong_used']} newsletter/calendar post(s) read with {config.GEMINI_MODEL_STRONG}.")
    if failed:
        print("    Failed posts are retried on the next run (up to 3 times).")
    if stats.get("no_images"):
        print(f"    {stats['no_images']} post(s) were read without their images (Instagram image links expire after a "
              "few days). If those look wrong, fetch them again: python run.py --days 7")
    accounts_file = config.ROOT / "accounts_start_here.txt" if args.start_here else args.accounts
    for line in hidden_report(con, fetch.load_accounts(accounts_file)):
        print(line)
    print("Next: python digest.py   (website data: python export.py)")


if __name__ == "__main__":
    main()
