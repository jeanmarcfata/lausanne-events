# Lausanne campus events bot

Reads the Instagram posts of EPFL/UNIL associations, lets an AI pull out the events, merges
duplicates, and writes the weekly digest for you. You only check it and post it.

```
Instagram (via Apify)  ->  AI reads caption + flyer (Gemini)  ->  events database  ->  weekly digest
     run.py                        run.py                          data/events.sqlite      digest.py
```

Runs on your laptop. Free: Apify's free plan + Gemini's free tier. No credit card needed for either.

**The website: https://leplan-lausanne.pages.dev** (Cloudflare Pages, free plan; it deploys `docs/` by itself
after every push to `main`, the bot's commits included). The old address, `jeanmarcfata.github.io/lausanne-events`
(GitHub Pages, still on), sends visitors to the same page on the new one.

---

## Your steps (about 20 minutes, once)

### 1. Check you have Python 3.10 or newer
Open a terminal (Mac: Terminal app · Windows: PowerShell) and type:
```
python3 --version        # Mac
py --version             # Windows
```
If it's missing or older than 3.10, install it from python.org (Windows: tick "Add Python to PATH").

### 2. Install the bot
Unzip the folder somewhere (e.g. Documents), then in the terminal:

**Mac**
```
cd ~/Documents/lausanne-events-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python selftest.py
```
**Windows**
```
cd $HOME\Documents\lausanne-events-bot
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python selftest.py
```
`selftest.py` uses fake data (no keys, no internet). It must end with **All good**.
Every time you open a new terminal later, `cd` into the folder and run the `activate` line again.

### 3. Apify account → token (free, no card)
1. Sign up at apify.com (choose the Free plan).
2. In the Apify Console open **Settings → API & Integrations** and copy your **Personal API token**.

On the free plan you get $5 of usage a month. If it runs out, Apify pauses until next month;
it doesn't bill you.

### 4. Gemini key (free)
1. Go to **aistudio.google.com**, sign in, click **Get API key → Create API key**.
2. When it asks for a project, choose **Create project** and call it `events-bot`, so the bot doesn't
   share free limits with your other projects. Copy the key. Don't click "Set up billing".
3. The bot uses **gemini-3.5-flash-lite**: on the free tier it allows 15 requests/minute and 500/day.
   (Gemini 3.8 Flash only allows 20/day, too few.) Your exact limits: aistudio.google.com/rate-limit,
   project events-bot.

Note: on the free tier Google may use what you send to improve its products. Fine here, these are public posts.

