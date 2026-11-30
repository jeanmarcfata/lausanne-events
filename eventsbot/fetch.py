"""Step 1: get recent posts from the accounts, through an Apify scraper.

Uses Apify's plain HTTP API (no SDK), so it keeps working across library versions:
start a run -> wait for it -> download its dataset.
"""
import csv
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config

API = "https://api.apify.com/v2"

# Apify's gateway sometimes answers 502 for a second. Reads (run status, results) are tried again;
# starting a run never is: a retry there could start, and bill, a second run.
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_WAITS = (5, 10, 20, 40, 60)       # seconds before tries 2..6: about 2 min 15 s in all
session = requests.Session()            # the selftest swaps these two for fakes
sleep = time.sleep


class FetchError(RuntimeError):
    pass


def load_accounts(path):
    """Read handles from a .txt file (one per line) or from the sheet exported as .csv
    (uses its 'Instagram' column)."""
    path = Path(path)
    handles = []
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                h = (row.get("Instagram") or "").strip()
                if h:
                    handles.append(h)
    else:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                handles.append(line.split()[0])
    cleaned = []
    for h in handles:
        h = h.strip().lstrip("@")
        if "instagram.com/" in h:
            h = h.split("instagram.com/", 1)[1]
        h = h.strip("/").split("/")[0].split("?")[0]
        if h and h not in cleaned:
            cleaned.append(h)
    return cleaned


def _headers():
    if not config.APIFY_TOKEN:
        raise FetchError("APIFY_TOKEN is missing. Put it in the .env file (see README step 3).")
    return {"Authorization": f"Bearer {config.APIFY_TOKEN}"}


