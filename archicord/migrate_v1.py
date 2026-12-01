"""One-time migration from archicord v1 (PostgreSQL + file tree) to v2 (SQLite + blobs).

Reads v1 strictly in a read-only transaction using server-side cursors so large
tables (~1.9M messages) stream in batches without loading into memory. Existing
attachment and cached media files are hardlinked into BlobStore (same filesystem,
zero extra disk space) without modifying or deleting any v1 files.
"""

from __future__ import annotations

import argparse
import os
import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import db
from .blobs import BlobStore
from .ingest import PUBLIC_THREAD, snowflake_time

BATCH_SIZE = 5000
DEFAULT_CONTAINER_PREFIX = "/data/attachments"

# _media contains .404 negative cache markers alongside real image files; only
# accept known image extensions so we never import a .404 text marker as a blob.
MEDIA_EXTENSIONS = (".png", ".gif", ".jpg", ".jpeg", ".webp", ".avif")
EXT_CONTENT_TYPES = {
    ".png": "image/png",
    ".gif": "image/gif",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".avif": "image/avif",
}


# ---------------------------------------------------------------- pure helpers

def to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return db.iso(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in ("infinity", "-infinity"):
            return None
        return db.iso(datetime.fromisoformat(text.replace("Z", "+00:00")))
    return None


def extract_avatar_hash(avatar_url: str | None) -> str | None:
    """Pull Discord's avatar hash from a CDN /avatars/<user_id>/<hash>.<ext> URL."""
    if not avatar_url:
        return None
    parts = [p for p in urlparse(avatar_url).path.split("/") if p]
    if len(parts) >= 3 and parts[0] == "avatars":
        stem = Path(parts[2]).stem
        return stem or None
    return None


def media_cache_path(attachments_dir: Path, url: str | None) -> Path | None:
    """Locate a cached avatar or guild icon in <attachments>/_media/<2 hex>/<sha256(url)>.<ext>."""
    if not url:
        return None
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    bucket = attachments_dir / "_media" / digest[:2]
    for ext in MEDIA_EXTENSIONS:
        candidate = bucket / f"{digest}{ext}"
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def attachment_source_path(
    attachments_dir: Path,
    local_path: str | None,
    container_prefix: str = DEFAULT_CONTAINER_PREFIX,
) -> Path | None:
    """Map v1 container path (/data/attachments/...) to the host attachments directory."""
    if not local_path:
        return None
    prefix = container_prefix.rstrip("/")
    if local_path.startswith(prefix + "/"):
        return attachments_dir / local_path[len(prefix) + 1 :]
    if not local_path.startswith("/"):
        return attachments_dir / local_path
    direct = Path(local_path)
    return direct if direct.is_file() else None


def content_type_for_path(path: Path) -> str | None:
    return EXT_CONTENT_TYPES.get(path.suffix.lower())


def map_emote_key(emote_key: str) -> str:
    """Convert v1 'custom:<id>:<name>' to v2 '<name>:<id>'; unicode stays unchanged."""
    if emote_key.startswith("custom:"):
        parts = emote_key.split(":", 2)
        if len(parts) == 3:
            return f"{parts[2]}:{parts[1]}"
    return emote_key


def map_role_ids(role_ids: Any) -> str:
    """Normalize v1 jsonb role_ids to a JSON array of snowflake strings."""
    if role_ids is None:
        return "[]"
    if isinstance(role_ids, str):
        role_ids = json.loads(role_ids)
    return json.dumps([str(r) for r in role_ids])


def _parse_json_obj(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    return {}


# ---------------------------------------------------------------- row mappers

def map_guild(row: dict[str, Any], icon_sha256: str | None = None) -> dict[str, Any]:
    gid = int(row["id"])
    owner_id = to_int(row.get("owner_id"))
    name = row.get("name") or "unknown"
    # v1 stores an account's DM container as a synthetic guild with id == owner_id
    is_dm = int(owner_id == gid and name == "Direct Messages")
    return {
        "id": gid,
        "name": name,
        "icon_sha256": icon_sha256,
        "owner_id": owner_id,
        "created_at": to_iso(row.get("created_at")) or snowflake_time(gid),
        "is_dm": is_dm,
        "synced_at": to_iso(row.get("last_synced_at")),
    }


def map_channel(row: dict[str, Any], icon_sha256: str | None = None) -> dict[str, Any]:
    cid = int(row["id"])
    raw = _parse_json_obj(row.get("raw_json"))
    recipients = None
    if raw.get("recipients"):
        recipients = json.dumps([str(r) for r in raw["recipients"]])
    parent_id = to_int(row.get("parent_id")) or to_int(row.get("thread_parent_id"))
    return {
        "id": cid,
        "guild_id": int(row["guild_id"]),
        "parent_id": parent_id,
        "name": row.get("name") or "unknown",
        "type": int(row["type"]),
        "topic": row.get("topic"),
        "position": int(row.get("position") or 0),
        "nsfw": int(bool(row.get("is_nsfw"))),
        "archived": int(bool(row.get("is_archived"))),
        "created_at": to_iso(row.get("created_at")) or snowflake_time(cid),
        "recipients": recipients,
        "icon_sha256": icon_sha256,
    }


def map_orphan_thread(row: dict[str, Any]) -> dict[str, Any]:
    """Map a v1 threads row that has no matching row in v1 channels."""
    tid = int(row["id"])
    return {
        "id": tid,
        "guild_id": int(row["guild_id"]),
        "parent_id": int(row["parent_channel_id"]),
        "name": row.get("name") or f"thread-{tid}",
        "type": PUBLIC_THREAD,
        "topic": None,
        "position": 0,
        "nsfw": 0,
        "archived": int(bool(row.get("is_archived"))),
        "created_at": snowflake_time(tid),
        "recipients": None,
        "icon_sha256": None,
    }


def map_role(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "guild_id": int(row["guild_id"]),
        "name": row.get("name") or "",
        "color": int(row.get("color") or 0),
        "position": int(row.get("position") or 0),
    }


def map_user(row: dict[str, Any], avatar_sha256: str | None = None) -> dict[str, Any]:
    uid = int(row["id"])
    return {
        "id": uid,
        "username": row.get("username") or "unknown",
        "global_name": row.get("global_name"),
        "avatar_hash": extract_avatar_hash(row.get("avatar_url")),
        "avatar_sha256": avatar_sha256,
        "bot": int(bool(row.get("is_bot"))),
        "created_at": to_iso(row.get("created_at")) or snowflake_time(uid),
        "bio": row.get("bio"),
        "premium_type": row.get("premium_type"),
        "premium_since": to_iso(row.get("premium_since")),
        "profile_fetched_at": to_iso(row.get("profile_fetched_at")),
        "seen_at": to_iso(row.get("last_seen_at")),
    }


def map_avatar_history(row: dict[str, Any], avatar_sha256: str) -> dict[str, Any]:
    return {
        "user_id": int(row["user_id"]),
        "avatar_sha256": avatar_sha256,
        "first_seen_at": to_iso(row.get("first_seen_at")) or db.now(),
    }


def map_member(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "guild_id": int(row["guild_id"]),
        "user_id": int(row["user_id"]),
        "nick": row.get("nickname"),
        "joined_at": to_iso(row.get("joined_at")),
        "roles": map_role_ids(row.get("role_ids")),
    }


def map_nick_history(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "guild_id": int(row["guild_id"]),
        "user_id": int(row["user_id"]),
        "nick": row["nickname"],
        "first_seen_at": to_iso(row.get("first_seen_at")) or db.now(),
    }


def map_message(row: dict[str, Any]) -> dict[str, Any]:
    mid = int(row["id"])
    raw = _parse_json_obj(row.get("raw_json"))
    return {
        "id": mid,
        "channel_id": int(row["channel_id"]),
        "author_id": int(row["author_id"]),
        "content": row.get("content") or "",
        "created_at": to_iso(row.get("timestamp")) or snowflake_time(mid),
        "edited_at": to_iso(row.get("edited_timestamp")),
        "deleted_at": None,
        "type": int(row.get("type") or 0),
        "pinned": int(bool(row.get("is_pinned"))),
        "reply_to": to_int(row.get("referenced_message_id")),
        "webhook_id": to_int(raw.get("webhook_id")),
    }


def map_attachment(
    row: dict[str, Any],
    sha256: str | None = None,
    missing_file: bool = False,
) -> dict[str, Any]:
    v1_status = int(row.get("download_status") or 0)
    error = row.get("last_download_error")
    if sha256 is not None:
        status = "done"
        error = None
    elif v1_status == 2 and missing_file:
        # v1 marked it done, but the file is absent on disk; keep URL for retry or inspection
        status = "failed"
        error = "v1 local file missing"
    elif v1_status == 4:
        status = "skipped"
        error = row.get("skip_reason") or error
    elif v1_status == 3:
        status = "failed"
    else:
        # v1 status 0 (pending) or 1 (in progress)
        status = "pending"
    return {
        "id": int(row["id"]),
        "message_id": int(row["message_id"]),
        "filename": row.get("filename") or "file",
        "content_type": row.get("content_type"),
        "size": row.get("size"),
        "width": row.get("width"),
        "height": row.get("height"),
        "url": row.get("url"),
        "sha256": sha256,
        "status": status,
        "error": error,
    }


def map_reaction(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "message_id": int(row["message_id"]),
        "emoji": map_emote_key(row["emote_key"]),
        "count": int(row.get("count") or 0),
    }


def map_sync_state(
    row: dict[str, Any],
    oldest_id: int | None = None,
    max_stored_id: int | None = None,
) -> dict[str, Any]:
    newest_id = to_int(row.get("last_message_id"))
    if newest_id is None:
        newest_id = max_stored_id
    return {
        "channel_id": int(row["entity_id"]),
        "oldest_id": oldest_id,
        "newest_id": newest_id,
        "complete": int(int(row.get("status") or 0) == 2),
        "error": row.get("error_message"),
        "updated_at": to_iso(row.get("last_synced_at")),
    }


def map_account(row: dict[str, Any], avatar_sha256: str | None = None) -> dict[str, Any]:
    return {
        "kind": "user",
        "token": row["token"],
        "user_id": to_int(row.get("user_id")),
        "name": row.get("username"),
        "avatar_sha256": avatar_sha256,
        "state": "offline",
        "activity": row.get("activity"),
        "error": row.get("token_error") or row.get("account_error"),
        "updated_at": to_iso(row.get("updated_at") or row.get("added_at")),
    }


def map_account_guild(row: dict[str, Any], account_id: int) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "guild_id": int(row["guild_id"]),
        "name": row.get("name") or "unknown",
        "icon_url": row.get("icon_url"),
        "member_count": int(row.get("member_count") or 0),
        "is_dm": int(bool(row.get("is_dm"))),
        "messages": int(bool(row.get("enabled"))),
        "members": int(bool(row.get("fetch_members"))),
    }


def map_account_channel(row: dict[str, Any], account_id: int) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "channel_id": int(row["channel_id"]),
        "guild_id": int(row["guild_id"]),
        "name": row.get("name") or "unknown",
        "category": row.get("category_name"),
        "icon_url": row.get("icon_url"),
        "position": int(row.get("position") or 0),
        "enabled": int(bool(row.get("enabled"))),
        "priority": int(bool(row.get("priority"))),
    }