### 5. Put both keys in `.env`
Copy `.env.example` to a new file named `.env` in the same folder and paste your two keys:
```
APIFY_TOKEN=apify_api_xxxxxxxx
GEMINI_API_KEY=AIzaxxxxxxxx
GEMINI_MODEL=gemini-3.5-flash-lite
SECONDS_BETWEEN_AI_CALLS=5
MAX_IMAGES_PER_POST=10
```
Never share `.env` or upload it anywhere (it's already in `.gitignore`).

### 6. First real run: 30 accounts, last 7 days
```
python run.py --start-here --days 7
```
It fetches (a minute or two), then reads each post with ~5 seconds between posts to stay under
Gemini's free limits. It prints one line per post.

**On Windows**, if `activate` is blocked, skip it and put `.venv\Scripts\` in front of `python` in every
command, e.g. `.venv\Scripts\python run.py --start-here --days 7`.

### 7. Look at the result
```
python digest.py --from 2026-11-28 --days 14
```
(use today's date). It writes three files in `out/`:
- `digest_<date>.md` — the full digest, with ⚠️ on anything the bot isn't sure about
- `digest_<date>_caption.txt` — plain text you can paste as an Instagram caption
- `digest_<date>_events.csv` — the same events as a table

**Check 10 events against the real posts.** Note what it got wrong (dates, recaps counted as
events, missing venues...) and send that to Claude. Most fixes are one rule in the prompt
(`RULES` in `eventsbot/extract.py`).

---

## Every week

| When | Command | What it does |
|---|---|---|
| Every 3 days (GitHub does it for you) | `python run.py` | new posts since the last run (active accounts every time, quiet ones once a week) |
| Wednesday evening | `python digest.py` | digest for next Thursday → the Wednesday after |
| For the website | `python export.py` | writes `docs/events.json`, the file the website reads |
| Sunday 16:00 (GitHub does it for you) | `python share.py` | the Instagram carousel for Monday → Sunday, in `docs/share/` |
| Before posting | open `out/digest_….md` | fix the ⚠️ ones, check the "no date" list, post |
| After changing the AI rules | `python run.py --no-fetch --redo` | re-reads all stored posts with the new rules (no Apify cost) |

Each run only fetches posts newer than the previous run, so you never pay twice for the same post.
Missing a few days is fine: the next run catches up. GitHub sometimes starts a scheduled run hours late or
drops it, so there is a safety net: a second schedule at 09:47 UTC on the same days. Each scheduled run first
checks (`ci_guard.py`, GitHub API) whether another run already started that day; if so it stops at once
(green, no Apify call, no commit).

**Using your sheet instead of `accounts.txt`:** download the Sheet as CSV and run
`python run.py --accounts path/to/the-file.csv` (it reads the "Instagram" column).
Or just add/remove lines in `accounts.txt`.

### Run it automatically (optional)
**Mac** — every day at 18:00 (laptop must be awake): run `crontab -e` and add one line, with your real path:
```
0 18 * * * cd /Users/YOU/Documents/lausanne-events-bot && .venv/bin/python run.py >> data/log.txt 2>&1
```
**Windows** — Task Scheduler → Create Basic Task → Daily → Program:
`C:\Users\YOU\Documents\lausanne-events-bot\.venv\Scripts\python.exe`, Arguments: `run.py`,
Start in: `C:\Users\YOU\Documents\lausanne-events-bot`.

### Weekly Instagram carousel
Every Sunday at 15:00 UTC (16:00 in Lausanne in winter) GitHub runs **Weekly carousel** (`share.yml`): `share.py`
reads `docs/events.json` and makes the carousel for the coming Monday → Sunday in `docs/share/`. You post it by hand:
open **https://leplan-lausanne.pages.dev/share/week** on your phone (not linked from the
site), save the slides (download link under each, or long-press → "Add to Photos"), then tap **Copy** under
the caption and paste it in Instagram. Under each slide, "À taguer sur cette slide" lists the organisers to
tag on that photo with Instagram's **Tag people** (each one's **Copier** button copies the handle to paste in
the search).
- Slides (1080×1350 PNG): cover (dates, events per day), one per day with events (a busy day takes two:
  at most 6 events a slide), "En cours · Ongoing" (exhibitions that started earlier), and "lien en bio".
  No flyers or post pictures: only the clubs' profile pictures from `docs/logos/`.
- `caption.txt`: intro, 3–5 highlights each with its organiser's @handle (5 @mentions at most, so a new account
  doesn't look like spam), "Programme complet : lien en bio", 5 hashtags.
- Tags on the slides: every organiser once per carousel (co-posters too), on the first slide where its event is,
  20 at most a slide (Instagram's limit per photo).
- Names and pictures come from `accounts.txt` and `docs/logos/` at that moment.
- Again by hand: `gh workflow run share.yml`, or locally `python share.py`. Run on a Monday, it makes that
  week's carousel. **Posting mid-week:** `gh workflow run share.yml -f from=2026-12-01` (or the "from" box in
  "Run workflow", or `python share.py --from 2026-12-01`): the 7 days from that day, and the cover shows them.
- Drawn with Pillow and the Inter font (`fonts/`, SIL Open Font License: free to use and redistribute).

### "Intéressé·e" counts
Each card has a **☆** in its top-right corner ("Intéressé·e"): one tap saves the event on the phone (the "Saved"
tab) and adds one to its anonymous count, shown next to the star ("★ 12") from `COUNT_THRESHOLD` on
(`docs/config.js`: 1 for the friends test, put 5 at launch). The 3 most-interested events of the coming week get
"🔥 Populaire" (only at or above the threshold). The tap answers at once (star pop, count, a small burst on save,
a short vibration on Android, a "tick" on iPhone unless `IOS_HAPTIC_OVERLAY: false`), then the server corrects
the count. The first save on a phone shows "★ Ajouté à tes events · Voir". Everything respects "reduce motion".
- **Instagram / Facebook / TikTok in-app browsers** keep their saves apart from the phone's browser. After a save
  there, a banner says so ("⋯ → Ouvrir dans le navigateur"; on Android also a button straight to Chrome). The
  page's address carries the saves and the phone's random id (`#adopt=…`), so the phone's browser takes both
  over: the saves stay, nothing is counted twice, and the address is cleaned at once.
- **Ce soir:** from 17:00 (Lausanne), "Today" shows the evening: what started at most 30 min ago until 05:00.
- **Test page** (unlisted): https://leplan-lausanne.pages.dev/share/haptics-test — does the phone tick or vibrate,
  here and inside Instagram, and does "open in browser" keep the address? "Copier les résultats" at the bottom.
- How: a Cloudflare Pages Function (`functions/api/[[route]].js`, deployed with the site on every push) and a
  free D1 database (tables in `migrations/`). `POST /api/interest`, `GET /api/counts` (cached ~60 s).
- Anonymous: no accounts. The phone keeps a random id; the database only has a hash of it with the event (one
  count per phone per event, and one phone's interests can't be linked together). IPs are never stored: only a
  hash with a salt that changes every day, for the limits (10 taps per IP per event per day, 120 requests per
  IP per hour; `LIMITS` at the top of the function). Interests in events that are over are deleted.
- If the database is missing or down, saving still works and the counts just don't show.
- Free tier: 100,000 function calls a day; D1 5 GB, 5 million rows read and 100,000 written a day.

**Setting it up (once, in the Cloudflare dashboard, no command line):**
1. Storage & Databases → D1 SQL Database → Create database → name `leplan` → Create.
2. Open `leplan` → Console → paste the whole of `migrations/0001_interest.sql` → Execute.
3. Workers & Pages → `leplan-lausanne` → Settings → Bindings → Add → D1 database →
   variable name `DB`, database `leplan` → Save.
4. Deployments → the latest one → ⋯ → Retry deployment (a binding only reaches new deployments).

### Site icon and link previews
`leplan-logo-1080.png` is the source. `python icons.py` makes the browser icon (`docs/favicon.ico`), the phone
home-screen icons (`apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, listed in `site.webmanifest`) and
`docs/og-image.png` (1200×630, the picture shown when someone shares the site's link). After changing the logo:
replace the file, run `python icons.py`, commit and push.

### Logos (the round profile pictures on the website)
Each event card shows the organiser's Instagram profile picture (96 px, in `docs/logos/<handle>.jpg`), or a
coloured circle with its initials when there's none. They are downloaded once, by hand, never on a schedule:
GitHub → Actions → **Download logos** → **Run workflow** (or `gh workflow run logos.yml`). It only asks Apify
about accounts that have no picture yet (about 0.26 cents each) and never replaces a file already there.
- **Your own picture:** put it in `docs/logos/` named `<handle>.jpg`, `.png` or `.webp` (any size), run
  `python logos.py --tidy` (turns it into a 96×96 `.jpg`, no Apify), commit and push.
- **An association wants its logo removed:** add its handle to `logos_optout.txt`, commit, push, and run
  the workflow (or `python logos.py --tidy`): the picture is deleted and never downloaded again.
- The website shows a new picture after the next "Update events" run (that's when `events.json` learns of it).

---

## Cost and limits

- **Apify:** about 0.27 cents per row returned, and Apify also bills a row for each account that has
  nothing new. So a normal run only checks accounts that posted in the last 30 days, and checks the
  quiet ones once every 6 days. GitHub runs the bot every 3 days (05:17 UTC, on days 1, 4, 7 … 31):
  about $3.30 a month of the free $5 (a run ≈ 80 rows ≈ $0.22, + ≈ $0.17 when it checks the quiet ones).
  An account you add to `accounts.txt` gets one fetch of its last 14 days on the next run.
- **Private accounts:** the scraper runs logged out, so it can't see private accounts (it never uses
  your Instagram login or cookies). An account that shows nothing is checked once more for its latest
  post; if even that is empty it counts as private: it is skipped, re-checked every 30 days, and listed
  at the end of each run (with handles that don't exist on Instagram) so you know whom to contact.
  Check **Billing / Usage** in the Apify Console once a week.
- **Credit guard:** before fetching, the bot asks Apify how much credit is left this billing period and
  compares it with the run's estimate (0.27 cents per account asked, +20%, + $0.10 margin).
  Not enough for the whole run but enough for the active accounts: it skips only the check of quiet
  accounts (that waits for a later run), fetches the active ones, and says so in the run summary (a
  warning; the run stays green). Not even enough for that: no Apify call at all; it still reads the
  stored posts and updates the website, then ends red with "Apify credit too low: $X left" (GitHub
  emails you). The credit renews at the start of the next period.
- **Holiday pause:** `FETCH_PAUSE` in `eventsbot/config.py` (now `2026-12-20..2027-01-04`). Scheduled
  runs on those days don't call Apify; they still read stored posts and update the website, so past
  events drop off. Manual runs still fetch. Several periods: separate them with commas; `""` = no pause.
- **Apify hiccups:** a short outage (a 502, a lost connection) is tried again for up to ~2 minutes,
  for the same Apify run (starting a run is never retried, so it can't bill twice). If every fetch
  of a run still fails, the bot reads what it has, then ends with an error: the GitHub run turns red
  and you get GitHub's failure email (the website is still updated). The next run catches up.
- **A GitHub run without Apify** (only reads the stored posts, then updates the website): Actions →
  **Update events** → **Run workflow** → untick **fetch**, or `gh workflow run update.yml -f fetch=false`.
- **Gemini:** free tier, 15 requests/minute and 500/day with Flash Lite. The bot spaces calls 5 s apart.
  If you see "rate limited" it waits and retries by itself. Your exact limits are in AI Studio.
  A request with no answer after 120 s is tried once more. If the stronger model (newsletters) is
  overloaded (503), that post is read with Flash Lite right away instead of waiting.
- **Not covered:** Instagram stories, and accounts that only post on Telegram.
- Scraping is against Instagram's terms. The scraper runs logged out on Apify's side, so it
  doesn't touch your own account.

## Settings (in `.env`)
| Name | Default | Meaning |
|---|---|---|
| `GEMINI_MODEL` | gemini-3.5-flash-lite | model that reads the flyers |
| `POSTS_PER_ACCOUNT` | 5 | max posts per account per run |
| `MAX_POSTS_PER_RUN` | 300 | hard cap on posts billed per run |
| `SECONDS_BETWEEN_AI_CALLS` | 5 | slow down if you hit rate limits |
| `MAX_IMAGES_PER_POST` | 10 | carousel images sent to the AI (newsletters need all of them) |
| `FIRST_RUN_DAYS` | 7 | how far back the first run looks |
| `GEMINI_MODEL_STRONG` | gemini-3.8-flash | used only for posts with 4+ images (newsletters); empty = off |
| `ACTIVE_DAYS` | 30 | accounts that posted within this many days are checked every run |
| `FULL_SWEEP_DAYS` | 6 | quiet accounts are checked once every this many days |
| `NEW_ACCOUNT_DAYS` | 14 | how far back an account newly added to `accounts.txt` is fetched, once |
| `NEW_ACCOUNT_CHUNK` | 40 | new accounts are fetched in groups of this size (each under the row cap) |
| `PRIVATE_RECHECK_DAYS` | 30 | private / not-found accounts are skipped and re-checked this often |
| `GEMINI_TIMEOUT_S` | 120 | a Gemini request with no answer after this long is tried once more |
| `FETCH_PAUSE` | 2026-12-20..2027-01-04 | scheduled runs on these days don't call Apify (set in `eventsbot/config.py`) |
| `APIFY_USD_PER_ROW` | 0.0027 | Apify's price per row, for the credit guard's estimate |
| `APIFY_CREDIT_MARGIN_USD` | 0.10 | the credit guard keeps this much spare |
| `UNCLEAR_RUNS` | 3 | an account with no clear answer (private or not?) this many runs in a row is treated as private |

`python run.py --max-minutes 38` stops reading posts after 38 minutes (the GitHub job uses this);
the rest are read on the next run.
| `APIFY_ACTOR` | apify~instagram-post-scraper | which Apify scraper to use |

## Files
```
run.py                 fetch + AI reading (step 1-2)
digest.py              writes the weekly digest
selftest.py            offline test, no keys needed
selftest_site.js       offline test of the website logic (run by selftest.py when Node.js is installed)
accounts.txt           all handles (160)
accounts_start_here.txt  the 50 start-here handles
eventsbot/fetch.py     Apify calls, turns scraper output into posts
eventsbot/extract.py   the AI prompt + checks (tune RULES here)
eventsbot/dedupe.py    merges the same event posted by several accounts
eventsbot/digest.py    the digest layout
export.py              writes docs/events.json for the website
share.py               the weekly Instagram carousel -> docs/share/ (slides, caption.txt, week.html)
icons.py               site icons + link-preview picture from leplan-logo-1080.png -> docs/
functions/api/[[route]].js  the "Intéressé·e" counts API (Cloudflare Pages Function, D1 bound as DB)
migrations/            the D1 tables (paste into the D1 console once)
selftest_functions.mjs offline test of the counts API (run by selftest.py when Node.js is installed)
fonts/                 Inter, the carousel's font (SIL Open Font License, OFL.txt)
logos.py               downloads the profile pictures into docs/logos/ (--tidy: converts yours)
logos_optout.txt       accounts whose picture must not be shown
docs/                  the website (Cloudflare Pages, + GitHub Pages redirecting to it); settings in docs/config.js
.github/workflows/update.yml  runs the bot on GitHub every 3 days and publishes docs/events.json
.github/workflows/logos.yml   "Download logos": manual only, downloads the missing profile pictures
.github/workflows/share.yml   "Weekly carousel": Sundays 15:00 UTC, makes docs/share/ and commits it
CLAUDE.md              project notes for Claude Code
BUILD_BRIEF.md         what Claude Code should build next (daily GitHub job + website)
data/events.sqlite     your database (created on first run)
out/                   digests
```

---

## Updating to a new version of the bot
Unzip the new version **over** your folder and say yes to replacing files. Your `.env` (keys) and
`data/` (database) aren't in the zip, so they stay. Then run `python selftest.py` once.

## If something breaks: paste this into Claude Code

Open Claude Code in this folder and paste:

> This folder is a Python bot that fetches Instagram posts with the Apify actor
> `apify/instagram-post-scraper` (plain REST API, see `eventsbot/fetch.py`), has Gemini read each
> post via the `google-genai` library (`eventsbot/extract.py`), stores events in SQLite and writes a
> weekly digest (`digest.py`). My keys are in `.env`: never print, log or commit them.
> 1. Run `python selftest.py`; it must pass.
> 2. Run `python run.py --start-here --days 3 --limit 5` and read the output.
> 3. If it fails, find the cause and fix it with the smallest change. Likely spots: the actor's input
>    field names or output field names (check one real item from the Apify dataset and adapt
>    `run_scraper` / `normalize`), or the Gemini model name in `.env`.
> 4. Don't change the prompt rules in `extract.py` unless I ask. Keep `selftest.py` passing.
> 5. When it works, tell me what you changed in two lines.
