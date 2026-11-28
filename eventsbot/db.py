"""SQLite storage: posts we've seen, events we've extracted, and a little state."""
import json
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id            TEXT PRIMARY KEY,
    owner         TEXT,
    url           TEXT,
    posted_at     TEXT,
    caption       TEXT,
    image_urls    TEXT,
    location      TEXT,
    fetched_at    TEXT,
    processed     INTEGER DEFAULT 0,
    is_event_post INTEGER,
    ai_raw        TEXT,
    error         TEXT,
    attempts      INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id       TEXT,
    owner         TEXT,
    post_url      TEXT,
    title         TEXT,
    date          TEXT,
    start_time    TEXT,
    end_date      TEXT,
    venue         TEXT,
    price_text    TEXT,
    is_free       INTEGER,
    open_to       TEXT,
    category      TEXT,
    summary       TEXT,
    confidence    REAL,
    needs_check   INTEGER DEFAULT 0,
    check_reason  TEXT,
    duplicate_of  INTEGER,
    also_posted_by TEXT DEFAULT '',
    created_at    TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path=None):
    path = path or config.DB_PATH
    if str(path) != ":memory:":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def get_meta(con, key, default=None):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(con, key, value):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
    con.commit()


def insert_post(con, post):
    """Insert a normalized post. Returns True if it was new.
    A post seen before only gets fresh image links (Instagram's links expire after a few days)."""
    exists = con.execute("SELECT 1 FROM posts WHERE id=?", (post["id"],)).fetchone()
    if exists:
        if post["image_urls"]:
            con.execute("UPDATE posts SET image_urls=? WHERE id=?", (json.dumps(post["image_urls"]), post["id"]))
            con.commit()
        return False
    con.execute(
        "INSERT INTO posts(id,owner,url,posted_at,caption,image_urls,location,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (post["id"], post["owner"], post["url"], post["posted_at"], post["caption"],
         json.dumps(post["image_urls"]), post.get("location"), now_iso()))
    con.commit()
    return True


MAX_ATTEMPTS = 3


def unprocessed_posts(con, limit=None):
    """Posts not yet read by the AI (a post that failed 3 times is given up on)."""
    q = "SELECT * FROM posts WHERE processed=0 AND attempts<? ORDER BY posted_at"
    if limit:
        q += f" LIMIT {int(limit)}"
    return con.execute(q, (MAX_ATTEMPTS,)).fetchall()


def mark_processed(con, post_id, is_event_post, ai_raw, error=None):
    """Record the AI's answer. On error the post stays unprocessed and is retried next run."""
    con.execute(
        "UPDATE posts SET processed=?, is_event_post=?, ai_raw=?, error=?, attempts=attempts+1 WHERE id=?",
        (0 if error else 1, None if is_event_post is None else int(is_event_post), ai_raw, error, post_id))
    con.commit()