# ---------------------------------------------------------------- streaming

def _connect_pg(pg_dsn: str):
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError(
            "psycopg is required for v1 migration; install the optional dependency 'psycopg[binary]'"
        ) from exc
    # Enforce read-only at the PostgreSQL session level so migration can never write to v1.
    conn = psycopg.connect(pg_dsn)
    with conn.cursor() as cur:
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    conn.commit()
    return conn


def _stream_batches(pg_conn, cursor_name: str, query: str, params=None, batch_size: int = BATCH_SIZE):
    """Yield lists of row dicts using a PostgreSQL server-side cursor."""
    from psycopg.rows import dict_row

    with pg_conn.cursor(name=cursor_name, row_factory=dict_row) as cur:
        cur.itersize = batch_size
        cur.execute(query, params)
        while True:
            rows = cur.fetchmany(batch_size)
            if not rows:
                break
            yield rows
    # End the read-only snapshot between tables so Postgres can vacuum freely.
    pg_conn.rollback()


def _log_table(progress: Callable[[str], None], name: str, count: int, started: float) -> None:
    elapsed = max(time.monotonic() - started, 1e-6)
    rate = count / elapsed
    progress(f"[{name}] {count:,} rows ({rate:,.0f} rows/s)")


class _MediaCache:
    """Hardlink _media files once per URL across users, avatar_history, guilds, and channels."""

    def __init__(self, conn: sqlite3.Connection, blobs: BlobStore, attachments_dir: Path):
        self.conn = conn
        self.blobs = blobs
        self.attachments_dir = attachments_dir
        self._seen: dict[str, str | None] = {}

    def put_url(self, url: str | None) -> str | None:
        if not url:
            return None
        if url in self._seen:
            return self._seen[url]
        path = media_cache_path(self.attachments_dir, url)
        if path is None:
            self._seen[url] = None
            return None
        sha = self.blobs.put_file(self.conn, path, content_type_for_path(path), link=True)
        self._seen[url] = sha
        return sha


