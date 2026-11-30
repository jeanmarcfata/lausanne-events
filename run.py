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
# meta 'account_checks' = {handle: {"seen": "public" | "private" | "not_found", "how": ..., "at": iso time}}
# meta 'unclear_runs' = {handle: number of checks in a row that gave no clear answer}

def account_checks(con):
    return json.loads(db.get_meta(con, "account_checks") or "{}")


def hidden_accounts(con):
    """Private accounts and handles that don't exist: skipped in normal runs."""
    return {h: c for h, c in account_checks(con).items() if c["seen"] != "public"}


def recheck_due(check, now):
    if check["seen"] == "private" and "how" not in check:
        return True     # marked by the first version (28 Nov), which mistook collab posts for missing ones
    return now - datetime.fromisoformat(check["at"]) >= timedelta(days=config.PRIVATE_RECHECK_DAYS)


# what an answer means, strongest first: (seen, how). 'unclear': no clear answer UNCLEAR_RUNS times in a row
_VERDICT = {"private": ("private", "restricted"), "not_found": ("not_found", "not_found"),
            "public": ("public", "post"), "empty": ("private", "empty"), "unclear": ("private", "unclear")}
_RANK = {"private": 3, "not_found": 3, "public": 2, "empty": 1}


def save_verdicts(con, verdicts, now):
    """verdicts: {handle: 'public' | 'private' | 'not_found' | 'empty'}. Returns the accounts that were
    hidden and are visible again (they are forgotten as known, so they get the new-account fetch)."""
    checks, stamp, back = account_checks(con), now.isoformat(), []
    for h, v in verdicts.items():
        seen, how = _VERDICT[v]
        if seen == "public" and checks.get(h, {}).get("seen", "public") != "public":
            back.append(h)
        checks[h] = {"seen": seen, "how": how, "at": stamp}
    db.set_meta(con, "account_checks", json.dumps(checks, sort_keys=True))
    remember_accounts(con, [h for h, v in verdicts.items() if v != "public"], forget=back)  # private = known
    return back


def probe_accounts(con, probe, now):
    """Is an account private? For a private account the scraper often answers "Empty or private data", but
    it says the same for a public account with no posts in the asked period. So the account is asked once
    more, with no date limit, for its latest post (pinned ones allowed):
      a post fetched for this account -> public (matched by inputUrl: the post can be a collab post owned
      by someone else) / "The account is private" -> private (even if a collab post came back) /
      "Empty or private data" -> private, or no public posts / "Profile does not exist" -> not found /
      a blocked request or no answer -> unknown, asked again next time; unknown UNCLEAR_RUNS checks in a
      row -> treated as private (skipped, re-checked every PRIVATE_RECHECK_DAYS days)."""
    if not probe:
        return []
    print(f"    Checking {len(probe)} account(s) that showed nothing: private or just quiet? (1 row each)")
    try:
        items = fetch.run_scraper(probe, None, posts_per_account=1, max_items=3 * len(probe), skip_pinned=False)
    except fetch.FetchError as e:     # says nothing about the accounts: their count of unclear runs stays
        print(f"    Apify problem, they'll be checked next time: {e}")
        return []
    asked, verdicts = set(probe), {}
    for it in items:
        err = fetch.account_error(it)
        h, v = (err[0].lower(), err[1]) if err else (fetch.asked_account(it), "public")
        if h in asked and v in _RANK and _RANK[v] > _RANK.get(verdicts.get(h), 0):
            verdicts[h] = v
    unknown = sorted(asked - set(verdicts))
    runs = json.loads(db.get_meta(con, "unclear_runs") or "{}")
    for h in verdicts:
        runs.pop(h, None)                                       # a clear answer ends the streak
    for h in unknown:
        runs[h] = runs.get(h, 0) + 1
    gave_up = [h for h in unknown if runs[h] >= config.UNCLEAR_RUNS]
    for h in gave_up:
        del runs[h]
        verdicts[h] = "unclear"
    db.set_meta(con, "unclear_runs", json.dumps(runs, sort_keys=True))
    back = save_verdicts(con, verdicts, now)
    if back:
        print(f"    Visible again (their last {config.NEW_ACCOUNT_DAYS} days are fetched): "
              + ", ".join("@" + h for h in back))
    if gave_up:
        print(f"    No clear answer {config.UNCLEAR_RUNS} runs in a row, now treated as private (re-checked every "
              f"{config.PRIVATE_RECHECK_DAYS} days): " + ", ".join("@" + h for h in gave_up))
    still = [h for h in unknown if h not in gave_up]
    if still:
        print(f"    No clear answer (request blocked or no reply), asked again next run: "
              + ", ".join(f"@{h} ({runs[h]}/{config.UNCLEAR_RUNS})" for h in still))
    return back


