"""Safety net for the scheduled "Update events" runs (.github/workflows/update.yml).

GitHub sometimes starts a scheduled run hours late, or drops it. So update.yml is scheduled twice on the
same days, at 05:17 and 09:47 UTC. Each scheduled run first asks the GitHub API whether another run of the
workflow already started earlier today (UTC). If one did, this run stops at once: green, no Apify call, no
commit. Manual runs don't ask.

    python ci_guard.py      # in GitHub Actions: prints why, writes skip=true/false to $GITHUB_OUTPUT

Needs GITHUB_TOKEN (permission actions: read), GITHUB_REPOSITORY, GITHUB_RUN_ID and GITHUB_RUN_NUMBER (set by
GitHub). Standard library only, so the job installs nothing.
"""
import json
import os
import urllib.request
from datetime import datetime, timezone

API = "https://api.github.com"
WORKFLOW = "update.yml"


def earlier_run_today(runs, my_id, my_number, today):
    """The first run of the workflow that started today (UTC) before this one (lower run number), or None.
    Runs that started after this one don't count, so of two runs queued together only the second stops."""
    for r in sorted(runs, key=lambda r: int(r.get("run_number") or 0)):
        if r.get("id") == my_id or str(r.get("created_at") or "")[:10] != today:
            continue
        if int(r.get("run_number") or 0) < my_number:
            return r
    return None


def fetch_runs(repo, token, today, opener=urllib.request.urlopen):
    """Today's runs of the workflow, from the GitHub API."""
    req = urllib.request.Request(
        f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/runs?created=%3E%3D{today}&per_page=100",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "lausanne-events-guard"})
    with opener(req, timeout=20) as r:
        return json.load(r).get("workflow_runs", [])


def main(env=None, now=None, opener=urllib.request.urlopen):
    """True = stop (another run already started today)."""
    env = os.environ if env is None else env
    today = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    skip = False
    try:
        runs = fetch_runs(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"], today, opener)
        prev = earlier_run_today(runs, int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_NUMBER"]), today)
        if prev:
            skip = True
            print(f"Run #{prev.get('run_number')} ({prev.get('event')}, {prev.get('status')}) already started today "
                  f"at {prev.get('created_at')}: this run stops here (no Apify call, no commit).")
        else:
            print(f"No other run started earlier today ({today} UTC): doing the normal run.")
    except Exception as e:          # can't tell: a possible second run beats a missed day (the credit guard still applies)
        print(f"::warning::Couldn't check today's runs ({type(e).__name__}: {e}); doing the normal run.")
    out = env.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"skip={'true' if skip else 'false'}\n")
    return skip


if __name__ == "__main__":
    main()