# ---------------------------------------------------------------- table steps

def _migrate_guilds(pg_conn, conn: sqlite3.Connection, media: _MediaCache, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = """
        SELECT id, name, icon_url, owner_id,
               CASE WHEN isfinite(created_at) THEN created_at END AS created_at,
               CASE WHEN last_synced_at IS NOT NULL AND isfinite(last_synced_at) THEN last_synced_at END AS last_synced_at
        FROM guilds
        ORDER BY id
    """
    sql = """
        insert into guilds (id, name, icon_sha256, owner_id, created_at, is_dm, synced_at)
        values (:id, :name, :icon_sha256, :owner_id, :created_at, :is_dm, :synced_at)
        on conflict (id) do update set
            name = excluded.name,
            icon_sha256 = coalesce(excluded.icon_sha256, guilds.icon_sha256),
            owner_id = excluded.owner_id,
            created_at = coalesce(excluded.created_at, guilds.created_at),
            is_dm = excluded.is_dm,
            synced_at = coalesce(excluded.synced_at, guilds.synced_at)
    """
    for batch in _stream_batches(pg_conn, "mig_guilds", query, batch_size=batch_size):
        mapped = [map_guild(r, media.put_url(r.get("icon_url"))) for r in batch]
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
    _log_table(progress, "guilds", total, t0)
    return total


def _migrate_channels(pg_conn, conn: sqlite3.Connection, media: _MediaCache, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = """
        SELECT c.id, c.guild_id, c.parent_id, c.name, c.type, c.topic, c.position, c.is_nsfw,
               CASE WHEN isfinite(c.created_at) THEN c.created_at END AS created_at,
               c.raw_json,
               t.parent_channel_id AS thread_parent_id,
               t.is_archived
        FROM channels c
        LEFT JOIN threads t ON t.id = c.id
        ORDER BY c.id
    """
    sql = """
        insert into channels (id, guild_id, parent_id, name, type, topic, position, nsfw, archived,
                              created_at, recipients, icon_sha256)
        values (:id, :guild_id, :parent_id, :name, :type, :topic, :position, :nsfw, :archived,
                :created_at, :recipients, :icon_sha256)
        on conflict (id) do update set
            parent_id = excluded.parent_id,
            name = excluded.name,
            type = excluded.type,
            topic = excluded.topic,
            position = excluded.position,
            nsfw = excluded.nsfw,
            archived = excluded.archived,
            recipients = coalesce(excluded.recipients, channels.recipients),
            icon_sha256 = coalesce(excluded.icon_sha256, channels.icon_sha256)
    """
    for batch in _stream_batches(pg_conn, "mig_channels", query, batch_size=batch_size):
        mapped = []
        for r in batch:
            raw = _parse_json_obj(r.get("raw_json"))
            icon_sha = media.put_url(raw.get("icon_url"))
            mapped.append(map_channel(r, icon_sha))
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)

    # Also import any v1 threads rows that lack a corresponding row in v1 channels.
    orphan_query = """
        SELECT t.id, t.parent_channel_id, t.is_archived, p.guild_id
        FROM threads t
        JOIN channels p ON p.id = t.parent_channel_id
        WHERE NOT EXISTS (SELECT 1 FROM channels c WHERE c.id = t.id)
        ORDER BY t.id
    """
    for batch in _stream_batches(pg_conn, "mig_orphan_threads", orphan_query, batch_size=batch_size):
        mapped = [map_orphan_thread(r) for r in batch]
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)

    _log_table(progress, "channels", total, t0)
    return total