def check_accounts(con, now, answers):
    """After the fetch. answers: {handle: kind of error row} for the accounts that came back with no
    posts. 'Profile does not exist' and 'The account is private' are clear; the empty ones we have no
    posts from (and didn't find public in the last PRIVATE_RECHECK_DAYS days) get the extra check."""
    clear = {h: k for h, k in answers.items() if k in ("private", "not_found")}
    save_verdicts(con, clear, now)
    have_posts = {r[0].lower() for r in con.execute("SELECT DISTINCT owner FROM posts WHERE owner IS NOT NULL")}
    recently_public = {h for h, c in account_checks(con).items() if c["seen"] == "public" and not recheck_due(c, now)}
    probe_accounts(con, sorted(set(answers) - set(clear) - have_posts - recently_public), now)


def hidden_report(con, handles):
    """Lines for the end of the run: the accounts we can't see, so you know whom to contact."""
    listed = {h.lower() for h in handles}
    hidden = {h: c for h, c in hidden_accounts(con).items() if h in listed}
    private = sorted(h for h, c in hidden.items() if c["seen"] == "private" and c.get("how") != "unclear")
    unclear = sorted(h for h, c in hidden.items() if c.get("how") == "unclear")
    missing = sorted(h for h, c in hidden.items() if c["seen"] == "not_found")
    lines = []
    if private:
        lines.append(f"    {len(private)} private account(s) (or no public posts), skipped and re-checked every "
                     f"{config.PRIVATE_RECHECK_DAYS} days. Ask them to make the account public: "
                     + ", ".join("@" + h for h in private))
    if unclear:
        lines.append(f"    {len(unclear)} account(s) gave no clear answer {config.UNCLEAR_RUNS} runs in a row (probably "
                     f"private), skipped and re-checked every {config.PRIVATE_RECHECK_DAYS} days: "
                     + ", ".join("@" + h for h in unclear))
    if missing:
        lines.append(f"    {len(missing)} account(s) not found on Instagram (renamed? fix them in accounts.txt): "
                     + ", ".join("@" + h for h in missing))
    return lines


def plan_fetch(con, handles, now, days=None, full_list=True, skip_quiet=False):
    """Decide which accounts to fetch and from when. Returns (batches, is_full_sweep)
    where batches is a list of (label, handles, since_datetime).
    skip_quiet: leave out the check of quiet accounts even if it's due (low Apify credit); it stays due."""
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
        sweep = (not skip_quiet) and now - datetime.fromisoformat(last_full) >= timedelta(days=config.FULL_SWEEP_DAYS)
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


def paused(day, spec=None):
    """Is this day (a date, UTC) inside FETCH_PAUSE? spec: "2026-12-20..2027-01-04", several separated
    by commas, both ends included. A malformed spec raises ValueError."""
    for part in (config.FETCH_PAUSE if spec is None else spec).split(","):
        if not part.strip():
            continue
        start, sep, end = part.strip().partition("..")
        if not sep:
            raise ValueError(f"FETCH_PAUSE: {part.strip()!r} is not like 2026-12-20..2027-01-04")
        first, last = date.fromisoformat(start.strip()), date.fromisoformat(end.strip())   # both, so a typo always shows
        if first <= day <= last:
            return True
    return False


ROWS_PER_ACCOUNT = 1.2    # Apify bills at least one row per account asked; some accounts have several new posts


def fetch_cost(n_accounts):
    """Estimated Apify cost (USD) of asking n accounts, plus the safety margin."""
    return n_accounts * ROWS_PER_ACCOUNT * config.APIFY_USD_PER_ROW + config.APIFY_CREDIT_MARGIN_USD


