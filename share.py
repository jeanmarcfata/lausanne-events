"""Make the weekly Instagram carousel from docs/events.json. No Apify, no Gemini: you post it by hand.

    python share.py                    # the coming Monday to Sunday (this week if today is a Monday)
    python share.py --from 2026-12-01  # the 7 days starting that day (to post mid-week)

Writes, in docs/share/:
  01.png, 02.png ...  the slides, 1080x1350: cover, one per day with events (a busy day takes two),
                      "En cours · Ongoing", and "lien en bio"
  caption.txt         the text to paste under the post: 3-5 highlights, @mentioning only their organisers
  week.html           a phone page with the slides in order, each with a download link and the organisers to
                      tag on it ("Tag people", each organiser once per carousel, 20 at most a slide), and the
                      caption with a Copy button. Not linked from the site: .../share/week.html
Names and pictures of the organisers come from accounts.txt and docs/logos/ (so they're up to date even before
the next "Update events" run). Drawn with Pillow and the Inter font (fonts/, SIL Open Font License). The only
pictures used are the clubs' profile pictures: never an Instagram flyer or post image.
"""
import argparse
import colorsys
import hashlib
import html
import io
import json
import re
import unicodedata
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

import export
from eventsbot import config, fetch

W, H = 1080, 1350                     # Instagram portrait (4:5)
MAX_PER_SLIDE = 6
MAX_MENTIONS = 5                      # @mentions in the caption: only the highlights' organisers
MAX_TAGS = 20                         # Instagram's "Tag people" limit per photo
MAX_CAPTION = 2200                    # Instagram's caption length limit
MAX_SLIDES = 20                       # Instagram's carousel limit

# On the old address (GitHub Pages, *.github.io/lausanne-events/...): go to the same page, query and #part on
# the official one. The test is on the host name only, so it can't run on pages.dev (or anywhere else).
# The same <script> is the first thing in docs/index.html's <head> (the selftest checks they match).
REDIRECT_JS = (r'if (/\.github\.io$/i.test(location.hostname)) location.replace("' + config.SITE_URL + '" + '
               r'(location.pathname.replace(/^\/lausanne-events(?=\/|$)/, "") || "/") + location.search + location.hash);')
REDIRECT = f"<script>{REDIRECT_JS}</script>"
HASHTAGS = "#EPFL #UNIL #Lausanne #vieetudiante #studentlife"

# the website's light colours (docs/style.css)
BG, CARD, FG, MUTED = "#f7f4ef", "#ffffff", "#1c1915", "#6a6157"
LINE, ACCENT = "#ebe4da", "#c2410c"
FREE_BG, FREE_FG, WARN_BG, WARN_FG = "#dcf2e2", "#135e2a", "#fcecc4", "#6b4400"

FONT_DIR = config.ROOT / "fonts"
FONTS = {"regular": "Inter-Regular.ttf", "semibold": "Inter-SemiBold.ttf", "bold": "Inter-Bold.ttf",
         "display": "InterDisplay-ExtraBold.ttf"}

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]       # date.weekday() order
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]

# slide layout (pixels)
MX = 60                               # side margin
CW = W - 2 * MX                       # card width
CARDS_TOP, CARDS_BOTTOM, CARD_GAP = 186, 1268, 10
PX, PY, TIME_W = 24, 16, 140          # card padding, time column
TEXT_W = CW - 2 * PX - TIME_W         # title / place / organiser column
TITLE, TITLE_LH = ("bold", 32), 40
PLACE, PLACE_LH = ("regular", 26), 32
ORG, ORG_H, LOGO = ("semibold", 24), 38, 34


# ---------- dates

def lausanne_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Zurich")).date()
    except Exception:                 # Windows without the tzdata package: the computer's own date
        return date.today()


def week_start(today):
    """The coming Monday; today if today is a Monday (the Sunday run makes the carousel for tomorrow on)."""
    return today + timedelta(days=(7 - today.weekday()) % 7)


def day_month(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]}"


def week_range(start):
    """'1–7 déc.' or '30 nov. – 6 déc.'"""
    end = start + timedelta(days=6)
    if start.month == end.month:
        return f"{start.day}–{end.day} {MOIS[end.month - 1]}"
    return f"{start.day} {MOIS[start.month - 1]} – {end.day} {MOIS[end.month - 1]}"


# ---------- which events go where (same rules as the website's list)

def _sort_key(e):
    quiet = not e.get("start_time") or e.get("unconfirmed")      # all-day / unconfirmed at the end of the day
    return ("1" if quiet else "0") + (e.get("start_time") or "99:98"), e.get("title") or ""


