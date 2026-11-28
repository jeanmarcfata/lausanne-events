"""Step 4: write the weekly digest from the stored events."""
import csv
from datetime import date, timedelta

from . import config

DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def next_thursday(today=None):
    today = today or date.today()
    return today + timedelta(days=(3 - today.weekday()) % 7)


def day_label(d):
    return f"{DAYS_EN[d.weekday()]} {d.day} {MONTHS_EN[d.month - 1]}"


def events_between(con, start, end):
    """Events (not duplicates) happening from start to end inclusive, including multi-day ones
    that started earlier but are still running."""
    return con.execute(
        "SELECT * FROM events WHERE duplicate_of IS NULL AND date IS NOT NULL "
        "AND ((date BETWEEN ? AND ?) OR (end_date IS NOT NULL AND date < ? AND end_date >= ?)) "
        "ORDER BY date, COALESCE(start_time,'99:99'), title",
        (start.isoformat(), end.isoformat(), start.isoformat(), start.isoformat())).fetchall()


def undated_recent(con, since):
    """Events found without a date, minus those that also exist WITH a date (e.g. a calendar that
    shows the same activity in its 'On sale' row and in its 'Events' row)."""
    from .dedupe import similar
    rows = con.execute(
        "SELECT * FROM events WHERE duplicate_of IS NULL AND date IS NULL AND created_at >= ? ORDER BY created_at",
        (since.isoformat(),)).fetchall()
    out = []
    for r in rows:
        dated = con.execute("SELECT title FROM events WHERE date IS NOT NULL AND owner=?", (r["owner"],)).fetchall()
        if not any(similar(r["title"], d["title"]) >= 0.75 for d in dated):
            out.append(r)
    return out


def _price(r):
    if r["is_free"] == 1:
        return "Free"
    return r["price_text"] or ""


def _short_day(d):
    return f"{DAYS_EN[d.weekday()][:3]} {d.day}"


def _line(r, for_caption=False, repeats=()):
    """One event. repeats: other (date, time) of the same show, listed as 'also ...'."""
    bits = [r["start_time"] or "", r["title"]]
    where = r["venue"] or ""
    price = _price(r)
    extra = " · ".join(x for x in (where, price) if x)
    if r["end_date"] and r["end_date"] != r["date"]:
        extra += f" (until {day_label(date.fromisoformat(r['end_date']))})"
    if repeats:
        extra += " · also " + ", ".join(_short_day(d) + (f" {t}" if t else "") for d, t in repeats)
    who = "@" + r["owner"]
    if r["also_posted_by"]:
        who += " (+" + ", ".join("@" + o for o in r["also_posted_by"].split(",") if o) + ")"
    head = " ".join(b for b in bits if b)
    extra = extra.lstrip(" ·")
    if for_caption:
        return f"• {head}" + (f" — {extra}" if extra else "") + f" {who}"
    flag = " ⚠️ CHECK: " + r["check_reason"] if r["needs_check"] else ""
    open_to = "" if r["open_to"] in ("unknown", "everyone") else f" · {r['open_to']} only"
    return (f"- **{head}**" + (f" — {extra}" if extra else "") + open_to
            + f"  \n  {r['summary']}  \n  {who} · [post]({r['post_url']}){flag}")


def _group_repeats(rows):
    """The same show on several dates appears once, on its first date, with 'also <other dates>'."""
    from .dedupe import norm
    first, repeats, keep = {}, {}, []
    for r in rows:
        key = (norm(r["title"]), norm(r["venue"] or ""))
        if key[0] and key in first:
            repeats[first[key]].append((date.fromisoformat(r["date"]), r["start_time"]))
            continue
        first[key] = r["id"]
        repeats[r["id"]] = []
        keep.append(r)
    return keep, repeats


def build(con, start=None, days=7):
    start = start or next_thursday()
    end = start + timedelta(days=days - 1)
    rows = events_between(con, start, end)
    shown, repeats = _group_repeats(rows)
    by_day = {}
    for r in shown:
        d = max(date.fromisoformat(r["date"]), start)
        by_day.setdefault(d, []).append(r)

    title = f"What's on at EPFL & UNIL — {day_label(start)} to {day_label(end)}"
    md = [f"# {title}", ""]
    cap = [title, ""]
    for d in sorted(by_day):
        md += [f"## {day_label(d)}", ""] + [_line(r, repeats=repeats[r["id"]]) for r in by_day[d]] + [""]
        cap += [day_label(d).upper()] + [_line(r, True, repeats[r["id"]]) for r in by_day[d]] + [""]
    if not rows:
        md += ["_No events found for these dates yet._", ""]

    checks = [r for r in shown if r["needs_check"]]
    undated = undated_recent(con, start - timedelta(days=14))
    md += ["---", f"**To review before posting:** {len(checks)} flagged event(s) above."]
    if undated:
        md += ["", "**Found but no date (check the post, add by hand if relevant):**"]
        md += [f"- {r['title']} — @{r['owner']} · [post]({r['post_url']})" for r in undated]

    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"digest_{start.isoformat()}"
    md_path = config.OUT_DIR / f"{stem}.md"
    cap_path = config.OUT_DIR / f"{stem}_caption.txt"
    csv_path = config.OUT_DIR / f"{stem}_events.csv"
    md_path.write_text("\n".join(md), encoding="utf-8")
    cap_path.write_text("\n".join(cap).strip() + "\n", encoding="utf-8")
    cols = ["date", "start_time", "title", "venue", "price_text", "is_free", "open_to", "category",
            "owner", "also_posted_by", "summary", "confidence", "needs_check", "check_reason", "post_url"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([r[c] for c in cols])
    return {"events": len(shown), "flagged": len(checks), "undated": len(undated),
            "files": [md_path, cap_path, csv_path]}
