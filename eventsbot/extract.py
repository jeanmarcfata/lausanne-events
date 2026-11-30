"""Step 2: an AI model reads each post (caption + flyer images) and pulls out the events.

The prompt is the part you'll tune most. If the digest gets something wrong,
add a rule to RULES below rather than patching results by hand.
"""
import json
import re
import time
from datetime import date, datetime, timedelta
from typing import List, Optional

import requests
from pydantic import BaseModel, ValidationError, field_validator

from . import config

CATEGORIES = ["party", "concert", "talk", "workshop", "sport", "culture", "food", "social", "career", "games", "other"]
OPEN_TO = ["everyone", "students", "members", "unknown"]


class Event(BaseModel):
    title: str
    date: Optional[str] = None          # YYYY-MM-DD
    start_time: Optional[str] = None    # HH:MM, 24h
    end_date: Optional[str] = None      # YYYY-MM-DD, multi-day events only
    venue: Optional[str] = None
    price_text: Optional[str] = None
    is_free: Optional[bool] = None
    open_to: str = "unknown"
    category: str = "other"
    summary: str = ""
    confidence: float = 0.5

    @field_validator("date", "end_date")
    @classmethod
    def _iso_date(cls, v):
        if v in (None, "", "null"):
            return None
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError:
            return None

    @field_validator("start_time")
    @classmethod
    def _hhmm(cls, v):
        if v in (None, "", "null"):
            return None
        m = re.match(r"^\s*(\d{1,2})[:hH.]?(\d{2})?", str(v))
        if not m:
            return None
        h, mnt = int(m.group(1)), int(m.group(2) or 0)
        return f"{h:02d}:{mnt:02d}" if h < 24 and mnt < 60 else None

    @field_validator("open_to")
    @classmethod
    def _open_to(cls, v):
        return v if v in OPEN_TO else "unknown"

    @field_validator("category")
    @classmethod
    def _category(cls, v):
        return v if v in CATEGORIES else "other"

    @field_validator("confidence")
    @classmethod
    def _conf(cls, v):
        return max(0.0, min(1.0, float(v)))


class PostResult(BaseModel):
    is_event_post: bool
    events: List[Event] = []


RULES = """
Rules:
- Only report events that this post ANNOUNCES or PROMOTES. A recap of a past event, a photo dump,
  a "thank you for coming", a meme, recruitment for a committee, election results or a general
  presentation of the association is NOT an event -> is_event_post=false, events=[].
  Exception: an info session / assembly with a concrete date and place IS an event.
- Only events in the Lausanne area (Lausanne, Ecublens, Chavannes, Renens, Pully, Prilly...) or online.
  Skip events elsewhere (e.g. an away match in Zurich or Jona, a trip that only meets in another city):
  is_event_post=false if that is the only event.
- Closed ceremonies and internal meetings are NOT events: graduation / diploma ceremonies, thesis
  defenses, members-only general assemblies, committee elections.
- Services and offers are NOT events: drop-off or pick-up points, repair services, office or opening
  hours, permanent discounts, deals, partnerships, memberships, merch sales.
- Ticket-sale and registration dates are NOT event dates ("on sale", "billetterie", "vente dès",
  "inscriptions ouvrent", "registration until", a calendar row labelled "On sale"). If the post only
  shows when tickets are sold, report the event with date null.
- In weekly calendars / newsletters (often a carousel of many images), read EVERY image and list
  every upcoming event shown, each with its own date.
- start_time is when the event itself starts, not when doors open ("Portes 20h / Spectacle 21h" -> 21:00).
- The same show or event on several dates (e.g. "04-05/12", "me 2.12, je 3.12, ve 4.12"): one entry per
  date, same title. An exhibition or anything running continuously for a period: ONE entry with date =
  first day and end_date = last day.
- Resolve relative dates ("ce jeudi", "demain", "next Friday", "this weekend") from the post date.
  If no year is written, use the next occurrence on or after the post date.
- One post can announce several events (e.g. a weekly programme): list each one.
- A recurring event ("every Thursday") with no specific date: give the next occurrence after the
  post date and say "Weekly" in the summary.
- If you cannot tell the date at all, set date to null (don't guess) and confidence <= 0.4.
- Never invent details. Use null for anything not shown in the image or caption.
- price_text: copy the price as written (e.g. "5 CHF", "10.- / 5.- members", "Gratuit").
  is_free=true only if it clearly says free / gratuit / entrée libre / prix libre.
- open_to: "everyone" if public/open to all, "students" if EPFL/UNIL students only,
  "members" if association members only, else "unknown".
- venue: the place as written (e.g. "Satellite", "Zelig", "Rolex Learning Center", "CM 1 221").
- summary: one short line in English saying what it is.
- confidence: how sure you are about the DATE and that this is a real upcoming event (0 to 1).
- Text may be in French, English, German or Italian.
"""

