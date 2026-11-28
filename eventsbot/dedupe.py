"""Step 3: store events, merging the same event posted by several accounts."""
import unicodedata
from difflib import SequenceMatcher

from .db import now_iso

STOPWORDS = {"the", "la", "le", "les", "de", "du", "des", "a", "au", "et", "and", "x", "soiree", "soirée",
             "night", "party", "event", "epfl", "unil", "lausanne"}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = "".join(ch if ch.isalnum() else " " for ch in s)
    return " ".join(w for w in s.split() if w not in STOPWORDS)


def similar(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


def find_duplicate(con, ev):
    """Return the id of an existing event that is the same as ev, or None."""
    if not ev.date:
        return None
    rows = con.execute("SELECT id, title, venue, start_time FROM events WHERE date=? AND duplicate_of IS NULL",
                       (ev.date,)).fetchall()
    for r in rows:
        t = similar(ev.title, r["title"])
        v = similar(ev.venue or "", r["venue"] or "")
        same_time = ev.start_time and r["start_time"] and ev.start_time == r["start_time"]
        if t >= 0.75 or (v >= 0.8 and (t >= 0.45 or same_time)):
            return r["id"]
    return None


def save_events(con, post_row, reviewed):
    """reviewed: list of (Event, needs_check, reason). Returns (new, merged) counts."""
    new = merged = 0
    for ev, needs_check, reason in reviewed:
        dup = find_duplicate(con, ev)
        if dup:
            row = con.execute("SELECT owner, also_posted_by FROM events WHERE id=?", (dup,)).fetchone()
            others = [o for o in (row["also_posted_by"] or "").split(",") if o]
            if post_row["owner"] != row["owner"] and post_row["owner"] not in others:
                others.append(post_row["owner"])
                con.execute("UPDATE events SET also_posted_by=? WHERE id=?", (",".join(others), dup))
            merged += 1
            continue
        con.execute(
            "INSERT INTO events(post_id,owner,post_url,title,date,start_time,end_date,venue,price_text,is_free,"
            "open_to,category,summary,confidence,needs_check,check_reason,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (post_row["id"], post_row["owner"], post_row["url"], ev.title, ev.date, ev.start_time, ev.end_date,
             ev.venue, ev.price_text, None if ev.is_free is None else int(ev.is_free), ev.open_to, ev.category,
             ev.summary, ev.confidence, int(needs_check), reason, now_iso()))
        new += 1
    con.commit()
    return new, merged