def week_events(events, start):
    """([(day, [events of that day]) x 7], [ongoing]). An event is on the day it starts; one that started
    before Monday and still runs then (an exhibition) is "ongoing"."""
    first, last = start.isoformat(), (start + timedelta(days=6)).isoformat()
    days = {(start + timedelta(days=i)).isoformat(): [] for i in range(7)}
    ongoing = []
    for e in events:
        d, end = e.get("date") or "", e.get("end_date") or ""
        if first <= d <= last:
            days[d].append(e)
        elif d and d < first and end >= first:
            ongoing.append(e)
    ongoing.sort(key=lambda e: (e["end_date"], e.get("title") or ""))
    return [(date.fromisoformat(d), sorted(evs, key=_sort_key)) for d, evs in days.items()], ongoing


# ---------- text

def rgb(c):
    return ImageColor.getrgb(c) if isinstance(c, str) else c


def mix(a, b, t):
    a, b = rgb(a), rgb(b)
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


@lru_cache(maxsize=None)
def font(kind, size):
    return ImageFont.truetype(str(FONT_DIR / FONTS[kind]), size)


@lru_cache(maxsize=None)
def _ink(ch):
    im = Image.new("L", (64, 64))
    ImageDraw.Draw(im).text((12, 12), ch, font=font("regular", 32), fill=255)
    return im.tobytes()


def clean(text):
    """The text as the font can draw it: emoji and other characters Inter doesn't have are left out
    (they would show as empty boxes)."""
    out = []
    for ch in str(text or ""):
        if ch.isspace():
            out.append(" ")
        elif unicodedata.category(ch)[0] != "C" and _ink(ch) != _ink("ༀ"):   # U+0F00: not in Inter
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def ellipsize(text, f, maxw):
    if f.getlength(text) <= maxw:
        return text
    while text and f.getlength(text.rstrip() + "…") > maxw:
        text = text[:-1]
    return text.rstrip(" ,·-–") + "…"


def wrap(text, f, maxw, max_lines):
    lines, cur = [], ""
    for w in text.split():
        trial = f"{cur} {w}" if cur else w
        if f.getlength(trial) <= maxw:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        while f.getlength(w) > maxw:              # one word wider than the line: cut it
            k = len(w) - 1
            while k > 1 and f.getlength(w[:k]) > maxw:
                k -= 1
            lines.append(w[:k])
            w = w[k:]
        cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [ellipsize(" ".join(lines[max_lines - 1:]), f, maxw)]
    return lines or [""]


def short_venue(v):
    """Same as the website: 'Refuge (Chem. des Trois-Ponts 1, 1024 Ecublens)' -> 'Refuge'."""
    s = (v or "").strip()
    i = s.find(",")
    if i < 1 or not re.search(r"\d", s[i + 1:]):
        return s
    head = s[:i].strip()
    o = head.rfind("(")
    return head[:o].strip() if o > 0 and head.find(")", o) < 0 else head


def org_label(o):
    """Same as the website: the name, plus the campus unless the name already says it."""
    name, campus = o.get("name") or o.get("handle") or "", o.get("campus") or ""
    said = campus and all(re.search(rf"\b{c}\b", name, re.I) for c in campus.split(" + "))
    return f"{name} · {campus}" if campus and not said else name


def initials(name, handle):
    words = re.findall(r"[^\W_]+", str(name or handle or ""))
    chars = [words[0][0], words[1][0]] if len(words) > 1 else list(words[0] if words else "?")[:2]
    return "".join(chars).upper()


def avatar_hue(handle):
    """Same colour as the website's initials circle (fnv1a of the handle)."""
    h = 2166136261
    for ch in str(handle or "").lower():
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return h % 360


def hsl(h, s, l):
    return tuple(round(v * 255) for v in colorsys.hls_to_rgb(h / 360, l, s))


# ---------- slides: what goes on each

def card(e, mode="day"):
    """One event's card: its lines and height. mode 'ongoing': 'jusqu'au ...' instead of the time."""
    title = wrap(clean(e.get("title")) or "?", font(*TITLE), TEXT_W, 2)
    place = clean(short_venue(e.get("venue")))
    until = ""
    if mode == "day" and e.get("end_date") and e["end_date"] > e.get("date", ""):
        until = f"jusqu’au {day_month(e['end_date'])}"
    h = PY + len(title) * TITLE_LH + (2 + PLACE_LH if place or until else 0) + 4 + ORG_H + PY
    return {"e": e, "mode": mode, "title": title, "place": place, "until": until, "h": h}


def _fits(cards):
    return len(cards) <= MAX_PER_SLIDE and \
        sum(c["h"] for c in cards) + CARD_GAP * (len(cards) - 1) <= CARDS_BOTTOM - CARDS_TOP