def _migrate_roles(pg_conn, conn: sqlite3.Connection, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = "SELECT id, guild_id, name, color, position FROM roles ORDER BY id"
    sql = """
        insert into roles (id, guild_id, name, color, position)
        values (:id, :guild_id, :name, :color, :position)
        on conflict (id) do update set
            name = excluded.name,
            color = excluded.color,
            position = excluded.position
    """
    for batch in _stream_batches(pg_conn, "mig_roles", query, batch_size=batch_size):
        mapped = [map_role(r) for r in batch]
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
    _log_table(progress, "roles", total, t0)
    return total


def _migrate_users(pg_conn, conn: sqlite3.Connection, media: _MediaCache, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = """
        SELECT id, username, global_name, avatar_url, is_bot,
               CASE WHEN isfinite(created_at) THEN created_at END AS created_at,
               CASE WHEN last_seen_at IS NOT NULL AND isfinite(last_seen_at) THEN last_seen_at END AS last_seen_at,
               bio, premium_type,
               CASE WHEN premium_since IS NOT NULL AND isfinite(premium_since) THEN premium_since END AS premium_since,
               CASE WHEN profile_fetched_at IS NOT NULL AND isfinite(profile_fetched_at) THEN profile_fetched_at END AS profile_fetched_at
        FROM users
        ORDER BY id
    """
    sql = """
        insert into users (id, username, global_name, avatar_hash, avatar_sha256, bot, created_at,
                           bio, premium_type, premium_since, profile_fetched_at, seen_at)
        values (:id, :username, :global_name, :avatar_hash, :avatar_sha256, :bot, :created_at,
                :bio, :premium_type, :premium_since, :profile_fetched_at, :seen_at)
        on conflict (id) do update set
            username = excluded.username,
            global_name = excluded.global_name,
            avatar_hash = coalesce(excluded.avatar_hash, users.avatar_hash),
            avatar_sha256 = coalesce(excluded.avatar_sha256, users.avatar_sha256),
            bot = excluded.bot,
            bio = coalesce(excluded.bio, users.bio),
            premium_type = coalesce(excluded.premium_type, users.premium_type),
            premium_since = coalesce(excluded.premium_since, users.premium_since),
            profile_fetched_at = coalesce(excluded.profile_fetched_at, users.profile_fetched_at),
            seen_at = coalesce(excluded.seen_at, users.seen_at)
    """
    for batch in _stream_batches(pg_conn, "mig_users", query, batch_size=batch_size):
        mapped = [map_user(r, media.put_url(r.get("avatar_url"))) for r in batch]
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
    _log_table(progress, "users", total, t0)
    return total


def _migrate_avatar_history(
    pg_conn,
    conn: sqlite3.Connection,
    media: _MediaCache,
    progress,
    batch_size: int,
) -> tuple[int, int]:
    t0 = time.monotonic()
    total = 0
    missing = 0
    query = """
        SELECT user_id, avatar_url,
               CASE WHEN isfinite(first_seen_at) THEN first_seen_at END AS first_seen_at
        FROM user_avatar_history
        ORDER BY id
    """
    sql = """
        insert into avatar_history (user_id, avatar_sha256, first_seen_at)
        values (:user_id, :avatar_sha256, :first_seen_at)
        on conflict (user_id, avatar_sha256) do update set
            first_seen_at = min(avatar_history.first_seen_at, excluded.first_seen_at)
    """
    for batch in _stream_batches(pg_conn, "mig_avatar_history", query, batch_size=batch_size):
        mapped = []
        for r in batch:
            sha = media.put_url(r.get("avatar_url"))
            if sha is None:
                missing += 1
                continue
            mapped.append(map_avatar_history(r, sha))
        if mapped:
            with conn:
                conn.executemany(sql, mapped)
            total += len(mapped)
    _log_table(progress, "avatar_history", total, t0)
    if missing:
        progress(f"[avatar_history] skipped {missing:,} rows without cached media")
    return total, missing


def _migrate_members(pg_conn, conn: sqlite3.Connection, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = """
        SELECT guild_id, user_id, nickname,
               CASE WHEN joined_at IS NOT NULL AND isfinite(joined_at) THEN joined_at END AS joined_at,
               role_ids
        FROM guild_members
        ORDER BY guild_id, user_id
    """
    sql = """
        insert into members (guild_id, user_id, nick, joined_at, roles)
        values (:guild_id, :user_id, :nick, :joined_at, :roles)
        on conflict (guild_id, user_id) do update set
            nick = excluded.nick,
            joined_at = coalesce(excluded.joined_at, members.joined_at),
            roles = excluded.roles
    """
    for batch in _stream_batches(pg_conn, "mig_members", query, batch_size=batch_size):
        mapped = [map_member(r) for r in batch]
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
    _log_table(progress, "members", total, t0)
    return total


def _migrate_nick_history(pg_conn, conn: sqlite3.Connection, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    total = 0
    query = """
        SELECT guild_id, user_id, nickname,
               CASE WHEN isfinite(first_seen_at) THEN first_seen_at END AS first_seen_at
        FROM member_nickname_history
        ORDER BY id
    """
    sql = """
        insert into nick_history (guild_id, user_id, nick, first_seen_at)
        values (:guild_id, :user_id, :nick, :first_seen_at)
        on conflict (guild_id, user_id, nick) do update set
            first_seen_at = min(nick_history.first_seen_at, excluded.first_seen_at)
    """
    for batch in _stream_batches(pg_conn, "mig_nick_history", query, batch_size=batch_size):
        mapped = [map_nick_history(r) for r in batch if r.get("nickname") is not None]
        if mapped:
            with conn:
                conn.executemany(sql, mapped)
            total += len(mapped)
    _log_table(progress, "nick_history", total, t0)
    return total


def _migrate_messages(
    pg_conn,
    conn: sqlite3.Connection,
    limit: int | None,
    progress,
    batch_size: int,
) -> tuple[int, list[str] | None]:
    t0 = time.monotonic()
    total = 0
    migrated_ids: list[str] | None = [] if limit is not None else None
    query = """
        SELECT id, channel_id, author_id, content,
               CASE WHEN isfinite(timestamp) THEN timestamp END AS timestamp,
               CASE WHEN edited_timestamp IS NOT NULL AND isfinite(edited_timestamp) THEN edited_timestamp END AS edited_timestamp,
               type, is_pinned, referenced_message_id, raw_json
        FROM messages
        ORDER BY id
    """
    params = None
    if limit is not None:
        query += " LIMIT %s"
        params = (limit,)

    # Conditional DO UPDATE avoids firing the FTS update trigger on unchanged rows when resuming.
    sql = """
        insert into messages (id, channel_id, author_id, content, created_at, edited_at, deleted_at,
                              type, pinned, reply_to, webhook_id)
        values (:id, :channel_id, :author_id, :content, :created_at, :edited_at, :deleted_at,
                :type, :pinned, :reply_to, :webhook_id)
        on conflict (id) do update set
            content = excluded.content,
            edited_at = excluded.edited_at,
            pinned = excluded.pinned,
            reply_to = excluded.reply_to
        where messages.content != excluded.content
           or messages.edited_at is not excluded.edited_at
           or messages.pinned != excluded.pinned
           or messages.reply_to is not excluded.reply_to
    """
    for batch in _stream_batches(pg_conn, "mig_messages", query, params=params, batch_size=batch_size):
        mapped = [map_message(r) for r in batch]
        if migrated_ids is not None:
            migrated_ids.extend(str(r["id"]) for r in batch)
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
        if total % (batch_size * 4) == 0:
            _log_table(progress, "messages", total, t0)
    if total == 0 or total % (batch_size * 4) != 0:
        _log_table(progress, "messages", total, t0)
    return total, migrated_ids


def _migrate_attachments(
    pg_conn,
    conn: sqlite3.Connection,
    blobs: BlobStore,
    attachments_dir: Path,
    container_prefix: str,
    migrated_msg_ids: list[str] | None,
    progress,
    batch_size: int,
) -> tuple[int, int]:
    t0 = time.monotonic()
    total = 0
    missing_files = 0
    base_select = """
        SELECT id, message_id, filename, url, size, width, height, content_type,
               local_path, download_status, last_download_error, skip_reason
        FROM attachments
    """
    sql = """
        insert into attachments (id, message_id, filename, content_type, size, width, height,
                                 url, sha256, status, error)
        values (:id, :message_id, :filename, :content_type, :size, :width, :height,
                :url, :sha256, :status, :error)
        on conflict (id) do update set
            url = coalesce(excluded.url, attachments.url),
            sha256 = coalesce(excluded.sha256, attachments.sha256),
            status = case when attachments.status = 'done' then 'done' else excluded.status end,
            error = case when attachments.status = 'done' then null else excluded.error end
    """

    def process_batch(batch: list[dict[str, Any]]) -> None:
        nonlocal total, missing_files
        # Skip re-hashing files for attachments that are already stored as done on re-runs.
        ids = [int(r["id"]) for r in batch]
        marks = ",".join("?" * len(ids))
        existing_done = {
            row[0]: row[1]
            for row in conn.execute(
                f"select id, sha256 from attachments where status = 'done' and sha256 is not null and id in ({marks})",
                ids,
            ).fetchall()
        }
        mapped = []
        for r in batch:
            aid = int(r["id"])
            if aid in existing_done:
                mapped.append(map_attachment(r, sha256=existing_done[aid]))
                continue
            sha = None
            missing = False
            if int(r.get("download_status") or 0) == 2:
                src = attachment_source_path(attachments_dir, r.get("local_path"), container_prefix)
                if src is not None and src.is_file():
                    try:
                        sha = blobs.put_file(conn, src, r.get("content_type"), link=True)
                    except OSError:
                        missing = True
                        missing_files += 1
                else:
                    missing = True
                    missing_files += 1
            mapped.append(map_attachment(r, sha256=sha, missing_file=missing))
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
        if total % (batch_size * 2) == 0:
            _log_table(progress, "attachments", total, t0)

    if migrated_msg_ids is None:
        for batch in _stream_batches(pg_conn, "mig_attachments", base_select + " ORDER BY id", batch_size=batch_size):
            process_batch(batch)
    else:
        # Scope attachments to migrated messages when --limit is used so FK constraints hold.
        for i in range(0, len(migrated_msg_ids), batch_size):
            chunk = migrated_msg_ids[i : i + batch_size]
            for batch in _stream_batches(
                pg_conn,
                f"mig_att_{i}",
                base_select + " WHERE message_id = ANY(%s) ORDER BY id",
                params=(chunk,),
                batch_size=batch_size,
            ):
                process_batch(batch)

    if total == 0 or total % (batch_size * 2) != 0:
        _log_table(progress, "attachments", total, t0)
    if missing_files:
        progress(f"[attachments] {missing_files:,} done rows had missing local files")
    return total, missing_files


def _migrate_reactions(
    pg_conn,
    conn: sqlite3.Connection,
    migrated_msg_ids: list[str] | None,
    progress,
    batch_size: int,
) -> int:
    t0 = time.monotonic()
    total = 0
    base_select = "SELECT message_id, emote_key, count FROM reactions"
    sql = """
        insert into reactions (message_id, emoji, count)
        values (:message_id, :emoji, :count)
        on conflict (message_id, emoji) do update set count = excluded.count
    """
    if migrated_msg_ids is None:
        for batch in _stream_batches(pg_conn, "mig_reactions", base_select + " ORDER BY id", batch_size=batch_size):
            mapped = [map_reaction(r) for r in batch]
            with conn:
                conn.executemany(sql, mapped)
            total += len(mapped)
    else:
        for i in range(0, len(migrated_msg_ids), batch_size):
            chunk = migrated_msg_ids[i : i + batch_size]
            for batch in _stream_batches(
                pg_conn,
                f"mig_rx_{i}",
                base_select + " WHERE message_id = ANY(%s) ORDER BY id",
                params=(chunk,),
                batch_size=batch_size,
            ):
                mapped = [map_reaction(r) for r in batch]
                with conn:
                    conn.executemany(sql, mapped)
                total += len(mapped)
    _log_table(progress, "reactions", total, t0)
    return total


def _migrate_sync_state(pg_conn, conn: sqlite3.Connection, progress, batch_size: int) -> int:
    t0 = time.monotonic()
    bounds = {
        row[0]: (row[1], row[2])
        for row in conn.execute("select channel_id, min(id), max(id) from messages group by channel_id").fetchall()
    }
    total = 0
    query = """
        SELECT entity_id, last_message_id, status, error_message,
               CASE WHEN isfinite(last_synced_at) THEN last_synced_at END AS last_synced_at
        FROM sync_state
        WHERE entity_type = 'Channel'
        ORDER BY id
    """
    sql = """
        insert into sync_state (channel_id, oldest_id, newest_id, complete, error, updated_at)
        values (:channel_id, :oldest_id, :newest_id, :complete, :error, :updated_at)
        on conflict (channel_id) do update set
            oldest_id = excluded.oldest_id,
            newest_id = excluded.newest_id,
            complete = excluded.complete,
            error = excluded.error,
            updated_at = excluded.updated_at
    """
    for batch in _stream_batches(pg_conn, "mig_sync_state", query, batch_size=batch_size):
        mapped = []
        for r in batch:
            cid = int(r["entity_id"])
            oldest_id, max_id = bounds.get(cid, (None, None))
            mapped.append(map_sync_state(r, oldest_id=oldest_id, max_stored_id=max_id))
        with conn:
            conn.executemany(sql, mapped)
        total += len(mapped)
    _log_table(progress, "sync_state", total, t0)
    return total


def _migrate_accounts(
    pg_conn,
    conn: sqlite3.Connection,
    media: _MediaCache,
    progress,
    batch_size: int,
    user_token: str | None = None,
) -> tuple[int, int, int, int]:
    """Migrate selfbot_tokens (+ selfbot_accounts metadata) and their guild/channel selections.

    The v1 Discord bot token is not stored in PostgreSQL and is skipped.
    """
    t0 = time.monotonic()
    # Count selfbot_accounts that have no stored token in selfbot_tokens.
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*)
            FROM selfbot_accounts a
            WHERE NOT EXISTS (
                SELECT 1 FROM selfbot_tokens t
                WHERE t.user_id = a.user_id AND t.token IS NOT NULL AND t.token != ''
            )
            """
        )
        accounts_without_token = int(cur.fetchone()[0])
    pg_conn.rollback()

    query = """
        SELECT t.token,
               COALESCE(t.user_id, a.user_id) AS user_id,
               t.error AS token_error,
               CASE WHEN isfinite(t.added_at) THEN t.added_at END AS added_at,
               a.username,
               a.avatar_url,
               a.activity,
               a.error AS account_error,
               CASE WHEN a.updated_at IS NOT NULL AND isfinite(a.updated_at) THEN a.updated_at END AS updated_at
        FROM selfbot_tokens t
        LEFT JOIN selfbot_accounts a ON a.user_id = t.user_id
        WHERE t.token IS NOT NULL AND t.token != ''
        ORDER BY t.id
    """
    acc_sql = """
        insert into accounts (kind, token, user_id, name, avatar_sha256, state, activity, error, updated_at)
        values (:kind, :token, :user_id, :name, :avatar_sha256, :state, :activity, :error, :updated_at)
        on conflict (token) do update set
            user_id = coalesce(excluded.user_id, accounts.user_id),
            name = coalesce(excluded.name, accounts.name),
            avatar_sha256 = coalesce(excluded.avatar_sha256, accounts.avatar_sha256),
            activity = excluded.activity,
            error = excluded.error,
            updated_at = coalesce(excluded.updated_at, accounts.updated_at)
    """
    v1_to_v2_account: dict[str, int] = {}
    acc_count = 0

    def add_account(r: dict) -> None:
        nonlocal acc_count
        avatar_sha = media.put_url(r.get("avatar_url"))
        mapped = map_account(r, avatar_sha)
        with conn:
            conn.execute(acc_sql, mapped)
        v2_id = conn.execute("select id from accounts where token = ?", (mapped["token"],)).fetchone()[0]
        if r.get("user_id"):
            v1_to_v2_account[str(r["user_id"])] = int(v2_id)
        acc_count += 1

    for batch in _stream_batches(pg_conn, "mig_accounts", query, batch_size=batch_size):
        for r in batch:
            add_account(r)
    # v1 kept the selfbot token in its .env (SELF_TOKEN), not in the database:
    # given here, it is attached to the first account that has none, so its
    # server and channel selection carries over
    if user_token and accounts_without_token:
        env_query = """
            SELECT %s AS token, a.user_id, NULL AS token_error, NULL AS added_at, a.username, a.avatar_url,
                   a.activity, a.error AS account_error,
                   CASE WHEN a.updated_at IS NOT NULL AND isfinite(a.updated_at) THEN a.updated_at END AS updated_at
            FROM selfbot_accounts a
            WHERE NOT EXISTS (SELECT 1 FROM selfbot_tokens t
                              WHERE t.user_id = a.user_id AND t.token IS NOT NULL AND t.token != '')
            ORDER BY a.updated_at DESC NULLS LAST
            LIMIT 1
        """
        for batch in _stream_batches(pg_conn, "mig_accounts_env", env_query, params=(user_token,),
                                     batch_size=batch_size):
            for r in batch:
                add_account(r)
                accounts_without_token -= 1
    _log_table(progress, "accounts", acc_count, t0)
    progress("[accounts] note: v1 discord bot token is not stored in postgres; add it in v2 if needed")
    if accounts_without_token:
        progress(f"[accounts] skipped {accounts_without_token} selfbot_accounts without a token in selfbot_tokens")

    guild_sel_count = 0
    chan_sel_count = 0
    if v1_to_v2_account:
        tg = time.monotonic()
        guild_sql = """
            insert into account_guilds (account_id, guild_id, name, icon_url, member_count, is_dm, messages, members)
            values (:account_id, :guild_id, :name, :icon_url, :member_count, :is_dm, :messages, :members)
            on conflict (account_id, guild_id) do update set
                name = excluded.name,
                icon_url = excluded.icon_url,
                member_count = excluded.member_count,
                is_dm = excluded.is_dm,
                messages = excluded.messages,
                members = excluded.members
        """
        for batch in _stream_batches(
            pg_conn,
            "mig_acc_guilds",
            """
            SELECT account_id, guild_id, name, icon_url, member_count, enabled, is_dm, fetch_members
            FROM selfbot_guilds
            WHERE account_id = ANY(%s)
            ORDER BY account_id, guild_id
            """,
            params=(list(v1_to_v2_account.keys()),),
            batch_size=batch_size,
        ):
            mapped = [map_account_guild(r, v1_to_v2_account[str(r["account_id"])]) for r in batch]
            with conn:
                conn.executemany(guild_sql, mapped)
            guild_sel_count += len(mapped)
        _log_table(progress, "account_guilds", guild_sel_count, tg)

        tc = time.monotonic()
        chan_sql = """
            insert into account_channels (account_id, channel_id, guild_id, name, category,
                                          icon_url, position, enabled, priority)
            values (:account_id, :channel_id, :guild_id, :name, :category,
                    :icon_url, :position, :enabled, :priority)
            on conflict (account_id, channel_id) do update set
                guild_id = excluded.guild_id,
                name = excluded.name,
                category = excluded.category,
                icon_url = excluded.icon_url,
                position = excluded.position,
                enabled = excluded.enabled,
                priority = excluded.priority
        """
        for batch in _stream_batches(
            pg_conn,
            "mig_acc_channels",
            """
            SELECT account_id, channel_id, guild_id, name, category_name, icon_url, position, enabled, priority
            FROM selfbot_channels
            WHERE account_id = ANY(%s)
            ORDER BY account_id, channel_id
            """,
            params=(list(v1_to_v2_account.keys()),),
            batch_size=batch_size,
        ):
            mapped = [map_account_channel(r, v1_to_v2_account[str(r["account_id"])]) for r in batch]
            with conn:
                conn.executemany(chan_sql, mapped)
            chan_sel_count += len(mapped)
        _log_table(progress, "account_channels", chan_sel_count, tc)

    return acc_count, guild_sel_count, chan_sel_count, accounts_without_token


# ---------------------------------------------------------------- verification

def _verify(
    pg_conn,
    conn: sqlite3.Connection,
    missing_media: int,
    missing_att_files: int,
    accounts_without_token: int,
    limit: int | None,
    elapsed: float,
) -> dict[str, Any]:
    v1_queries = {
        "guilds": "SELECT count(*) FROM guilds",
        "channels": (
            "SELECT (SELECT count(*) FROM channels) + "
            "(SELECT count(*) FROM threads t WHERE NOT EXISTS (SELECT 1 FROM channels c WHERE c.id = t.id))"
        ),
        "roles": "SELECT count(*) FROM roles",
        "users": "SELECT count(*) FROM users",
        "avatar_history": "SELECT count(*) FROM user_avatar_history",
        "members": "SELECT count(*) FROM guild_members",
        "nick_history": "SELECT count(*) FROM member_nickname_history",
        "messages": "SELECT count(*) FROM messages",
        "attachments": "SELECT count(*) FROM attachments",
        "reactions": "SELECT count(*) FROM reactions",
        "sync_state": "SELECT count(*) FROM sync_state WHERE entity_type = 'Channel'",
        "accounts": "SELECT count(*) FROM selfbot_tokens WHERE token IS NOT NULL AND token != ''",
        "account_guilds": "SELECT count(*) FROM selfbot_guilds",
        "account_channels": "SELECT count(*) FROM selfbot_channels",
    }
    tables: dict[str, dict[str, int]] = {}
    with pg_conn.cursor() as cur:
        for table, v1_sql in v1_queries.items():
            cur.execute(v1_sql)
            v1_count = int(cur.fetchone()[0])
            v2_count = int(conn.execute(f"select count(*) from {table}").fetchone()[0])
            tables[table] = {"v1": v1_count, "v2": v2_count}
        cur.execute("SELECT count(*) FROM attachments WHERE download_status = 2")
        attachments_v1_done = int(cur.fetchone()[0])
    pg_conn.rollback()

    attachments_done = int(conn.execute("select count(*) from attachments where status = 'done'").fetchone()[0])
    blobs_count, blobs_bytes = conn.execute("select count(*), coalesce(sum(size), 0) from blobs").fetchone()
    messages_count = tables["messages"]["v2"]
    # Query the FTS5 docsize shadow table directly; querying messages_fts reads the content table.
    fts_count = int(conn.execute("select count(*) from messages_fts_docsize").fetchone()[0])

    return {
        "tables": tables,
        "attachments_done": attachments_done,
        "attachments_v1_done": attachments_v1_done,
        "attachments_missing_file": missing_att_files,
        "blobs_count": int(blobs_count),
        "blobs_bytes": int(blobs_bytes),
        "messages_count": messages_count,
        "fts_count": fts_count,
        "fts_ok": fts_count == messages_count,
        "skipped": {
            "avatar_history_missing_media": missing_media,
            "selfbot_accounts_without_token": accounts_without_token,
            "bot_token": "not in v1 database",
        },
        "limit": limit,
        "elapsed_seconds": round(elapsed, 2),
    }


# ---------------------------------------------------------------- entrypoint

def migrate(
    pg_dsn: str,
    attachments_dir: Path,
    data_dir: Path,
    limit: int | None = None,
    progress=print,
    batch_size: int = BATCH_SIZE,
    container_prefix: str = DEFAULT_CONTAINER_PREFIX,
    user_token: str | None = None,
) -> dict[str, Any]:
    """Migrate archicord v1 PostgreSQL + attachments directory into a v2 data directory."""
    started = time.monotonic()
    log = progress or (lambda *_args, **_kw: None)
    att_dir = Path(attachments_dir)
    out_dir = Path(data_dir)

    conn = db.connect(out_dir)
    blobs = BlobStore(out_dir)
    media = _MediaCache(conn, blobs, att_dir)
    pg_conn = _connect_pg(pg_dsn)
    try:
        _migrate_guilds(pg_conn, conn, media, log, batch_size)
        _migrate_channels(pg_conn, conn, media, log, batch_size)
        _migrate_roles(pg_conn, conn, log, batch_size)
        _migrate_users(pg_conn, conn, media, log, batch_size)
        _, missing_media = _migrate_avatar_history(pg_conn, conn, media, log, batch_size)
        _migrate_members(pg_conn, conn, log, batch_size)
        _migrate_nick_history(pg_conn, conn, log, batch_size)
        _, migrated_msg_ids = _migrate_messages(pg_conn, conn, limit, log, batch_size)
        _, missing_att_files = _migrate_attachments(
            pg_conn, conn, blobs, att_dir, container_prefix, migrated_msg_ids, log, batch_size
        )
        _migrate_reactions(pg_conn, conn, migrated_msg_ids, log, batch_size)
        _migrate_sync_state(pg_conn, conn, log, batch_size)
        _, _, _, accounts_without_token = _migrate_accounts(pg_conn, conn, media, log, batch_size, user_token)

        report = _verify(
            pg_conn,
            conn,
            missing_media=missing_media,
            missing_att_files=missing_att_files,
            accounts_without_token=accounts_without_token,
            limit=limit,
            elapsed=time.monotonic() - started,
        )
        log(
            f"[verify] messages={report['messages_count']:,} fts={report['fts_count']:,} "
            f"(ok={report['fts_ok']}) attachments_done={report['attachments_done']:,} "
            f"blobs={report['blobs_count']:,} ({report['blobs_bytes']:,} bytes) "
            f"elapsed={report['elapsed_seconds']}s"
        )
        return report
    finally:
        pg_conn.close()
        conn.close()


def _main() -> None:
    parser = argparse.ArgumentParser(description="Migrate archicord v1 PostgreSQL database to v2 SQLite + blobs.")
    parser.add_argument("--dsn", required=True, help="PostgreSQL connection DSN for v1 (read-only)")
    parser.add_argument("--attachments", required=True, type=Path, help="Host path to v1 attachments directory")
    parser.add_argument("--data", required=True, type=Path, help="Target v2 data directory (same filesystem for hardlinks)")
    parser.add_argument("--limit", type=int, default=None, help="Migrate at most N messages (for dry runs)")
    parser.add_argument("--user-token-env", default=None,
                        help="name of an env var holding v1's SELF_TOKEN, to keep the selfbot selection")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE, help="Rows per commit batch (default: 5000)")
    parser.add_argument(
        "--container-prefix",
        default=DEFAULT_CONTAINER_PREFIX,
        help="Container prefix in v1 attachments.local_path (default: /data/attachments)",
    )
    args = parser.parse_args()
    report = migrate(
        pg_dsn=args.dsn,
        attachments_dir=args.attachments,
        data_dir=args.data,
        limit=args.limit,
        batch_size=args.batch_size,
        container_prefix=args.container_prefix,
        user_token=os.environ.get(args.user_token_env) if args.user_token_env else None,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    _main()
