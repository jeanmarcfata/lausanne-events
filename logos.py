"""The accounts' Instagram profile pictures, shown next to their name on the website (docs/logos/).

    python logos.py          # download the missing ones: one Apify run, only for accounts with no file yet
    python logos.py --tidy   # no Apify call: convert pictures you added by hand to the website's format

Only the small round profile picture is kept, as docs/logos/<handle>.jpg (96x96 JPEG). Nothing else from
the profile is stored, and never the Instagram picture links.
- An existing file is never overwritten, so a picture you put there yourself stays.
- Your own picture: drop it in docs/logos/ as <handle>.jpg, .png or .webp (any size) and run --tidy
  (a download run tidies first too).
- Handles in logos_optout.txt are never downloaded, and their picture is deleted.
Manual only, no schedule: GitHub -> Actions -> "Download logos" -> "Run workflow" (= `gh workflow run logos.yml`).
"""
import argparse
import io
import os
import re
import sys
import time

import requests
from PIL import Image, ImageOps

from eventsbot import config, fetch

ACTOR = "apify~instagram-profile-scraper"
SIZE, QUALITY = 96, 80
DROPPED = (".jpg", ".jpeg", ".png", ".webp")             # picture files --tidy converts
HANDLE = re.compile(r"^[a-z0-9_][a-z0-9._]{0,29}$")       # what an Instagram handle looks like (lower case)
ACCOUNTS = config.ROOT / "accounts.txt"
OPTOUT = config.ROOT / "logos_optout.txt"
BAD_PICTURE = (OSError, ValueError, Image.DecompressionBombError)
http = requests.Session()                                 # the selftest swaps these two for fakes
sleep = time.sleep