def split(cards):
    """A day's cards -> one list per slide: as few slides as possible, then spread evenly
    (10 events -> 5 + 5, not 6 + 4)."""
    chunks, cur = [], []
    for c in cards:
        if cur and not _fits(cur + [c]):
            chunks.append(cur)
            cur = []
        cur.append(c)
    if cur:
        chunks.append(cur)
    if len(chunks) > 1:
        size = -(-len(cards) // len(chunks))
        even = [cards[i:i + size] for i in range(0, len(cards), size)]
        if len(even) == len(chunks) and all(_fits(c) for c in even):
            chunks = even
    return chunks


def plan(events, start):
    """The slides, in order: dicts with 'kind' = cover / day / empty / ongoing / end."""
    days, ongoing = week_events(events, start)
    n = sum(len(evs) for _, evs in days)
    slides = [{"kind": "cover", "start": start, "count": n, "ongoing": len(ongoing),
               "per_day": [(d, len(evs)) for d, evs in days]}]
    for d, evs in days:
        parts = split([card(e) for e in evs])
        for i, cards in enumerate(parts):
            slides.append({"kind": "day", "day": d, "cards": cards, "part": i + 1, "parts": len(parts),
                           "count": len(evs)})
    if not n:
        slides.append({"kind": "empty", "start": start})
    if ongoing:
        room = CARDS_BOTTOM - CARDS_TOP - 56          # keep a line for "+ N autres"
        shown, used = [], 0
        for e in ongoing:
            c = card(e, "ongoing")
            if len(shown) == MAX_PER_SLIDE or used + c["h"] > room:
                break
            shown.append(c)
            used += c["h"] + CARD_GAP
        slides.append({"kind": "ongoing", "cards": shown, "more": len(ongoing) - len(shown)})
    if n or ongoing:
        slides.append({"kind": "end"})
    return slides


def shown_events(slides):
    return [c["e"] for s in slides for c in s.get("cards", [])]


def refresh_organisers(events):
    """Organisers' name, campus and picture as accounts.txt and docs/logos/ have them now (events.json is
    only rewritten by the next "Update events" run). Changes the events in place."""
    info = fetch.load_account_info(config.ROOT / "accounts.txt")
    for e in events:
        for o in [e.get("organizer") or {}] + list(e.get("also_posted_by") or []):
            h = (o.get("handle") or "").lower()
            if h in info:
                o["name"] = export.short_name(info[h]["name"])
                o["campus"] = info[h]["campus"] or o.get("campus") or ""
            if h and (config.LOGO_DIR / f"{h}.jpg").is_file():
                o["logo"] = f"logos/{h}.jpg"
    return events


def organisers(events, own=""):
    """Every organiser's handle once (also the accounts that posted the event with them), in order of
    appearance. Not the page's own account."""
    seen, out = {(own or "").lower()}, []
    for e in events:
        for o in [e.get("organizer") or {}] + list(e.get("also_posted_by") or []):
            h = (o.get("handle") or "").strip().lstrip("@")
            if h and h.lower() not in seen:
                seen.add(h.lower())
                out.append(h)
    return out


PREFER = {"party": 0, "concert": 0, "culture": 1, "food": 1, "games": 1, "social": 1, "sport": 1}


def highlights(events, n=5):
    """3-5 events for the caption: confirmed ones, at most one per day while possible, preferring events
    posted by several accounts, free ones and parties / concerts / culture; in date order."""
    cands = sorted((e for e in events if not e.get("unconfirmed")),
                   key=lambda e: (0 if e.get("start_time") else 1, -len(e.get("also_posted_by") or []),
                                  0 if e.get("is_free") else 1, PREFER.get(e.get("category"), 2),
                                  e["date"], e.get("start_time") or ""))
    picked, days = [], set()
    for e in cands:
        if len(picked) < n and e["date"] not in days:
            picked.append(e)
            days.add(e["date"])
    for e in cands:
        if len(picked) >= 3:
            break
        if e not in picked:
            picked.append(e)
    return sorted(picked, key=lambda e: (e["date"], e.get("start_time") or "99:99"))


def make_caption(slides, start, own=""):
    """Intro, 3-5 highlights (each with its organiser's @handle, once: 5 @mentions at most), the link line
    and the hashtags. The other organisers are tagged on the slides instead (see slide_tags)."""
    cover = slides[0]
    n, rng = cover["count"], week_range(start)
    week = [c["e"] for s in slides if s["kind"] == "day" for c in s["cards"]]
    if n:
        lines = [f"Cette semaine sur les campus EPFL et UNIL ({rng}) : {n} événement{'s' if n > 1 else ''} · "
                 f"{n} event{'s' if n > 1 else ''} this week.", ""]
        mentioned = {(own or "").lower()}
        for e in highlights(week, MAX_MENTIONS):
            d = date.fromisoformat(e["date"])
            when = f"{JOURS[d.weekday()].capitalize()} {e['start_time']}" if e.get("start_time") \
                else JOURS[d.weekday()].capitalize()
            h = ((e.get("organizer") or {}).get("handle") or "").strip().lstrip("@")
            who = ""
            if h and h.lower() not in mentioned:
                mentioned.add(h.lower())
                who = f" (@{h})"
            lines.append(f"• {when} · {clean(e.get('title'))}{who}")
        lines.append("")
    else:
        lines = [f"Cette semaine ({rng}) : rien d'annoncé pour l'instant · Nothing announced yet.", ""]
    lines.append("Programme complet : lien en bio")
    lines += ["", HASHTAGS]
    return "\n".join(lines) + "\n"


def slide_tags(slides, own="", most=MAX_TAGS):
    """For Instagram's "Tag people": the handles to tag on each slide. Each organiser (co-posters too) once
    per carousel, on the first slide where its event is and that still has room (at most `most` a slide).
    Returns ([handles] per slide, [organisers left out because every slide they're on was full])."""
    tags, done = [[] for _ in slides], {(own or "").lower()}
    for i, s in enumerate(slides):
        for h in organisers([c["e"] for c in s.get("cards", [])], own):
            if h.lower() not in done and len(tags[i]) < most:
                tags[i].append(h)
                done.add(h.lower())
    left = [h for h in organisers(shown_events(slides), own) if h.lower() not in done]
    return tags, left


# ---------- drawing

SS = 4                                # shapes are drawn 4x bigger and scaled down: smooth edges


def shape(img, box, fill, radius=0, ellipse=False):
    x0, y0, x1, y1 = (round(v) for v in box)
    w, h = x1 - x0, y1 - y0
    m = Image.new("L", (w * SS, h * SS), 0)
    if ellipse:
        ImageDraw.Draw(m).ellipse((0, 0, w * SS - 1, h * SS - 1), fill=255)
    else:
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), radius=radius * SS, fill=255)
    img.paste(rgb(fill), (x0, y0, x1, y1), m.resize((w, h), Image.LANCZOS))


