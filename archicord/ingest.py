"""Raw discord api json -> database rows.

Both sources (the bot's own rest client and discord.py-self for user accounts)
hand over the same json the api returns, so this is the only place that knows
its shape. Files are not downloaded here: functions return what needs fetching.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from . import store
from .db import iso

DISCORD_EPOCH_MS = 1420070400000
CDN = "https://cdn.discordapp.com"

# channel types (discord api)
TEXT, DM, VOICE, GROUP_DM, CATEGORY, NEWS = 0, 1, 2, 3, 4, 5
NEWS_THREAD, PUBLIC_THREAD, PRIVATE_THREAD, STAGE, DIRECTORY, FORUM, MEDIA = 10, 11, 12, 13, 14, 15, 16
THREADS = {NEWS_THREAD, PUBLIC_THREAD, PRIVATE_THREAD}
# channels that have their own message history
MESSAGEABLE = {TEXT, DM, VOICE, GROUP_DM, NEWS, STAGE} | THREADS
# channels whose messages live in threads (forum posts)
THREAD_ONLY = {FORUM, MEDIA}
# channels that can have threads at all (voice chats and dms cannot: discord answers 400)
THREAD_PARENTS = {TEXT, NEWS, FORUM, MEDIA}


def snowflake_time(id_: int | str) -> str:
    ms = (int(id_) >> 22) + DISCORD_EPOCH_MS
    return iso(datetime.fromtimestamp(ms / 1000, timezone.utc))


def parse_time(value: str | None) -> str | None:
    if not value:
        return None
    return iso(datetime.fromisoformat(value.replace("Z", "+00:00")))


def avatar_url(user: dict) -> str:
    """Same file for the same avatar hash: a stable url to download once."""
    if user.get("avatar"):
        ext = "gif" if user["avatar"].startswith("a_") else "png"
        return f"{CDN}/avatars/{user['id']}/{user['avatar']}.{ext}?size=128"
    index = (int(user["id"]) >> 22) % 6 if user.get("discriminator") in (None, "0") \
        else int(user.get("discriminator") or 0) % 5
    return f"{CDN}/embed/avatars/{index}.png"


def _image_type(url: str) -> str:
    """Avatars and icons come as .gif when animated, .png otherwise."""
    return "image/gif" if url.split("?", 1)[0].endswith(".gif") else "image/png"


def icon_url(guild: dict) -> str | None:
    if not guild.get("icon"):
        return None
    ext = "gif" if guild["icon"].startswith("a_") else "png"
    return f"{CDN}/icons/{guild['id']}/{guild['icon']}.{ext}?size=128"


@dataclass
class Download:
    """A file to fetch and store: what row/column gets the resulting sha256."""
    url: str
    kind: str          # 'avatar' | 'attachment' | 'icon'
    key: int           # user id, attachment id or guild id
    content_type: str | None = None
    size: int | None = None


# ---------------------------------------------------------------- structure

def save_guild(conn: sqlite3.Connection, g: dict, is_dm: bool = False) -> list[Download]:
    conn.execute(
        """insert into guilds (id, name, owner_id, created_at, is_dm, synced_at)
           values (?, ?, ?, ?, ?, ?)
           on conflict (id) do update set name = excluded.name, owner_id = excluded.owner_id,
               synced_at = excluded.synced_at""",
        (int(g["id"]), g.get("name") or "Direct Messages", int(g["owner_id"]) if g.get("owner_id") else None,
         snowflake_time(g["id"]), int(is_dm), store.now()))
    url = icon_url(g)
    return [Download(url, "icon", int(g["id"]), _image_type(url))] if url else []


def save_role(conn: sqlite3.Connection, guild_id: int, r: dict) -> None:
    conn.execute(
        """insert into roles (id, guild_id, name, color, position) values (?, ?, ?, ?, ?)
           on conflict (id) do update set name = excluded.name, color = excluded.color,
               position = excluded.position""",
        (int(r["id"]), guild_id, r["name"], r.get("color") or 0, r.get("position") or 0))


def save_channel(conn: sqlite3.Connection, c: dict, guild_id: int | None = None) -> None:
    """guild_id overrides for dms, which belong to the account's dm container."""
    gid = guild_id if guild_id is not None else int(c["guild_id"])
    recipients = None
    name = c.get("name")
    if c["type"] in (DM, GROUP_DM):
        people = c.get("recipients") or []
        recipients = json.dumps([str(p["id"]) for p in people])
        name = name or ", ".join(p.get("global_name") or p["username"] for p in people) or "dm"
    meta = c.get("thread_metadata") or {}
    conn.execute(
        """insert into channels (id, guild_id, parent_id, name, type, topic, position, nsfw, archived, created_at,
                                 recipients)
           values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           on conflict (id) do update set parent_id = excluded.parent_id, name = excluded.name,
               type = excluded.type, topic = excluded.topic, position = excluded.position, nsfw = excluded.nsfw,
               archived = excluded.archived, recipients = coalesce(excluded.recipients, channels.recipients)""",
        (int(c["id"]), gid, int(c["parent_id"]) if c.get("parent_id") else None, name or "unknown", c["type"],
         c.get("topic"), c.get("position") or 0, int(bool(c.get("nsfw"))), int(bool(meta.get("archived"))),
         snowflake_time(c["id"]), recipients))