def square_jpeg(data):
    """Any picture (bytes) -> 96x96 JPEG (bytes): centred square crop, transparent parts on white."""
    with Image.open(io.BytesIO(data)) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            white = Image.new("RGB", im.size, "white")
            white.paste(im, mask=im.getchannel("A"))
            im = white
        im = ImageOps.fit(im.convert("RGB"), (SIZE, SIZE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=QUALITY, optimize=True)
        return out.getvalue()


def is_final(path):
    """Already in the website's format (96x96 JPEG): left as it is."""
    try:
        with Image.open(path) as im:
            return im.format == "JPEG" and im.size == (SIZE, SIZE) and im.mode == "RGB"
    except BAD_PICTURE:
        return False


def save_new(path, data):
    """Write the file only if it doesn't exist yet (never overwrites). True if written."""
    try:
        with open(path, "xb") as f:
            f.write(data)
        return True
    except FileExistsError:
        return False


def pictures():
    """{handle (lower case): [its picture files]} for the pictures in docs/logos/."""
    found = {}
    if config.LOGO_DIR.is_dir():
        for p in sorted(config.LOGO_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in DROPPED and not p.name.startswith("."):
                found.setdefault(p.stem.lower(), []).append(p)
    return found


def load_optout():
    return {h.lower() for h in fetch.load_accounts(OPTOUT)} if OPTOUT.exists() else set()


def remove_optouts(optout):
    """Delete the picture of each handle in logos_optout.txt. Returns those handles."""
    gone = []
    for handle, files in pictures().items():
        if handle in optout:
            for p in files:
                p.unlink()
            gone.append(handle)
    return gone


def tidy():
    """Turn each picture added by hand (<handle>.jpg/.jpeg/.png/.webp, any size, any case) into
    <handle>.jpg, 96x96, replacing the original. A .png/.webp/.jpeg dropped next to an existing
    <handle>.jpg replaces it. Returns (converted file names, problems)."""
    done, problems = [], []
    for handle, files in pictures().items():
        dest = config.LOGO_DIR / f"{handle}.jpg"
        dropped = [p for p in files if p.name != dest.name]      # other format, or capitals in the name
        if not dropped and is_final(dest):
            continue
        if not HANDLE.match(handle):
            problems.append(f"{files[0].name}: the name isn't an Instagram handle (name it <handle>.jpg)")
            continue
        if len(dropped) > 1:
            problems.append(f"several pictures for @{handle} ({', '.join(p.name for p in dropped)}): keep only one")
            continue
        src = dropped[0] if dropped else dest
        try:
            data = square_jpeg(src.read_bytes())
        except BAD_PICTURE:
            problems.append(f"{src.name}: not a picture that can be read")
            continue
        tmp = config.LOGO_DIR / f".{handle}.tmp"
        tmp.write_bytes(data)
        for p in files:              # the original (on Windows "AGEPoly.jpg" and "agepoly.jpg" are one file)
            p.unlink()
        os.replace(tmp, dest)
        done.append(src.name)
    return done, problems


def run_profiles(handles, timeout_s=1800):
    """One run of the profile scraper for these handles: (rows, run info incl. its cost). Same REST calls
    as fetch.run_scraper: starting the run is never tried again (a retry could start, and bill, a second
    run); reading its status and results goes through fetch._get, which retries Apify hiccups.
    maxItems = number of handles asked, so it can't bill more. Any problem: fetch.FetchError."""
    try:
        r = fetch.session.post(f"{fetch.API}/acts/{ACTOR}/runs", json={"usernames": handles},
                               params={"maxItems": len(handles)}, headers=fetch._headers(), timeout=60)
    except requests.RequestException as e:
        raise fetch.FetchError(f"No answer from Apify when starting the run ({type(e).__name__}). Not tried again "
                               "(that could start a second billed run); if a run started anyway, it's in "
                               "the Apify console.") from None
    if r.status_code >= 400:
        raise fetch.FetchError(f"Apify didn't start the run ({r.status_code}): {r.text[:300]} - not tried again "
                               "(that could start a second billed run).")
    try:
        run = r.json()["data"]
        run_id, dataset = run["id"], run["defaultDatasetId"]
    except (ValueError, KeyError, TypeError):
        raise fetch.FetchError("Apify's answer to starting the run was unreadable; check the Apify console.") from None
    print(f"  Apify run started ({run_id}), waiting for it to finish...")
    try:
        deadline = time.time() + timeout_s
        while run.get("status") in (None, "READY", "RUNNING"):
            if time.time() > deadline:
                raise fetch.FetchError(f"Apify run {run_id} took too long; check it in the Apify console.")
            run = fetch._get(f"{fetch.API}/actor-runs/{run_id}", f"checking on Apify run {run_id}",
                             params={"waitForFinish": 60})["data"]
        if run["status"] != "SUCCEEDED":
            raise fetch.FetchError(f"Apify run {run_id} ended with status {run['status']}; "
                                   "open it in the Apify console to see why.")
        rows = fetch._get(f"{fetch.API}/datasets/{dataset}/items", f"downloading the results of Apify run {run_id}",
                          params={"clean": "true", "format": "json"}, timeout=120)
    except (KeyError, TypeError) as e:
        raise fetch.FetchError(f"Apify sent an unexpected answer for run {run_id} ({type(e).__name__}); "
                               "check it in the Apify console.") from None
    try:                             # read again for the final cost (the figure the Apify console shows)
        run = fetch._get(f"{fetch.API}/actor-runs/{run_id}", f"reading the cost of Apify run {run_id}")["data"]
    except (fetch.FetchError, KeyError, TypeError):
        pass
    return rows, run


def download_picture(url):
    """The picture's bytes, or None if it can't be downloaded (tried twice)."""
    for attempt in (1, 2):
        try:
            r = http.get(url, timeout=30)
            if r.status_code == 200 and r.content:
                return r.content
        except requests.RequestException:
            pass
        if attempt == 1:
            sleep(3)
    return None


def download(accounts, optout):
    """Ask Apify for the accounts that have no picture yet; save each as <handle>.jpg.
    Returns (saved handles, {handle: why it got none}, private accounts saved, run info)."""
    have = set(pictures())
    missing, todo = {}, []
    for h in accounts:
        low = h.lower()
        if low in have or low in optout:
            continue
        if HANDLE.match(low):
            todo.append(low)
        else:
            missing[low] = "not a valid Instagram handle"
    if not todo:
        return [], missing, [], None
    print(f"Asking Apify for the profile pictures of {len(todo)} account(s)...")
    rows, run = run_profiles(todo)
    asked, seen, saved, private = set(todo), set(), [], []
    for row in rows if isinstance(rows, list) else []:
        err = fetch.account_error(row)
        if err:
            h, kind = err[0].lower(), err[1]
            if h in asked and h not in seen:
                missing[h] = "not found on Instagram" if kind == "not_found" else f"the scraper answered '{kind}'"
            continue
        if not isinstance(row, dict):
            continue
        h = (row.get("username") or "").lower()
        if h not in asked:
            h = fetch._handle_from_url(row.get("inputUrl")).lower()
        if h not in asked or h in seen:
            continue
        seen.add(h)
        missing.pop(h, None)
        if row.get("fullName"):                  # helps give the account a clean name in accounts.txt
            print(f"  @{h}: Instagram name \"{row['fullName']}\"")
        url = row.get("profilePicUrlHD") or row.get("profilePicUrl")
        data = url and download_picture(url)
        if not url:
            missing[h] = "no profile picture"
        elif data is None:
            missing[h] = "the picture couldn't be downloaded"
        else:
            try:
                jpg = square_jpeg(data)
            except BAD_PICTURE:
                missing[h] = "the picture couldn't be read"
                continue
            if save_new(config.LOGO_DIR / f"{h}.jpg", jpg):   # never replaces a file already there
                saved.append(h)
                if row.get("private"):
                    private.append(h)
    for h in todo:
        if h not in seen and h not in missing:
            missing[h] = "no answer from the scraper (try again later)"
    return saved, missing, private, run


def folder_report():
    files = [p for p in config.LOGO_DIR.iterdir() if p.is_file() and p.suffix.lower() in DROPPED]
    kb = sum(p.stat().st_size for p in files) / 1024
    return f"docs/logos/ now holds {len(files)} picture(s), {kb:.0f} KB in all."


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tidy", action="store_true",
                    help="only convert the pictures added by hand to 96x96 JPEG (no Apify call)")
    args = ap.parse_args(argv)
    config.LOGO_DIR.mkdir(parents=True, exist_ok=True)

    optout = load_optout()
    for h in remove_optouts(optout):
        print(f"Deleted the picture of @{h} (it's in logos_optout.txt).")
    done, problems = tidy()
    for name in done:
        print(f"Converted {name} -> {SIZE}x{SIZE} .jpg")
    for p in problems:
        print(f"Not converted: {p}")
    if args.tidy:
        print(folder_report())
        return

    accounts = fetch.load_accounts(ACCOUNTS)
    try:
        saved, missing, private, run = download(accounts, optout)
    except fetch.FetchError as e:
        print(folder_report())
        print(f"::error::{e}")
        sys.exit(1)
    if run is None:
        print("Every account already has a picture (or is in logos_optout.txt): no Apify run.")
    else:
        print(f"Saved {len(saved)} new picture(s)" + (f", {len(private)} of them from private accounts." if private else "."))
    if missing:
        print(f"No picture for {len(missing)} account(s):")
        for h, why in sorted(missing.items()):
            print(f"  @{h}: {why}")
    print(folder_report())
    if run is not None:
        cost = run.get("usageTotalUsd")
        print(f"Apify run {run.get('id')}: cost " + (f"${cost:.4f}" if isinstance(cost, (int, float)) else "unknown")
              + " (same figure as in the Apify console).")


if __name__ == "__main__":
    main()