def shadow(img, box, radius):
    x0, y0, x1, y1 = box
    pad = 24
    m = Image.new("L", (x1 - x0 + 2 * pad, y1 - y0 + 2 * pad), 0)
    ImageDraw.Draw(m).rounded_rectangle((pad, pad + 6, pad + x1 - x0, pad + y1 - y0 + 6), radius=radius, fill=34)
    m = m.filter(ImageFilter.GaussianBlur(10))
    img.paste(rgb("#46300f"), (x0 - pad, y0 - pad, x1 + pad, y1 + pad), m)


def avatar(img, draw, org, x, y, size):
    """The club's picture from docs/logos/ in a circle, or its initials on its colour (as on the website)."""
    x, y = round(x), round(y)
    logo = org.get("logo") or ""
    if re.fullmatch(r"logos/[a-z0-9._]+\.jpg", logo) and (config.SITE_DIR / logo).is_file():
        try:
            pic = Image.open(config.SITE_DIR / logo).convert("RGB").resize((size, size), Image.LANCZOS)
            shape(img, (x - 1, y - 1, x + size + 1, y + size + 1), LINE, ellipse=True)
            m = Image.new("L", (size * SS, size * SS), 0)
            ImageDraw.Draw(m).ellipse((0, 0, size * SS - 1, size * SS - 1), fill=255)
            img.paste(pic, (x, y), m.resize((size, size), Image.LANCZOS))
            return
        except OSError:
            pass
    hue = avatar_hue(org.get("handle") or org.get("name"))
    shape(img, (x, y, x + size, y + size), hsl(hue, 0.60, 0.90), ellipse=True)
    draw.text((x + size / 2, y + size / 2), initials(org.get("name"), org.get("handle")),
              font=font("bold", round(size * 0.36)), fill=hsl(hue, 0.55, 0.27), anchor="mm")


def pill(img, draw, right, mid, label, bg, fg):
    """A rounded badge ending at x=right, centred on y=mid; returns its left edge."""
    f = font("bold", 22)
    w = round(f.getlength(label)) + 28
    shape(img, (right - w, mid - 17, right, mid + 17), bg, radius=17)
    draw.text((right - w / 2, mid), label, font=f, fill=fg, anchor="mm")
    return right - w