SCHEMA_TEXT = """
Answer with JSON only, exactly this shape:
{"is_event_post": true|false,
 "events": [{"title": str, "date": "YYYY-MM-DD"|null, "start_time": "HH:MM"|null,
             "end_date": "YYYY-MM-DD"|null, "venue": str|null, "price_text": str|null,
             "is_free": true|false|null, "open_to": "everyone"|"students"|"members"|"unknown",
             "category": one of %s, "summary": str, "confidence": number}]}
""" % json.dumps(CATEGORIES)


def build_prompt(owner, posted_at, caption, location=None):
    d = _post_date(posted_at)
    when = f"{d.isoformat()} ({d.strftime('%A')})" if d else (posted_at or "unknown date")
    loc = f"\nTagged location: {location}" if location else ""
    return (
        "You read Instagram posts from student associations and venues around EPFL and UNIL in "
        "Lausanne, Switzerland, and extract the events they announce.\n\n"
        f"Account: @{owner}\nPosted on: {when}{loc}\n"
        f"Caption:\n\"\"\"\n{(caption or '').strip()[:4000]}\n\"\"\"\n"
        "The flyer image(s) of the post are attached (they may be empty if the post has none).\n"
        + RULES + SCHEMA_TEXT
    )


def _post_date(posted_at):
    if not posted_at:
        return None
    try:
        return datetime.fromisoformat(str(posted_at).replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(str(posted_at)[:10])
        except ValueError:
            return None


def parse_answer(text):
    """Parse the model's JSON answer (tolerates ```json fences)."""
    if text is None:
        raise ValueError("empty answer")
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    if not t.startswith("{"):
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            raise ValueError("no JSON in answer")
        t = m.group(0)
    return PostResult.model_validate(json.loads(t))


def review(result, posted_at):
    """Sanity checks after the model: drop events clearly in the past, flag shaky ones.
    Returns a list of (Event, needs_check, reason)."""
    pd = _post_date(posted_at)
    out = []
    for ev in result.events:
        reasons = []
        if ev.date and pd:
            d = date.fromisoformat(ev.date)
            still_running = ev.end_date and date.fromisoformat(ev.end_date) >= pd
            if d < pd - timedelta(days=1) and not still_running:
                continue  # before the post was published: a recap, not an announcement
            if d > pd + timedelta(days=300):
                reasons.append("date is very far after the post")
        if not ev.date:
            reasons.append("no date found")
        if ev.confidence < 0.7:
            reasons.append(f"low confidence ({ev.confidence:.1f})")
        if not ev.venue:
            reasons.append("no venue")
        out.append((ev, bool(reasons), "; ".join(reasons)))
    return out


# ---------------------------------------------------------------- model call

def download_images(urls, limit=None):
    images = []
    for u in urls[: (limit or config.MAX_IMAGES_PER_POST)]:
        try:
            r = requests.get(u, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            if r.ok and r.content:
                mime = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
                if mime.startswith("image/"):
                    images.append((r.content, mime))
        except requests.RequestException:
            pass  # an expired or blocked image: we still have the caption
    return images


_client = None
sleep = time.sleep          # the selftest swaps this so it doesn't wait


class DailyQuotaError(RuntimeError):
    """The model's free requests for today are used up: retrying today is pointless."""


class ModelBusyError(RuntimeError):
    """The stronger model is overloaded (503): read this post with the fast model instead of waiting."""


def _is_daily_quota(msg):
    m = msg.lower().replace("_", "").replace(" ", "")
    return ("429" in msg or "resourceexhausted" in m) and ("perday" in m or "requestsperday" in m or "daily" in m)


def _is_busy(msg):
    return "503" in msg or "UNAVAILABLE" in msg


def _no_answer(e):
    """The request timed out (GEMINI_TIMEOUT_S) or its connection dropped ("Server disconnected without
    sending a response"). Matched by class name, so it works with httpx and httpx2 (the SDK has used both)."""
    names = {c.__name__ for c in type(e).__mro__}
    return bool(names & {"TransportError", "TimeoutException", "TimeoutError"}) \
        or "server disconnected" in str(e).lower()


def http_options():
    from google.genai import types
    return types.HttpOptions(timeout=config.GEMINI_TIMEOUT_S * 1000)     # milliseconds


def call_gemini(images, prompt, model=None, retries=3):
    """Send images + prompt to Gemini, return the raw text answer.
    No answer within GEMINI_TIMEOUT_S: tried once more. Rate limited (429), or the fast model overloaded
    (503): wait and retry. The stronger model overloaded (503): ModelBusyError at once."""
    global _client
    from google import genai
    from google.genai import types

    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing. Put it in the .env file (see README step 4).")
    if _client is None:
        _client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=http_options())
    model = model or config.GEMINI_MODEL
    parts = [types.Part.from_bytes(data=b, mime_type=m) for b, m in images] + [prompt]
    attempt, retried_silence = 0, False
    while True:
        try:
            resp = _client.models.generate_content(
                model=model,
                contents=parts,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0),
            )
            return resp.text
        except Exception as e:  # rate limit -> wait and retry; anything else -> give up on this post
            msg = str(e)
            if _is_daily_quota(msg):
                raise DailyQuotaError(f"daily free quota of {model} used up") from e
            if _is_busy(msg) and model != config.GEMINI_MODEL:
                raise ModelBusyError(f"{model} is overloaded (503)") from e
            if _no_answer(e) and not retried_silence:
                retried_silence = True
                print(f"    no answer from Gemini ({type(e).__name__}), trying once more...")
                continue
            if attempt < retries and ("429" in msg or "RESOURCE_EXHAUSTED" in msg or _is_busy(msg)):
                attempt += 1
                wait = 60 * attempt
                print(f"    rate limited by Gemini, waiting {wait}s...")
                sleep(wait)
                continue
            raise


