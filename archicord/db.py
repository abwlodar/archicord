"""SQLite storage: one file next to the blobs directory."""

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_NAME = "archicord.db"
SCHEMA_VERSION = 5

# each entry upgrades from version i to i+1; entry 0 creates the schema
MIGRATIONS: list[str] = [
    (Path(__file__).with_name("schema.sql")).read_text(),
    # 2: what a message carries besides text, and thread details
    """
    alter table messages add column embeds text;       -- json list, as discord sends it
    alter table messages add column stickers text;     -- json [{id, name, format_type}]
    alter table messages add column poll text;         -- json, with the vote counts
    alter table messages add column forwarded text;    -- json: the forwarded message's content, embeds, time
    alter table messages add column interaction text;  -- json {name, user_id}: who ran the bot's command
    alter table attachments add column description text;   -- alt text
    alter table attachments add column duration_secs real; -- voice messages
    alter table channels add column owner_id integer;      -- who started the thread or forum post
    alter table channels add column locked integer not null default 0;
    alter table channels add column tags text;  -- forum: json [{id, name, emoji}], post: json [tag id]

    -- custom emoji, sticker and embed images/videos of a message, stored like attachments.
    -- per message (not per url) so removing a server takes them along and snapshots stay clean
    create table message_media (
        message_id integer not null references messages (id) on delete cascade,
        url        text not null,
        sha256     text,
        error      text,
        primary key (message_id, url)
    );
    create index message_media_url on message_media (url);
    """,
    # 3: the rest of what discordchatexporter writes
    """
    alter table users add column discriminator text;      -- legacy #1234 tags, still on bots
    alter table messages add column call_ended_at text;   -- dm calls
    """,
    # 4: attachments can be left out per server (or the dms as a whole) and per channel (or dm)
    """
    alter table account_guilds add column attachments integer not null default 1;
    alter table account_channels add column attachments integer not null default 1;
    """,
    # 5: /mirror set only records the backfill; the next copy pass (maybe in `archicord sync`) reads it
    """
    alter table mirrors add column backfill integer not null default 0;
    """,
]


MAX_INT = (1 << 63) - 1  # sqlite integers are signed 64-bit


def parse_id(text: str) -> int | None:
    """A discord id typed by someone, or None. isdigit alone also accepts digits like "²"."""
    if text.isascii() and text.isdigit() and int(text) <= MAX_INT:
        return int(text)
    return None


def now() -> str:
    return iso(datetime.now(timezone.utc))


def iso(dt: datetime | None) -> str | None:
    """Utc iso-8601 with milliseconds and a Z, so text order is time order."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _regexp(pattern: str, value: str | None) -> bool:
    """sqlite calls `x REGEXP y` as regexp(y, x); case-insensitive like discord search."""
    if value is None:
        return False
    return re.search(pattern, value, re.IGNORECASE) is not None


def connect(data_dir: str | Path, readonly: bool = False) -> sqlite3.Connection:
    path = Path(data_dir) / DB_NAME
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        try:
            conn.execute("select 1 from sqlite_master limit 1").fetchall()
        except sqlite3.OperationalError:
            # a wal database on a read-only volume (a mounted archive) cannot get the -shm
            # file sqlite needs; immutable skips it. only safe because nothing writes there
            conn.close()
            conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
    else:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    conn.execute("pragma busy_timeout = 10000")
    if not readonly:
        conn.execute("pragma journal_mode = wal")
        conn.execute("pragma synchronous = normal")
    conn.create_function("regexp", 2, _regexp, deterministic=True)
    if not readonly:
        migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("pragma user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"database is schema version {version}, this archicord knows up to {SCHEMA_VERSION}")
    for target in range(version, SCHEMA_VERSION):
        with conn:
            conn.executescript(MIGRATIONS[target])
            conn.execute(f"pragma user_version = {target + 1}")


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("select value from settings where key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute("insert into settings (key, value) values (?, ?) "
                     "on conflict (key) do update set value = excluded.value", (key, value))