def draw_card(img, draw, c, y):
    e, x0, x1, y1 = c["e"], MX, MX + CW, y + c["h"]
    shadow(img, (x0, y, x1, y1), 26)
    shape(img, (x0, y, x1, y1), LINE, radius=26)
    shape(img, (x0 + 2, y + 2, x1 - 2, y1 - 2), CARD, radius=24)
    tx, cx, top = x0 + PX, x0 + PX + TIME_W, y + PY
    mid = top + TITLE_LH / 2
    if c["mode"] == "ongoing":
        draw.text((tx, mid - 2), "jusqu’au", font=font("regular", 22), fill=MUTED, anchor="lm")
        draw.text((tx, mid + 28), day_month(e["end_date"]), font=font("bold", 28), fill=FG, anchor="lm")
    elif e.get("start_time"):
        draw.text((tx, mid), e["start_time"], font=font("display", 40),
                  fill=MUTED if e.get("unconfirmed") else FG, anchor="lm")
    else:
        draw.text((tx, mid - 2), "Journée", font=font("semibold", 24), fill=MUTED, anchor="lm")
        draw.text((tx, mid + 26), "All day", font=font("regular", 22), fill=MUTED, anchor="lm")

    for i, line in enumerate(c["title"]):
        draw.text((cx, top + TITLE_LH * i + TITLE_LH / 2), line, font=font(*TITLE), fill=FG, anchor="lm")
    yy = top + TITLE_LH * len(c["title"])
    if c["place"] or c["until"]:
        f = font(*PLACE)
        tail = (" · " if c["place"] else "") + c["until"] if c["until"] else ""
        text = (ellipsize(c["place"], f, TEXT_W - f.getlength(tail)) if c["place"] else "") + tail
        draw.text((cx, yy + 2 + PLACE_LH / 2), text, font=f, fill=MUTED, anchor="lm")
        yy += 2 + PLACE_LH
    om = yy + 4 + ORG_H / 2
    org = e.get("organizer") or {}
    avatar(img, draw, org, cx, om - LOGO / 2, LOGO)
    right = x1 - PX
    if e.get("is_free"):
        right = pill(img, draw, right, om, "Gratuit · Free", FREE_BG, FREE_FG) - 10
    if e.get("unconfirmed"):
        right = pill(img, draw, right, om, "À confirmer · TBC", WARN_BG, WARN_FG) - 10
    name = ellipsize(clean(org_label(org)), font(*ORG), right - (cx + LOGO + 12) - 8)
    draw.text((cx + LOGO + 12, om), name, font=font(*ORG), fill=MUTED, anchor="lm")


def footer(draw, page, pages):
    y = H - 48
    f = font("bold", 26)
    draw.text((MX, y), "Le Plan", font=f, fill=ACCENT, anchor="lm")
    draw.text((MX + f.getlength("Le Plan"), y), " · EPFL & UNIL", font=font("semibold", 26), fill=MUTED, anchor="lm")
    draw.text((W - MX, y), f"{page} / {pages}", font=font("semibold", 26), fill=MUTED, anchor="rm")


def heading(draw, parts, sub):
    x = MX
    for text, colour in parts:
        draw.text((x, 92), text, font=font("display", 60), fill=colour, anchor="lm")
        x += font("display", 60).getlength(text)
    draw.text((MX, 148), sub, font=font("semibold", 30), fill=MUTED, anchor="lm")


def draw_cover(img, draw, s):
    white, soft = "#ffffff", mix(ACCENT, "#ffffff", 0.72)
    draw.text((MX, 150), "Le Plan", font=font("display", 150), fill=white, anchor="lm")
    draw.text((MX + 4, 250), "EPFL · UNIL", font=font("semibold", 38), fill=soft, anchor="lm")
    f = font("display", 64)
    draw.text((MX, 420), "Cette semaine", font=f, fill=white, anchor="lm")
    draw.text((MX + f.getlength("Cette semaine"), 420), " · This week", font=f, fill=soft, anchor="lm")
    draw.text((MX, 530), week_range(s["start"]), font=font("display", 104), fill=white, anchor="lm")
    # the week at a glance: events per day
    gap = 12
    bw = (CW - 6 * gap) / 7
    for i, (d, k) in enumerate(s["per_day"]):
        x = MX + i * (bw + gap)
        shape(img, (x, 650, x + bw, 820), mix(ACCENT, "#ffffff", 0.18 if k else 0.07), radius=22)
        draw.text((x + bw / 2, 690), f"{JOURS[d.weekday()][:3]}. {d.day}", font=font("semibold", 24),
                  fill=soft if k else mix(ACCENT, "#ffffff", 0.45), anchor="mm")
        draw.text((x + bw / 2, 765), str(k) if k else "–", font=font("display", 56),
                  fill=white if k else mix(ACCENT, "#ffffff", 0.45), anchor="mm")
    draw.text((MX, 860), "événements par jour · events per day", font=font("regular", 26), fill=soft, anchor="lm")
    n = s["count"]
    big = f"{n} événement{'s' if n > 1 else ''}" if n else "Rien d'annoncé"
    draw.text((MX, 1090), big, font=font("display", 76), fill=white, anchor="lm")
    small = f"{n} event{'s' if n > 1 else ''}" if n else "Nothing announced yet"
    if s["ongoing"]:
        small += f"  ·  + {s['ongoing']} en cours · ongoing"
    draw.text((MX, 1170), small, font=font("semibold", 36), fill=soft, anchor="lm")
    draw.text((W - MX, H - 70), "Glisse · Swipe →", font=font("semibold", 32), fill=white, anchor="rm")


