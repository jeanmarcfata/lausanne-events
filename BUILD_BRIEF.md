# Build brief: daily GitHub job + events website

Read CLAUDE.md first. Work phase by phase. Before each phase, tell Jean Marc in 2–3 lines what you'll
do and what he'll need to do; after each phase, tell him how to check it worked. Ask before pushing
to GitHub for the first time.

---

## Goal
Every 2 days, GitHub runs the bot by itself and updates a public website where students see all
upcoming EPFL/UNIL events: what, when, where, how much, who organizes it, and a link to the original
Instagram post. The site must be **very simple, very clear and pleasant on a phone**.

Cost: 0 CHF. Public repo → GitHub Actions minutes and GitHub Pages are free.

---

## Phase 1 — Put the project on GitHub (Jean Marc does the account parts)

1. Check that Git and the GitHub CLI are installed (`git --version`, `gh --version`). If not, tell him:
   `winget install Git.Git` and `winget install GitHub.cli`, then reopen PowerShell.
2. He runs `gh auth login` himself (GitHub.com → HTTPS → login with browser).
3. `git init`, check `.gitignore` covers `.env`, `data/`, `out/`, `.venv/`, `__pycache__/`.
   Show him `git status` and confirm no key file or database is about to be committed.
4. Create a **public** repo named `lausanne-events` with `gh repo create`, push `main`.
5. Secrets — he runs these himself and pastes each key when asked (it isn't displayed):
   ```
   gh secret set APIFY_TOKEN
   gh secret set GEMINI_API_KEY
   ```
   Never ask him to paste keys into the chat.

## Phase 2 — The scheduled job: `.github/workflows/update.yml`

- Triggers: `schedule` with cron `17 5 */2 * *` (every 2 days, ~06:17 Lausanne in winter) and
  `workflow_dispatch` (manual "Run workflow" button).
- `permissions: contents: write`, `concurrency: update` (never two runs at once), `timeout-minutes: 60`.
- Steps:
  1. checkout; set up Python 3.12 with pip cache; `pip install -r requirements.txt`.
  2. **Restore the database** from the Actions cache: path `data/`, key `events-db-${{ github.run_id }}`,
     restore-keys `events-db-`. (The database is never committed: it holds scraped captions.
     If the cache is ever lost, the next run simply starts fresh with `FIRST_RUN_DAYS`.)
  3. `python selftest.py`
  4. `python run.py` with env `APIFY_TOKEN`, `GEMINI_API_KEY` from secrets.
  5. `python export.py` and `python digest.py` — both with `if: always()`.
  6. Upload `out/` as an artifact named `digest` (retention 14 days) so he can download the weekly
     caption from the run page.
  7. **Save the cache** (`if: always()`): path `data/`, key `events-db-${{ github.run_id }}`.
  8. Commit `docs/events.json` if it changed (user `events-bot`), push. This daily commit also keeps
     the schedule alive (GitHub disables schedules in public repos after 60 days without activity).
- Then trigger it once with `gh workflow run update.yml`, follow it with `gh run watch`, and show him
  where the `digest` artifact is. The first run on GitHub starts without a database, so it fetches
  the last 7 days for all accounts (~50 cents of the free Apify credit; that's expected).

## Phase 3 — The website in `docs/` (no framework, no build step)

Files: `docs/index.html`, `docs/style.css`, `docs/app.js`, `docs/config.js`, plus `docs/events.json`
(written by `export.py`). Total under ~60 KB. Works on any phone browser.

`docs/config.js` holds everything Jean Marc may want to change:
```js
window.SITE = {
  name: "What's on · EPFL & UNIL",     // placeholder until he picks a name
  instagram: "",                        // e.g. "https://www.instagram.com/<account>/"
  reportUrl: "",                        // a Google Form or mailto: for "report a mistake / add an event"
  goatcounter: ""                       // optional: GoatCounter code for privacy-friendly visit counts
};
```

### What the user sees (top to bottom)

1. **Header**: site name, and small grey text "Updated 2 hours ago" (from `generated_at`).
2. **View switch** (segmented control, sticky under the header): **Today · This week · Month · Saved (N)**.
   Default: This week. The choice is kept in the URL (`?view=today|week|month|saved`) so a link like
   `…/?view=week` can go in the Instagram bio.
   - **Month**: a Monday-to-Sunday grid with ‹ › arrows (from the current month to the last month with
     events). Phones: coloured dots per category + a count; tapping a day lists its events under the grid.
     Wide screens: up to 3 titles per day + "+N more". Today highlighted, past days greyed, filters apply.
     An event is drawn on its start date only; running exhibitions stay in the "Ongoing" list under it.
   - **Saved**: events starred with ☆ on their card, kept in localStorage only ("Saved on this device
     only"), keyed by `post_url` + `date` (the id can change between runs). "Add all to my calendar"
     downloads one .ics. Over / vanished events drop out quietly. No storage: no ☆ and no Saved tab.
3. **Filters** (one horizontally scrollable row of chips under the switch):
   - **Free**
   - **EPFL**, **UNIL** (by the organizer's campus; "EPFL + UNIL" counts for both)
   - categories present in the data, with plain labels: Parties, Concerts, Talks, Workshops, Sport,
     Culture, Food, Social, Career, Games, Other
   - a small search field (searches title, venue, organizer name)
   - "Clear" appears only when a filter is on.
4. **The list, grouped by day.** Sticky day headers: "Today", "Tomorrow", then "Wednesday 2 December".
   A day with nothing matching isn't shown. If nothing at all matches: a friendly empty state
   ("Nothing here yet — try another filter").
5. **Event card** (whole card tappable, opens details in place):
   - left column: start time in large text (`19:00`), or "All day"
   - title (bold, max 2 lines)
   - one line: place · price (price "Free" as a small green pill)
   - organizer name (+ campus) as a small link to their Instagram profile
   - badges only when relevant: amber **"Unconfirmed"** (`unconfirmed`, tooltip = reason),
     **"Students only"** / **"Members only"** (`open_to`), **"until 4 Apr"** (`end_date`)
   - details when opened: summary, "also posted by …", and three buttons:
     **See the original post** (opens Instagram in a new tab), **Add to calendar** (downloads an
     .ics; Europe/Zurich time zone; 2 h long if a time is known, otherwise all-day), **Share**
     (Web Share API; fallback: copy a link to `#event-<id>`).
6. **Footer**: "Events are collected automatically from the public Instagram posts of EPFL and UNIL
   associations. Always check the original post before going." + links "Report a mistake or a
   missing event" (`reportUrl`) and "Follow us on Instagram" (`instagram`) — each shown only if set.

### Rules for the list
- "Today" = the current date in Europe/Zurich (use `Intl`, not the browser's time zone).
- Hide events whose date has passed, except running ones (`end_date` ≥ today), which show on
  today's group (or on the first day of the selected range).
- Within a day: sorted by time, events without a time last.
- `events.json` is fetched with `cache: "no-store"` so people always get the latest version.
- If `events.json` fails to load: a short message, not a blank page.

### Look and feel
- Mobile first: one column, max width 720 px, centered on desktop. Tap targets ≥ 44 px.
- System font stack, 16 px base, generous spacing, white background, one accent color,
  light borders, rounded cards. Automatic dark mode (`prefers-color-scheme`). WCAG AA contrast.
- No images, no flyers, no carousels, no pop-ups, no cookie banner (no cookies are used). Only exception:
  the organiser's profile picture (`organizer.logo`, 96 px file shown as a 32 px circle, lazy-loaded,
  `alt=""`), else a circle with its initials, coloured from the handle.
- If `goatcounter` is set, add GoatCounter's script (no cookies); otherwise no analytics at all.
- Not now (only if Jean Marc asks later): accounts/login, saving across devices, a mobile app.

## Phase 4 — Turn on GitHub Pages and check
- Enable Pages: source "Deploy from a branch", branch `main`, folder `/docs`
  (`gh api -X POST repos/{owner}/{repo}/pages -f "source[branch]=main" -f "source[path]=/docs"`).
- Give him the URL (`https://<user>.github.io/lausanne-events/`) and a 5-point check: opens on his
  phone, "This week" shows events, a filter works, "See the original post" opens Instagram,
  "Add to calendar" adds a correct event.

---

## Data contract: `docs/events.json` (written by `export.py`, don't change its shape)
```json
{
  "generated_at": "2026-11-28T05:20:11+00:00",
  "timezone": "Europe/Zurich",
  "events": [
    {
      "id": 42,
      "title": "Nathalie - Clown, rap et patrimoine",
      "date": "2026-12-04",
      "start_time": "21:00",
      "end_date": null,
      "venue": "Satellite",
      "price": "10.- / 5.-",
      "is_free": false,
      "open_to": "everyone",
      "category": "concert",
      "summary": "Humor and rap performance by Nathalie",
      "organizer": {"handle": "barsatellite", "name": "Satellite (campus bar)", "campus": "EPFL",
                    "instagram": "https://www.instagram.com/barsatellite/", "logo": "logos/barsatellite.jpg"},
      "also_posted_by": [],
      "post_url": "https://www.instagram.com/p/DgNQ1uHjdyP/",
      "unconfirmed": false,
      "unconfirmed_reason": null
    }
  ]
}
```
- `date`/`end_date`: `YYYY-MM-DD`; `start_time`: `HH:MM` or null; `price`: text or null;
  `open_to`: everyone | students | members | unknown;
  `category`: party | concert | talk | workshop | sport | culture | food | social | career | games | other;
  `organizer.campus`: "EPFL" | "UNIL" | "EPFL + UNIL" | "" (partner accounts).
- `logo` (in `organizer` and `also_posted_by`): only there when `docs/logos/<handle>.jpg` exists
  (96x96 profile picture made by `logos.py`), path relative to the site.
- The same show on several dates appears once per date (each with its own `id`).

## Done when
- The workflow runs by itself every 2 days, and the manual button works.
- The site is live, readable on a phone without zooming, and shows this week's events with working
  filters and links.
- `python selftest.py` passes; no keys, database or `out/` files are in the repo.
