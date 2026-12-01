# Lausanne campus events bot — notes for Claude Code

## What this is
A Python bot that collects upcoming events from the public Instagram posts of ~130 EPFL/UNIL
student associations and venues, and publishes them:

1. `run.py` — fetches new posts with the Apify actor `apify/instagram-post-scraper` (plain REST,
   `eventsbot/fetch.py`), has Gemini read each caption + flyer images (`eventsbot/extract.py`),
   stores posts and events in SQLite (`data/events.sqlite`), merges duplicates (`eventsbot/dedupe.py`).
2. `digest.py` — writes the weekly Instagram digest (`out/`).
3. `export.py` — writes `docs/events.json`, the only file the website reads.
4. `docs/` — the website (static). Official address **https://leplan-lausanne.pages.dev** (Cloudflare Pages,
   deploys `docs/` on every push to main, bot commits included). The old GitHub Pages address
   (jeanmarcfata.github.io/lausanne-events/) is still served: a script at the top of `docs/index.html` and of
   `share/week.html` (`share.REDIRECT`) sends `*.github.io` visitors to the same path/query on pages.dev.
   Absolute URLs (og:image, canonical) use `config.SITE_URL`'s address. See BUILD_BRIEF.md.
5. `logos.py` — one-time download of the accounts' profile pictures into `docs/logos/` (Apify actor
   `apify~instagram-profile-scraper`), run by hand with the "Download logos" workflow (`logos.yml`, no cron).
6. `share.py` — the weekly Instagram carousel from `docs/events.json` (no Apify, no Gemini): 1080x1350 PNG
   slides drawn with Pillow + Inter (`fonts/`, OFL), `caption.txt` and `week.html` in `docs/share/` (not linked
   from the site; Jean Marc posts by hand). Workflow `share.yml`: Sundays 15:00 UTC + manual (input `from`).
   Caption: only the highlights' organisers are @mentioned (5 max); the rest are "Tag people" tags per slide.
7. `icons.py` — favicon, home-screen icons and og:image (`docs/og-image.png`) from `leplan-logo-1080.png`.
8. `functions/api/[[route]].js` — the only backend: anonymous "Intéressé·e · Interested" counts. Cloudflare
   Pages Function + D1 bound as `DB` (tables: `migrations/`, applied by hand in the D1 console).
   `POST /api/interest {event_key, on, device}`, `GET /api/counts` (~60 s cache). event_key = `savedKey()` of
   `docs/app.js`. Stores no IPs (daily-salted HMAC for rate limits only) and no device ids (hash with the event
   key). No DB binding -> 503, and the site hides counts. Display threshold: `COUNT_THRESHOLD` in config.js.
   Tests: `selftest_functions.mjs` (D1 played by Node's built-in SQLite).
   Front end (`docs/app.js`): corner ☆ + count, instant update then server correction, pop/burst/count roll
   (Web Animations, transform/opacity only, off with prefers-reduced-motion), Android `navigator.vibrate(12)` on
   save, iPhone label-over-switch overlay (`IOS_HAPTIC_OVERLAY`), first-save toast, "Ce soir" (Today after 17:00),
   in-app browser banner + `#adopt=` hand-over (saves + device id), View Transitions on tab switches.
   Test page: `docs/share/haptics-test.html` (unlisted).

GitHub Actions (`.github/workflows/update.yml`) runs steps 1-3 every 3 days at 05:17 UTC (cron `17 5 */3 * *`)
and commits `docs/events.json`. Scheduled runs skip Apify during `FETCH_PAUSE` (`eventsbot/config.py`) and when
the Apify credit left is too low for the run (that run ends red); they still read stored posts and publish.
Safety net: a second cron (`47 9 */3 * *`); a `guard` job (`ci_guard.py`, GITHUB_TOKEN with actions: read) makes
every scheduled run stop (green) if another run already started earlier that UTC day. Manual runs skip the guard.

Accounts: `accounts.txt` (handle + `# Name (Campus)` note). Settings: `.env` (see `.env.example`).

## Owner
Jean Marc, EPFL MSc Data Science student. Windows + PowerShell. Use `.venv\Scripts\python` (activation
can be blocked by execution policy). Explain steps he must do himself plainly, one at a time.

## Rules
- Never print, log, echo or commit API keys. `.env`, `data/`, `out/`, `.venv/` stay out of git.
  When secrets are needed on GitHub, ask Jean Marc to run `gh secret set NAME` himself.
- Everything must stay free: public GitHub repo (free Actions minutes + GitHub Pages), Cloudflare Pages free
  plan (500 deploys a month; we push ~15-20; Functions 100k requests/day; D1 5 GB, 5M rows read and 100k
  written a day), Apify free plan,
  Gemini free tier. Don't add paid services or anything needing a credit card.
- `python selftest.py` must pass after every change (offline, no keys needed). Add a check for new logic.
- Don't change the AI rules (`RULES` in `eventsbot/extract.py`) unless asked.
- Don't re-host Instagram images or flyers anywhere (copyright; links expire). Link to the post instead.
  One exception: each account's profile picture, 96x96 JPEG, in `docs/logos/<handle>.jpg` (made by
  `logos.py`; never the Instagram picture links). Handles in `logos_optout.txt` are never downloaded and
  their picture is deleted. `logos.py` never overwrites an existing file (pictures added by hand stay).
  The carousel (`share.py`) follows the same rule: only these profile pictures, never flyers or post images.
- Free-tier limits: Gemini 3.5 Flash Lite 15 req/min, 500/day; Gemini 3.8 Flash 20/day (used only for
  posts with 4+ images). Apify bills a row per account even when it has nothing new: keep the
  active/quiet fetch plan in `run.py`. Apify's free credit is $5 per billing period; the every-3-days
  schedule uses about $3.30 a month, so don't make runs more frequent without redoing that estimate.
- Keep it simple: no frameworks or build step for the website, no database server, and no backend beyond the
  one Pages Function for the interest counts. Never put Cloudflare tokens or account ids in the repo.

## Useful commands
```
.venv\Scripts\python selftest.py                 # offline test
.venv\Scripts\python run.py                      # fetch + read (needs .env)
.venv\Scripts\python run.py --no-fetch --redo    # re-read stored posts after rule changes
.venv\Scripts\python digest.py                   # weekly digest -> out/
.venv\Scripts\python export.py                   # website data -> docs/events.json
.venv\Scripts\python logos.py --tidy             # pictures dropped in docs/logos/ -> 96x96 <handle>.jpg (no Apify)
gh workflow run logos.yml                        # download the missing profile pictures (one Apify run)
gh workflow run update.yml -f fetch=false        # GitHub run without Apify: read stored posts, export, publish
.venv\Scripts\python share.py                    # weekly Instagram carousel -> docs/share/
gh workflow run share.yml                        # same on GitHub, commits docs/share/
gh workflow run share.yml -f from=2026-12-01     # carousel for the 7 days from that day (posting mid-week)
.venv\Scripts\python icons.py                    # site icons + link preview from leplan-logo-1080.png
```