def draw_end(img, draw, own):
    white, soft = "#ffffff", mix(ACCENT, "#ffffff", 0.72)
    f = font("display", 92)
    for i, t in enumerate(["Tout le programme", "+ filtres", "→ lien en bio"]):
        draw.text((MX, 330 + i * 112), t, font=f, fill=white if i < 2 else "#ffe2cf", anchor="lm")
    draw.line((MX, 640, MX + 120, 640), fill=soft, width=6)
    draw.text((MX, 730), "Full program", font=font("display", 60), fill=soft, anchor="lm")
    draw.text((MX, 810), "→ link in bio", font=font("display", 60), fill=soft, anchor="lm")
    draw.text((MX, 960), "Les événements des assos EPFL et UNIL, au même endroit.", font=font("regular", 32),
              fill=soft, anchor="lm")
    draw.text((MX, 1004), "All EPFL & UNIL club events in one place.", font=font("regular", 32), fill=soft,
              anchor="lm")
    if own:
        draw.text((MX, H - 90), f"@{own}", font=font("bold", 40), fill=white, anchor="lm")
    draw.text((W - MX, H - 90), "Le Plan", font=font("display", 40), fill=white, anchor="rm")


def draw_empty(img, draw):
    f = font("display", 76)
    draw.text((MX, 330), "Rien d'annoncé", font=f, fill=FG, anchor="lm")
    draw.text((MX, 420), "pour l'instant", font=f, fill=FG, anchor="lm")
    draw.text((MX, 520), "Nothing announced yet", font=font("display", 50), fill=ACCENT, anchor="lm")
    body = ["Les assos annoncent souvent leurs événements", "au dernier moment : le programme complet",
            "est sur le site → lien en bio.", "",
            "Clubs often post at the last minute:", "full program on the site → link in bio."]
    for i, t in enumerate(body):
        draw.text((MX, 660 + i * 50), t, font=font("regular", 34), fill=MUTED, anchor="lm")


def render(s, page, pages, own=""):
    img = Image.new("RGB", (W, H), rgb(ACCENT if s["kind"] in ("cover", "end") else BG))
    draw = ImageDraw.Draw(img)
    if s["kind"] == "cover":
        draw_cover(img, draw, s)
        return img
    if s["kind"] == "end":
        draw_end(img, draw, own)
        return img
    if s["kind"] == "empty":
        draw_empty(img, draw)
    else:
        if s["kind"] == "day":
            d = s["day"]
            n = s["count"]
            sub = f"{DAYS[d.weekday()]} · {n} événement{'s' if n > 1 else ''} · event{'s' if n > 1 else ''}"
            if s["part"] > 1:
                sub = f"{DAYS[d.weekday()]} · suite · continued ({s['part']}/{s['parts']})"
            heading(draw, [(JOURS[d.weekday()].capitalize(), ACCENT), (f" {day_month(d)}", FG)], sub)
        else:
            heading(draw, [("En cours", ACCENT), (" · Ongoing", FG)],
                    "Déjà commencé, toujours ouvert · Started earlier, still on")
        y = CARDS_TOP
        for c in s["cards"]:
            draw_card(img, draw, c, y)
            y += c["h"] + CARD_GAP
        if s.get("more"):
            draw.text((MX + 6, y + 22), f"+ {s['more']} autre{'s' if s['more'] > 1 else ''} sur le site · "
                      "more on the site → lien en bio", font=font("semibold", 28), fill=MUTED, anchor="lm")
    footer(draw, page, pages)
    return img


# ---------- files

def own_handle():
    """The page's own Instagram account, from docs/config.js (not tagged in the caption)."""
    try:
        js = (config.SITE_DIR / "config.js").read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r'instagram:\s*"https?://(?:www\.)?instagram\.com/([A-Za-z0-9._]+)', js)
    return m.group(1) if m else ""


