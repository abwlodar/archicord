"""Writes that carry archive semantics: nothing is lost.

- an edited message keeps its previous text in message_versions
- a deleted message is only marked (deleted_at), never removed
- avatar and nickname changes are appended to their history
"""

import json
import sqlite3

from .blobs import BlobStore
from .db import now


def upsert_message(conn: sqlite3.Connection, m: dict) -> None:
    """m: id, channel_id, author_id, content, created_at, edited_at, type, pinned, reply_to, webhook_id,
    and optionally embeds, stickers, poll, forwarded, interaction (json text)."""
    old = conn.execute("select content, edited_at from messages where id = ?", (m["id"],)).fetchone()
    content = m.get("content") or ""
    if old is not None and old["content"] != content:
        conn.execute("insert into message_versions (message_id, content, edited_at, seen_at) values (?, ?, ?, ?)",
                     (m["id"], old["content"], old["edited_at"], now()))
    conn.execute(
        """insert into messages (id, channel_id, author_id, content, created_at, edited_at, type, pinned,
                                 reply_to, webhook_id, embeds, stickers, poll, forwarded, interaction,
                                 call_ended_at)
           values (:id, :channel_id, :author_id, :content, :created_at, :edited_at, :type, :pinned,
                   :reply_to, :webhook_id, :embeds, :stickers, :poll, :forwarded, :interaction, :call_ended_at)
           on conflict (id) do update set content = excluded.content, edited_at = excluded.edited_at,
               pinned = excluded.pinned, embeds = excluded.embeds, stickers = excluded.stickers,
               poll = excluded.poll, forwarded = excluded.forwarded, interaction = excluded.interaction,
               call_ended_at = excluded.call_ended_at""",
        {"type": 0, "pinned": 0, "reply_to": None, "webhook_id": None, "edited_at": None, "embeds": None,
         "stickers": None, "poll": None, "forwarded": None, "interaction": None, "call_ended_at": None,
         **m, "content": content})


def mark_deleted(conn: sqlite3.Connection, message_id: int, when: str | None = None) -> bool:
    cur = conn.execute("update messages set deleted_at = ? where id = ? and deleted_at is null",
                       (when or now(), message_id))
    return cur.rowcount > 0


def upsert_user(conn: sqlite3.Connection, u: dict, avatar_sha256: str | None = None) -> None:
    """u: id, username, global_name, avatar_hash, bot, created_at. avatar_sha256 when the
    avatar file was stored; a new one is appended to avatar_history."""
    conn.execute(
        """insert into users (id, username, global_name, avatar_hash, avatar_sha256, bot, created_at, seen_at,
                              discriminator)
           values (:id, :username, :global_name, :avatar_hash, :avatar_sha256, :bot, :created_at, :seen_at,
                   :discriminator)
           on conflict (id) do update set username = excluded.username, global_name = excluded.global_name,
               avatar_hash = excluded.avatar_hash,
               discriminator = coalesce(excluded.discriminator, users.discriminator),
               avatar_sha256 = coalesce(excluded.avatar_sha256, users.avatar_sha256),
               bot = excluded.bot, seen_at = excluded.seen_at""",
        {"global_name": None, "avatar_hash": None, "bot": 0, "created_at": None, "discriminator": None, **u,
         "avatar_sha256": avatar_sha256, "seen_at": now()})
    if avatar_sha256:
        conn.execute("insert into avatar_history (user_id, avatar_sha256, first_seen_at) values (?, ?, ?) "
                     "on conflict do nothing", (u["id"], avatar_sha256, now()))


def avatar_changed(conn: sqlite3.Connection, user_id: int, avatar_hash: str | None) -> bool:
    """True when the avatar file needs downloading (new user, new avatar, or never stored)."""
    row = conn.execute("select avatar_hash, avatar_sha256 from users where id = ?", (user_id,)).fetchone()
    return row is None or row["avatar_hash"] != avatar_hash or row["avatar_sha256"] is None


def upsert_member(conn: sqlite3.Connection, guild_id: int, user_id: int, nick: str | None,
                  joined_at: str | None, roles: list[int]) -> None:
    conn.execute(
        """insert into members (guild_id, user_id, nick, joined_at, roles) values (?, ?, ?, ?, ?)
           on conflict (guild_id, user_id) do update set nick = excluded.nick,
               joined_at = coalesce(excluded.joined_at, members.joined_at), roles = excluded.roles""",
        (guild_id, user_id, nick, joined_at, json.dumps([str(r) for r in roles])))
    if nick:
        conn.execute("insert into nick_history (guild_id, user_id, nick, first_seen_at) values (?, ?, ?, ?) "
                     "on conflict do nothing", (guild_id, user_id, nick, now()))


def remove_guild(conn: sqlite3.Connection, blobs: BlobStore, guild_id: int) -> tuple[int, int]:
    """Drop a server and everything in it from the instance, then free files nothing
    else uses. Users stay (they may appear elsewhere). Returns gc's (files, bytes)."""
    with conn:
        conn.execute("delete from sync_state where channel_id in (select id from channels where guild_id = ?)",
                     (guild_id,))
        conn.execute("delete from mirrors where source_channel_id in (select id from channels where guild_id = ?) "
                     "or dest_channel_id in (select id from channels where guild_id = ?)", (guild_id, guild_id))
        conn.execute("delete from guilds where id = ?", (guild_id,))  # cascades to channels, messages, ...
        conn.execute("update account_guilds set messages = 0, members = 0 where guild_id = ?", (guild_id,))
    return blobs.gc(conn)