RETRY_NOTE = "\n\nYour previous answer was not valid JSON. Answer again with valid JSON only, nothing else."


def pick_model(n_images, stats):
    """Newsletters / weekly calendars (many images, small text) go to the stronger model while its
    small daily budget lasts; everything else uses the fast model."""
    strong = config.GEMINI_MODEL_STRONG
    if (strong and n_images >= config.STRONG_MIN_IMAGES and not stats.get("strong_exhausted")
            and stats.get("strong_used", 0) < config.STRONG_MAX_PER_RUN):
        return strong
    return config.GEMINI_MODEL


def extract_post(post_row, model_call=call_gemini, image_loader=download_images, stats=None):
    """Read one stored post. Returns (PostResult, raw_text).
    stats (dict, optional) collects: no_images, strong_used, strong_exhausted, strong_busy, json_retries."""
    stats = {} if stats is None else stats
    urls = json.loads(post_row["image_urls"] or "[]")
    images = image_loader(urls)
    if urls and not images:
        stats["no_images"] = stats.get("no_images", 0) + 1
    prompt = build_prompt(post_row["owner"], post_row["posted_at"], post_row["caption"], post_row["location"])

    model = pick_model(len(images), stats)
    if model != config.GEMINI_MODEL:
        try:
            raw = model_call(images, prompt, model=model)
            stats["strong_used"] = stats.get("strong_used", 0) + 1
        except DailyQuotaError:
            stats["strong_exhausted"] = True
            model = config.GEMINI_MODEL
            raw = model_call(images, prompt, model=model)
        except ModelBusyError:                         # overloaded right now: this post goes to the fast model
            stats["strong_busy"] = stats.get("strong_busy", 0) + 1
            model = config.GEMINI_MODEL
            raw = model_call(images, prompt, model=model)
    else:
        raw = model_call(images, prompt, model=model)

    for attempt in range(2):
        try:
            return parse_answer(raw), raw
        except (ValueError, ValidationError, json.JSONDecodeError) as e:
            if attempt == 0:
                stats["json_retries"] = stats.get("json_retries", 0) + 1
                raw = model_call(images, prompt + RETRY_NOTE, model=model)
                continue
            raise RuntimeError(f"could not parse AI answer: {e}; answer was: {str(raw)[:300]}")