def tag_box(handles):
    """Under a slide: the organisers to tag on it, each with a button that copies the bare handle
    (what Instagram's "Tag people" search wants)."""
    if not handles:
        return ""
    items = "".join(f'<li><span>@{html.escape(h)}</span><button type="button" class="copy" '
                    f'data-copy="{html.escape(h)}">Copier</button></li>' for h in handles)
    return (f'<div class="tags"><p class="tags-h">À taguer sur cette slide · Tag on this slide '
            f'<span>({len(handles)})</span></p><ul>{items}</ul></div>')


def week_html(start, files, caption, data_date, tags, left=()):
    title = f"Le Plan · carrousel {week_range(start)}"
    n = len(files)
    figs = "\n".join(
        f'<li><img src="{name}?v={v}" width="{W}" height="{H}" alt="Slide {i} / {n}" loading="lazy">'
        f'<a class="btn" href="{name}" download="leplan-{start.isoformat()}-{name}">Télécharger {i}/{n} · Download</a>'
        f'{tag_box(t)}</li>'
        for i, ((name, v), t) in enumerate(zip(files, tags), 1))
    warn = ""
    if left:
        warn += (f'<p class="warn">Pas de place pour taguer {len(left)} organisateur(s) (20 tags par slide au '
                 f'plus) : {" ".join("@" + html.escape(h) for h in left)}</p>')
    if n > MAX_SLIDES:
        warn += (f'<p class="warn">{n} slides : Instagram en accepte {MAX_SLIDES} par carrousel. '
                 f'Laisse de côté une partie des slides du milieu.</p>')
    if len(caption) > MAX_CAPTION:
        warn += (f'<p class="warn">{len(caption)} caractères : Instagram coupe à {MAX_CAPTION}. '
                 f'Raccourcis la légende.</p>')
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
{REDIRECT}
<title>{html.escape(title)}</title>
<style>
  body {{ margin: 0; background: #f7f4ef; color: #1c1915;
         font: 16px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; }}
  main {{ max-width: 560px; margin: 0 auto; padding: 16px 16px 48px; }}
  h1 {{ margin: 8px 0 2px; font-size: 1.5rem; line-height: 1.2; }}
  h2 {{ margin: 28px 0 8px; font-size: 1.2rem; }}
  .sub {{ margin: 0 0 12px; color: #6a6157; }}
  .tip {{ color: #6a6157; font-size: 0.92rem; }}
  ol {{ list-style: none; margin: 0; padding: 0; }}
  li {{ margin: 0 0 22px; }}
  img {{ display: block; width: 100%; height: auto; border-radius: 14px;
        box-shadow: 0 1px 2px rgba(70, 48, 20, .08), 0 8px 22px -14px rgba(70, 48, 20, .35); }}
  .btn {{ display: flex; align-items: center; justify-content: center; min-height: 44px; margin-top: 8px;
         padding: 0 16px; border: 1px solid #d3c9bb; border-radius: 12px; background: #fff; color: #1c1915;
         font: inherit; font-weight: 650; text-decoration: none; cursor: pointer; }}
  .btn.primary {{ background: #c2410c; border-color: #c2410c; color: #fff; }}
  textarea {{ box-sizing: border-box; width: 100%; min-height: 320px; padding: 12px; border: 1px solid #d3c9bb;
             border-radius: 12px; background: #fff; color: inherit; font: 15px/1.45 inherit; }}
  .warn {{ padding: 8px 12px; border-radius: 10px; background: #fcecc4; color: #6b4400; }}
  a {{ color: #c2410c; }}
  .tags {{ margin-top: 10px; padding: 10px 12px; border: 1px solid #ebe4da; border-radius: 12px; background: #fff; }}
  .tags-h {{ margin: 0 0 6px; font-weight: 650; }}
  .tags-h span {{ color: #6a6157; font-weight: 500; }}
  .tags ul {{ list-style: none; margin: 0; padding: 0; }}
  .tags li {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 0;
             min-height: 44px; border-top: 1px solid #f1ebe2; }}
  .tags li span {{ min-width: 0; overflow-wrap: anywhere; }}
  .copy {{ flex: none; min-width: 84px; min-height: 36px; padding: 0 12px; border: 1px solid #d3c9bb;
          border-radius: 10px; background: #f7f4ef; color: #1c1915; font: inherit; font-weight: 600;
          cursor: pointer; }}
  .copy.done {{ background: #dcf2e2; border-color: #dcf2e2; color: #135e2a; }}
</style>
</head>
<body>
<main>
<h1>{html.escape(title)}</h1>
<p class="sub">{n} slides · données du {html.escape(data_date)} · <a href="#caption">Légende ↓</a></p>
<p class="tip">Lien en bio : <a href="{config.SITE_URL}/">{config.SITE_URL.split("://", 1)[1]}</a></p>
<p class="tip">Sur iPhone : appui long sur une image → « Ajouter à Photos ». Les organisateurs à taguer
(« Identifier des personnes ») sont sous chaque slide : « Copier » copie le nom à coller dans la recherche.</p>
{warn and '<p class="warn">Voir les remarques sous la légende.</p>'}
<ol>
{figs}
</ol>
<h2 id="caption">Légende · Caption</h2>
{warn}
<textarea id="cap" readonly>{html.escape(caption)}</textarea>
<button class="btn primary" id="copy" type="button">Copier la légende · Copy</button>
<a class="btn" href="caption.txt" download="leplan-{start.isoformat()}-caption.txt">caption.txt</a>
</main>
<script>
  async function copyText(text, box) {{
    try {{ await navigator.clipboard.writeText(text); return; }} catch (e) {{}}
    const t = box || document.createElement("textarea");      // older browsers: select and copy
    if (!box) {{ t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
                document.body.appendChild(t); }}
    t.focus(); t.select(); document.execCommand("copy");
    if (!box) t.remove();
  }}
  document.getElementById("copy").addEventListener("click", async function () {{
    const box = document.getElementById("cap"), btn = this;
    await copyText(box.value, box);
    btn.textContent = "Copié ✓ · Copied";
    setTimeout(() => {{ btn.textContent = "Copier la légende · Copy"; }}, 2500);
  }});
  document.querySelectorAll("button.copy").forEach(btn => btn.addEventListener("click", async () => {{
    await copyText(btn.dataset.copy);
    document.querySelectorAll("button.copy.done").forEach(b => {{ b.classList.remove("done"); b.textContent = "Copier"; }});
    btn.classList.add("done");
    btn.textContent = "Copié ✓";
  }}));
</script>
</body>
</html>
"""


def build(data, start, out_dir, own=""):
    """Write the slides, caption.txt and week.html into out_dir. Returns what it made."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slides = plan(refresh_organisers(data.get("events") or []), start)
    files = []
    for i, s in enumerate(slides, 1):
        buf = io.BytesIO()
        render(s, i, len(slides), own).save(buf, "PNG", optimize=True)
        name = f"{i:02d}.png"
        (out_dir / name).write_bytes(buf.getvalue())
        files.append((name, hashlib.sha1(buf.getvalue()).hexdigest()[:10]))
    for old in out_dir.glob("[0-9][0-9].png"):        # slides left from a longer week
        if old.name not in {f for f, _ in files}:
            old.unlink()
    caption = make_caption(slides, start, own)
    (out_dir / "caption.txt").write_text(caption, encoding="utf-8")
    gen = str(data.get("generated_at") or "")[:10]
    data_date = f"{day_month(gen)} {gen[:4]}" if re.fullmatch(r"\d{4}-\d\d-\d\d", gen) else "?"
    tags, left = slide_tags(slides, own)
    (out_dir / "week.html").write_text(week_html(start, files, caption, data_date, tags, left), encoding="utf-8")
    return {"slides": slides, "files": [out_dir / f for f, _ in files], "caption": caption, "tags": tags,
            "left": left}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", type=date.fromisoformat, metavar="YYYY-MM-DD",
                    help="first of the 7 days (default: the coming Monday; today if it's a Monday)")
    ap.add_argument("--data", default=str(config.SITE_DIR / "events.json"))
    ap.add_argument("--out", default=str(config.SITE_DIR / "share"))
    args = ap.parse_args(argv)
    start = args.start or week_start(lausanne_today())
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    res = build(data, start, args.out, own_handle())
    kinds = [s["kind"] for s in res["slides"]]
    print(f"Week {week_range(start)} ({start.isoformat()}): {res['slides'][0]['count']} event(s), "
          f"{res['slides'][0]['ongoing']} ongoing -> {len(kinds)} slide(s) in {args.out}: {', '.join(kinds)}")
    mentions = re.findall(r"@[A-Za-z0-9._]+", res["caption"])
    print(f"Caption: {len(res['caption'])} characters, {len(mentions)} @mention(s). Tags on the slides: "
          + ", ".join(f"{i}: {len(t)}" for i, t in enumerate(res["tags"], 1) if t))
    if res["left"]:
        print(f"Note: no room to tag {len(res['left'])} organiser(s) (20 tags a slide at most).")
    if len(kinds) > MAX_SLIDES:
        print(f"Note: {len(kinds)} slides; an Instagram carousel takes at most {MAX_SLIDES}.")
    if len(res["caption"]) > MAX_CAPTION:
        print(f"Note: the caption is longer than Instagram's {MAX_CAPTION} characters.")


if __name__ == "__main__":
    main()
