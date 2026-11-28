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


def run_scraper(handles, newer_than_iso, posts_per_account=None, max_items=None, skip_pinned=True, timeout_s=1800):
    """Run the scraper for these handles; return the raw items it found.
    newer_than_iso=None: no date limit (used to check whether an account is private)."""
    run_input = {
        "username": handles,                      # the official actor takes usernames here
        "resultsLimit": posts_per_account or config.POSTS_PER_ACCOUNT,
        "skipPinnedPosts": skip_pinned,           # pinned posts ignore the date filter, so skip them
    }
    if newer_than_iso:
        run_input["onlyPostsNewerThan"] = newer_than_iso   # e.g. "2026-11-20" or "3 days"
    params = {"maxItems": max_items or config.MAX_POSTS_PER_RUN}  # caps what a pay-per-result run can charge
    r = requests.post(f"{API}/acts/{config.APIFY_ACTOR}/runs", json=run_input, params=params,
                      headers=_headers(), timeout=60)
    if r.status_code >= 400:
        raise FetchError(f"Apify refused to start the run ({r.status_code}): {r.text[:500]}")
    run = r.json()["data"]
    run_id, dataset_id = run["id"], run["defaultDatasetId"]
    print(f"  Apify run started ({run_id}), waiting for it to finish...")

    deadline = time.time() + timeout_s
    status = run.get("status")
    while status in (None, "READY", "RUNNING"):
        if time.time() > deadline:
            raise FetchError(f"Apify run {run_id} took too long; check it in the Apify console.")
        r = requests.get(f"{API}/actor-runs/{run_id}", params={"waitForFinish": 60},
                         headers=_headers(), timeout=90)
        r.raise_for_status()
        status = r.json()["data"]["status"]
    if status != "SUCCEEDED":
        raise FetchError(f"Apify run {run_id} ended with status {status}; open it in the Apify console to see why.")

    r = requests.get(f"{API}/datasets/{dataset_id}/items", params={"clean": "true", "format": "json"},
                     headers=_headers(), timeout=120)
    r.raise_for_status()
    return r.json()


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