def credit_decision(n_full, n_lite=None):
    """What this billing period's Apify credit allows. n_full: accounts the whole run asks; n_lite: accounts it
    asks without the check of quiet accounts (None: no such check this run). Returns
      ("all", None)   the whole run fits (or the credit can't be checked: on the free plan Apify stops by
                      itself at its limit),
      ("lite", note)  only without the quiet-account check: that check waits for a later run,
      ("none", msg)   not even that: no fetch at all, and the run ends red with msg."""
    need = fetch_cost(n_full)
    try:
        left, end = fetch.credit_left()
    except fetch.FetchError as e:
        print(f"    Couldn't check the Apify credit, fetching anyway: {e}")
        return "all", None
    print(f"1/3 Apify credit left this billing period: ${left:.2f} (this run needs about ${need:.2f} with margin).")
    if left >= need:
        return "all", None
    lite = fetch_cost(n_lite) if n_lite else None
    if lite is not None and left >= lite:
        return "lite", (f"Apify credit low: ${left:.2f} left, not enough for the whole run (about ${need:.2f}). Skipped "
                        f"only the check of quiet accounts (it waits for a later run) and fetched the active accounts "
                        f"(about ${lite:.2f}).")
    renew = (date.fromisoformat(end) + timedelta(days=1)).strftime("%d %b %Y") if end else "the next billing period"
    if lite is not None:
        needs = f"even the active accounts alone need about ${lite:.2f}"
    else:
        needs = f"this run's fetch needs about ${need:.2f}"
    return "none", (f"Apify credit too low: ${left:.2f} left, and {needs}. Skipped fetching (no Apify call); stored "
                    f"posts were still read and the website updated. The credit renews on {renew}.")


