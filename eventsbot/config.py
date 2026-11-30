"""Settings, read from the .env file next to run.py."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:  # python-dotenv not installed: fall back to real env vars
    pass


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name, default):
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


APIFY_TOKEN = os.getenv("APIFY_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

# Which Apify scraper to use. The official one is maintained by Apify itself.
APIFY_ACTOR = os.getenv("APIFY_ACTOR", "apify~instagram-post-scraper").strip().replace("/", "~")

# Which Gemini model reads the flyers. Pick one marked "Free of charge" on
# Google's pricing page / your AI Studio rate-limit page.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

# Stronger model, only for posts with many images (newsletters, weekly calendars with small text).
# Its free tier is small (20/day for gemini-3.8-flash), so it's used at most STRONG_MAX_PER_RUN times.
# Set GEMINI_MODEL_STRONG= (empty) to turn this off.
GEMINI_MODEL_STRONG = os.getenv("GEMINI_MODEL_STRONG", "gemini-3.8-flash").strip()
STRONG_MIN_IMAGES = _int("STRONG_MIN_IMAGES", 4)
STRONG_MAX_PER_RUN = _int("STRONG_MAX_PER_RUN", 15)
# A Gemini request with no answer after this many seconds is given up and tried once more (when Gemini is
# overloaded, a request can otherwise hang for many minutes).
GEMINI_TIMEOUT_S = _int("GEMINI_TIMEOUT_S", 120)

# Cost and rate guards
POSTS_PER_ACCOUNT = _int("POSTS_PER_ACCOUNT", 5)        # max posts fetched per account per run
MAX_POSTS_PER_RUN = _int("MAX_POSTS_PER_RUN", 300)      # hard cap on posts Apify returns (= max you pay for)
SECONDS_BETWEEN_AI_CALLS = _float("SECONDS_BETWEEN_AI_CALLS", 5)  # 12 calls/min: under Flash Lite's free 15/min
MAX_IMAGES_PER_POST = _int("MAX_IMAGES_PER_POST", 10)   # carousel: read up to N images (newsletters need them all)
FIRST_RUN_DAYS = _int("FIRST_RUN_DAYS", 7)              # how far back the very first run looks
# Saving Apify credit: Apify also bills a row for each account with nothing new. So accounts that
# posted in the last ACTIVE_DAYS are checked every run; the quiet ones only every FULL_SWEEP_DAYS.
ACTIVE_DAYS = _int("ACTIVE_DAYS", 30)
FULL_SWEEP_DAYS = _int("FULL_SWEEP_DAYS", 6)
# An account added to accounts.txt (never fetched before) gets its own fetch of this many days on the
# next run, instead of waiting for the weekly check of quiet accounts.
NEW_ACCOUNT_DAYS = _int("NEW_ACCOUNT_DAYS", 14)
NEW_ACCOUNT_CHUNK = _int("NEW_ACCOUNT_CHUNK", 40)        # new accounts are fetched in groups of this size
# Private accounts (and handles that don't exist) are skipped and checked again every this many days.
PRIVATE_RECHECK_DAYS = _int("PRIVATE_RECHECK_DAYS", 30)
UNCLEAR_RUNS = _int("UNCLEAR_RUNS", 3)                   # no clear answer this many runs in a row: treated as private
# Holiday pause: scheduled GitHub runs on these days (UTC dates, both ends included) don't call Apify; they
# still read the stored posts and update the website, so past events drop off. Manual runs still fetch.
# Several periods: separate them with commas, e.g. "2026-12-20..2027-01-04, 2027-07-15..2027-08-15".
# "" = no pause.
FETCH_PAUSE = os.getenv("FETCH_PAUSE", "2026-12-20..2027-01-04").strip()
# Apify credit guard: before fetching, the credit left this billing period must cover the run's estimated
# cost (APIFY_USD_PER_ROW per account asked, +20% for accounts with several new posts) plus this margin.
APIFY_USD_PER_ROW = _float("APIFY_USD_PER_ROW", 0.0027)
APIFY_CREDIT_MARGIN_USD = _float("APIFY_CREDIT_MARGIN_USD", 0.10)
SITE_DIR = ROOT / "docs"                                # the website (Cloudflare Pages and GitHub Pages serve it)
# The website's official address (Cloudflare Pages). The old GitHub Pages address redirects here: the same
# address is written in docs/index.html (redirect, og:image), which the selftest checks.
SITE_URL = "https://leplan-lausanne.pages.dev"
LOGO_DIR = SITE_DIR / "logos"                           # the accounts' profile pictures, 96 px (logos.py)

DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
DB_PATH = DATA_DIR / "events.sqlite"