def _get(url, what, params=None, timeout=90):
    """GET from the Apify API and return the JSON answer. A temporary problem (429 / 5xx answer, lost
    connection, timeout) is tried again, up to len(RETRY_WAITS) + 1 tries, always for the same run: a GET
    only reads, so a retry can't bill anything. Anything else, or still failing after the last try:
    FetchError."""
    tries = len(RETRY_WAITS) + 1
    for n in range(1, tries + 1):
        try:
            r = session.get(url, params=params, headers=_headers(), timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as e:
            problem = f"{type(e).__name__}, no answer"
        except requests.RequestException as e:
            raise FetchError(f"{type(e).__name__} while {what}; "
                             "check it in the Apify console.") from None
        else:
            if r.status_code < 400:
                try:
                    return r.json()
                except ValueError:
                    raise FetchError(f"Apify sent an unreadable answer while {what}; "
                                     "check it in the Apify console.") from None
            if r.status_code not in RETRY_STATUS:
                raise FetchError(f"Apify answered {r.status_code} while {what}: {r.text[:300]} "
                                 "- check it in the Apify console.")
            problem = f"HTTP {r.status_code}"
        if n < tries:
            wait = RETRY_WAITS[n - 1]
            print(f"    Apify hiccup ({problem}) while {what}, trying again in {wait} s (try {n + 1}/{tries})...")
            sleep(wait)
    raise FetchError(f"Apify still failing after {tries} tries ({problem}) while {what}; "
                     "check it in the Apify console.")


def run_scraper(handles, newer_than_iso, posts_per_account=None, max_items=None, skip_pinned=True, timeout_s=1800):
    """Run the scraper for these handles; return the raw items it found. Any problem: FetchError.
    newer_than_iso=None: no date limit (used to check whether an account is private)."""
    run_input = {
        "username": handles,                      # the official actor takes usernames here
        "resultsLimit": posts_per_account or config.POSTS_PER_ACCOUNT,
        "skipPinnedPosts": skip_pinned,           # pinned posts ignore the date filter, so skip them
    }
    if newer_than_iso:
        run_input["onlyPostsNewerThan"] = newer_than_iso   # e.g. "2026-11-20" or "3 days"
    params = {"maxItems": max_items or config.MAX_POSTS_PER_RUN}  # caps what a pay-per-result run can charge
    # Starting the run is NOT tried again: if the answer got lost, the run may have started anyway,
    # and a retry would start (and bill) a second one. The next bot run asks again.
    not_retried = "Not tried again (that could start a second billed run); the next bot run will."
    try:
        r = session.post(f"{API}/acts/{config.APIFY_ACTOR}/runs", json=run_input, params=params,
                         headers=_headers(), timeout=60)
    except requests.RequestException as e:
        raise FetchError(f"No answer from Apify when starting the run ({type(e).__name__}). {not_retried} "
                         "If a run started anyway, it's in the Apify console.") from None
    if r.status_code >= 500:
        raise FetchError(f"Apify had a problem starting the run ({r.status_code}). {not_retried} "
                         "If a run started anyway, it's in the Apify console.")
    if r.status_code >= 400:
        raise FetchError(f"Apify refused to start the run ({r.status_code}): {r.text[:500]}")
    try:
        run = r.json()["data"]
        run_id, dataset_id = run["id"], run["defaultDatasetId"]
    except (ValueError, KeyError, TypeError):
        raise FetchError("Apify's answer to starting the run was unreadable; check the Apify console.") from None
    print(f"  Apify run started ({run_id}), waiting for it to finish...")

    try:
        deadline = time.time() + timeout_s
        status = run.get("status")
        while status in (None, "READY", "RUNNING"):
            if time.time() > deadline:
                raise FetchError(f"Apify run {run_id} took too long; check it in the Apify console.")
            status = _get(f"{API}/actor-runs/{run_id}", f"checking on Apify run {run_id}",
                          params={"waitForFinish": 60}, timeout=90)["data"]["status"]
        if status != "SUCCEEDED":
            raise FetchError(f"Apify run {run_id} ended with status {status}; open it in the Apify console to see why.")
        return _get(f"{API}/datasets/{dataset_id}/items", f"downloading the results of Apify run {run_id}",
                    params={"clean": "true", "format": "json"}, timeout=120)
    except (KeyError, TypeError) as e:
        raise FetchError(f"Apify sent an unexpected answer for run {run_id} ({type(e).__name__}); "
                         "check it in the Apify console.") from None


def credit_left():
    """(USD left of this billing period's Apify credit, last day of the period as 'YYYY-MM-DD'), from the
    same API as Billing / Usage in the Apify Console. Problem: FetchError."""
    data = _get(f"{API}/users/me/limits", "checking the Apify credit")
    try:
        d = data["data"]
        left = float(d["limits"]["maxMonthlyUsageUsd"]) - float(d["current"]["monthlyUsageUsd"])
        end = str((d.get("monthlyUsageCycle") or {}).get("endAt") or "")[:10]
    except (KeyError, TypeError, ValueError):
        raise FetchError("Apify's answer about the credit was unreadable.") from None
    return left, end


def _handle_from_url(url):
    if "instagram.com/" not in (url or ""):
        return ""
    return url.split("instagram.com/", 1)[1].strip("/").split("/")[0].split("?")[0]


def account_error(item):
    """For an error row of the scraper: (handle, kind), else None. kind is
    'not_found' ("Profile does not exist"), 'private' ("Restricted access ... The account is private"),
    'blocked' (the scraper's request was blocked: says nothing about the account), or
    'empty' ("Empty or private data for provided input": a private account, or a public one with no
    posts in the asked period; the scraper doesn't tell these apart)."""
    if not isinstance(item, dict) or not item.get("error"):
        return None
    # a "private" row names the account in 'username'; its url is a post's url
    handle = item.get("username") or _handle_from_url(item.get("inputUrl") or item.get("url"))
    if not handle:
        return None
    err, desc = item.get("error"), (item.get("errorDescription") or "").lower()
    if err == "not_found":
        kind = "not_found"
    elif err == "restricted_page" or "account is private" in desc:
        kind = "private"
    elif item.get("requestErrorMessages"):
        kind = "blocked"
    else:
        kind = "empty"
    return handle.lstrip("@"), kind


def asked_account(item):
    """The account a post was fetched for. Not always its owner: an account's latest post is often a
    collab post owned by another account."""
    return (_handle_from_url(item.get("inputUrl")) or item.get("ownerUsername") or "").lower()


def normalize(item):
    """Turn one scraper item into our post dict, or None if it isn't a usable post.
    Tolerant of field-name differences between scrapers."""
    if not isinstance(item, dict) or item.get("error"):
        return None
    pid = str(item.get("id") or item.get("post_id") or item.get("shortCode") or item.get("shortcode") or "")
    if not pid:
        return None
    owner = item.get("ownerUsername") or item.get("username") or (item.get("owner") or {}).get("username") or ""
    short = item.get("shortCode") or item.get("shortcode")
    url = item.get("url") or item.get("post_url") or (f"https://www.instagram.com/p/{short}/" if short else "")
    posted = item.get("timestamp") or item.get("takenAt") or item.get("taken_at") or item.get("date") or ""
    if isinstance(posted, (int, float)):
        posted = datetime.fromtimestamp(posted, tz=timezone.utc).isoformat()
    caption = item.get("caption") or item.get("text") or ""
    if isinstance(caption, dict):
        caption = caption.get("text", "")

    images = []
    for key in ("images", "imageUrls", "image_urls"):
        val = item.get(key)
        if isinstance(val, list):
            images += [v if isinstance(v, str) else (v or {}).get("url", "") for v in val]
    for child in item.get("childPosts") or []:
        if isinstance(child, dict) and child.get("displayUrl"):
            images.append(child["displayUrl"])
    for key in ("displayUrl", "imageUrl", "image_url", "thumbnailUrl"):
        if item.get(key):
            images.insert(0, item[key])
    seen, uniq = set(), []
    for u in images:
        if u and u not in seen:
            seen.add(u)
            uniq.append(u)

    location = item.get("locationName")
    if not location and isinstance(item.get("location"), dict):
        location = item["location"].get("name")

    return {
        "id": pid,
        "owner": owner,
        "url": url,
        "posted_at": str(posted),
        "caption": caption,
        "image_urls": uniq,
        "location": location,
    }


CAMPUSES = {"EPFL", "UNIL", "EPFL + UNIL"}


def load_account_info(path):
    """Names and campus of each account, from the notes in accounts.txt:
    'agepoly   # AGEPoly (EPFL student union) (EPFL)' -> {'agepoly': {'name': 'AGEPoly (EPFL student union)',
    'campus': 'EPFL'}}. Accounts without a note just get their handle as name."""
    info = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "#" not in line or not line.split("#", 1)[0].strip():
            continue
        handle, note = line.split("#", 1)
        handle, note = handle.strip().split()[0].lstrip("@"), note.strip()
        campus = ""
        if note.endswith(")") and "(" in note:
            inner = note[note.rindex("(") + 1:-1].strip()
            if inner in CAMPUSES:
                campus, note = inner, note[:note.rindex("(")].strip()
        info[handle.lower()] = {"name": note or handle, "campus": campus}
    return info