def do_fetch(con, args, notes=None):
    """Fetch new posts. Returns None, or a message for the end of the run (which then ends red) if the Apify
    credit left is too low for this fetch (nothing is fetched), or if EVERY fetch batch failed (Apify really
    down: one failed batch next to working ones is a blip, and the next run fetches the missed period again).
    notes (a list): gets a line for the run summary when low credit made the run skip the quiet-account check."""
    path = config.ROOT / "accounts_start_here.txt" if args.start_here else args.accounts
    handles = fetch.load_accounts(path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if not db.get_meta(con, "last_full_fetch_at") and db.get_meta(con, "last_fetch_at"):
        # database from before v2.1: its last run covered every account
        db.set_meta(con, "last_full_fetch_at", db.get_meta(con, "last_fetch_at"))
    # a "full" run covers the whole default list; --start-here or another file never counts as one
    full_list = (not args.start_here) and Path(path).resolve() == (config.ROOT / "accounts.txt").resolve()
    hidden = hidden_accounts(con)            # private / not found: skipped, re-checked every 30 days
    due = [h.lower() for h in handles if h.lower() in hidden and recheck_due(hidden[h.lower()], now)]
    # the Apify credit, before any Apify call (the checks cost rows too)
    visible = [h for h in handles if h.lower() not in hidden]
    count = lambda plan: len(due) + sum(len(hs) for _, hs, _ in plan)                # noqa: E731
    n_full = count(plan_fetch(con, visible, now, days=args.days, full_list=full_list)[0])
    n_lite = count(plan_fetch(con, visible, now, days=args.days, full_list=full_list, skip_quiet=True)[0])
    skip_quiet = False
    if n_full:
        verdict, msg = credit_decision(n_full, n_lite if n_lite < n_full else None)
        if verdict == "none":
            print(f"    {msg}")
            return msg
        if verdict == "lite":
            print(f"    {msg}")
            skip_quiet = True
            if notes is not None:
                notes.append(msg)
    if due:                                  # first, so the ones visible again are fetched in this run
        print(f"1/3 Re-checking {len(due)} private / not-found account(s)...")
        probe_accounts(con, due, now)
        hidden = hidden_accounts(con)
    batches, full = plan_fetch(con, [h for h in handles if h.lower() not in hidden], now,
                               days=args.days, full_list=full_list, skip_quiet=skip_quiet)
    failed = 0
    answers = {}                             # accounts that came back without posts: kind of answer
    for label, hs, since in batches:
        max_posts = min(config.MAX_POSTS_PER_RUN, len(hs) * config.POSTS_PER_ACCOUNT)
        print(f"1/3 Fetching posts since {since:%Y-%m-%d %H:%M} UTC from {label} "
              f"(at most {max_posts} rows billed by Apify)...")
        try:
            items = fetch.run_scraper(hs, since.strftime("%Y-%m-%dT%H:%M:%SZ"), max_items=max_posts)
        except fetch.FetchError as e:
            print(f"    Apify problem, skipping this batch (fetched again next run): {e}")
            failed += 1
            continue
        new = sum(1 for it in items if (p := fetch.normalize(it)) and db.insert_post(con, p))
        print(f"    {len(items)} rows returned, {new} new post(s).")
        remember_accounts(con, hs)
        asked = {h.lower() for h in hs}
        for it in items:
            if (err := fetch.account_error(it)) and err[0].lower() in asked:
                h, kind = err[0].lower(), err[1]
                if kind in ("private", "not_found") or h not in answers:
                    answers[h] = kind
    if not batches and not due:
        print("1/3 Nothing to fetch right now.")
    check_accounts(con, now, answers)
    if batches and not failed:
        db.set_meta(con, "last_fetch_at", now.isoformat())
        if full:
            db.set_meta(con, "last_full_fetch_at", now.isoformat())
    if batches and failed == len(batches):
        return (f"Apify could not be reached: all {failed} fetch batch(es) failed, even after retries, so no new "
                "posts were fetched. Stored posts were still read; the next run fetches the missed period again. "
                "If it keeps happening, check status.apify.com and the Apify console.")
    return None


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
    ap.add_argument("--scheduled", action="store_true",
                    help="the automatic GitHub run: no Apify call on the FETCH_PAUSE days (see eventsbot/config.py)")
    args = ap.parse_args()

    con = db.connect()
    if args.redo:
        n = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        con.execute("DELETE FROM events")
        con.execute("UPDATE posts SET processed=0, attempts=0, is_event_post=NULL, ai_raw=NULL, error=NULL")
        con.commit()
        print(f"Redo: events cleared, {n} stored post(s) will be read again.")

    # 1. fetch
    if args.scheduled and not args.no_fetch:
        try:
            if paused(datetime.now(timezone.utc).date()):
                print(f"1/3 Holiday pause ({config.FETCH_PAUSE}): no Apify call today. Stored posts are read "
                      "and the website updated as usual.")
                args.no_fetch = True
        except ValueError as e:
            print(f"    {e}: ignored, fetching as usual.")
    notes = []                                          # lines for the summary (low Apify credit)
    problem = None if args.no_fetch else do_fetch(con, args, notes)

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
    for note in notes:           # also shown on the GitHub run's summary page (a warning: the run stays green)
        print(f"::warning::{note}")
    if stats.get("strong_used"):
        print(f"    {stats['strong_used']} newsletter/calendar post(s) read with {config.GEMINI_MODEL_STRONG}.")
    if stats.get("strong_busy"):
        print(f"    {stats['strong_busy']} newsletter/calendar post(s) read with {config.GEMINI_MODEL} instead: "
              f"{config.GEMINI_MODEL_STRONG} was overloaded (503).")
    if failed:
        print("    Failed posts are retried on the next run (up to 3 times).")
    if stats.get("no_images"):
        print(f"    {stats['no_images']} post(s) were read without their images (Instagram image links expire after a "
              "few days). If those look wrong, fetch them again: python run.py --days 7")
    accounts_file = config.ROOT / "accounts_start_here.txt" if args.start_here else args.accounts
    for line in hidden_report(con, fetch.load_accounts(accounts_file)):
        print(line)
    print("Next: python digest.py   (website data: python export.py)")
    if problem:
        # at the very end, after the reading: GitHub marks the run as failed (and emails you), while the
        # workflow's next steps still export the website data and save the database
        print(f"::error::{problem}")
        sys.exit(1)


if __name__ == "__main__":
    main()