# ---------------------------------------------------------------- people

def save_user(conn: sqlite3.Connection, u: dict) -> list[Download]:
    """Upsert; returns the avatar download when the avatar is new or not stored yet."""
    uid = int(u["id"])
    need = store.avatar_changed(conn, uid, u.get("avatar"))
    store.upsert_user(conn, {"id": uid, "username": u.get("username") or "unknown",
                             "global_name": u.get("global_name"), "avatar_hash": u.get("avatar"),
                             "bot": int(bool(u.get("bot"))), "created_at": snowflake_time(uid)})
    url = avatar_url(u)
    return [Download(url, "avatar", uid, _image_type(url))] if need else []


def save_member(conn: sqlite3.Connection, guild_id: int, m: dict) -> list[Download]:
    """A guild member object (with `user`)."""
    downloads = save_user(conn, m["user"])
    store.upsert_member(conn, guild_id, int(m["user"]["id"]), m.get("nick"), parse_time(m.get("joined_at")),
                        [int(r) for r in m.get("roles") or []])
    return downloads


def save_profile(conn: sqlite3.Connection, user_id: int, p: dict) -> None:
    """A user profile (user accounts only): bio, nitro and since when."""
    user = p.get("user") or {}
    conn.execute(
        """update users set bio = ?, premium_type = ?, premium_since = ?, profile_fetched_at = ? where id = ?""",
        (user.get("bio") or (p.get("user_profile") or {}).get("bio") or None, p.get("premium_type"),
         parse_time(p.get("premium_since")), store.now(), user_id))


# ---------------------------------------------------------------- messages

def save_message(conn: sqlite3.Connection, m: dict, guild_id: int | None = None) -> list[Download]:
    downloads = save_user(conn, m["author"])
    if guild_id is not None and m.get("member"):
        store.upsert_member(conn, guild_id, int(m["author"]["id"]), m["member"].get("nick"),
                            parse_time(m["member"].get("joined_at")),
                            [int(r) for r in m["member"].get("roles") or []])
    ref = m.get("message_reference") or {}
    store.upsert_message(conn, {
        "id": int(m["id"]), "channel_id": int(m["channel_id"]), "author_id": int(m["author"]["id"]),
        "content": m.get("content") or "", "created_at": parse_time(m.get("timestamp")) or snowflake_time(m["id"]),
        "edited_at": parse_time(m.get("edited_timestamp")), "type": m.get("type") or 0,
        "pinned": int(bool(m.get("pinned"))),
        "reply_to": int(ref["message_id"]) if ref.get("message_id") else None,
        "webhook_id": int(m["webhook_id"]) if m.get("webhook_id") else None,
    })
    for a in m.get("attachments") or []:
        row = conn.execute("select status from attachments where id = ?", (int(a["id"]),)).fetchone()
        conn.execute(
            """insert into attachments (id, message_id, filename, content_type, size, width, height, url)
               values (?, ?, ?, ?, ?, ?, ?, ?)
               on conflict (id) do update set url = excluded.url""",
            (int(a["id"]), int(m["id"]), a.get("filename") or "file", a.get("content_type"), a.get("size"),
             a.get("width"), a.get("height"), a.get("url")))
        if row is None or row["status"] in ("pending", "failed"):
            downloads.append(Download(a["url"], "attachment", int(a["id"]), a.get("content_type"), a.get("size")))
    conn.execute("delete from reactions where message_id = ?", (int(m["id"]),))
    for r in m.get("reactions") or []:
        e = r.get("emoji") or {}
        # custom emoji as name:id, animated ones as a:name:id (what exports.py reads back)
        key = f"{'a:' if e.get('animated') else ''}{e.get('name')}:{e['id']}" if e.get("id") \
            else (e.get("name") or "?")
        conn.execute("insert into reactions (message_id, emoji, count) values (?, ?, ?) "
                     "on conflict do update set count = excluded.count", (int(m["id"]), key, r.get("count") or 0))
    return downloads


def save_messages(conn: sqlite3.Connection, messages: list[dict], guild_id: int | None = None) -> list[Download]:
    downloads: list[Download] = []
    with conn:
        for m in messages:
            downloads += save_message(conn, m, guild_id)
    return downloads


def store_download(conn: sqlite3.Connection, d: Download, sha256: str | None, error: str | None = None) -> None:
    """Point the row at the stored file, or record why it failed."""
    with conn:
        if d.kind == "attachment":
            if sha256:
                conn.execute("update attachments set sha256 = ?, status = 'done', error = null where id = ?",
                             (sha256, d.key))
            else:
                status = "skipped" if error and error.startswith("skipped") else "failed"
                conn.execute("update attachments set status = ?, error = ? where id = ?", (status, error, d.key))
        elif d.kind == "avatar" and sha256:
            conn.execute("update users set avatar_sha256 = ? where id = ?", (sha256, d.key))
            conn.execute("insert into avatar_history (user_id, avatar_sha256, first_seen_at) values (?, ?, ?) "
                         "on conflict do nothing", (d.key, sha256, store.now()))
        elif d.kind == "icon" and sha256:
            conn.execute("update guilds set icon_sha256 = ? where id = ?", (sha256, d.key))
