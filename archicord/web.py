"""FastAPI web server for archicord: browser API, admin API, blob serving and SPA UI."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, search, store
from .blobs import BlobStore
from .search import blob_url, escape_like, hydrate_messages, role_hex

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_STATIC_EXT_RE = re.compile(r"\.[a-z0-9]{1,8}$", re.IGNORECASE)
_INLINE_MEDIA_TYPES = frozenset({
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "audio/mpeg",
    "audio/ogg",
    "audio/wav",
    "audio/flac",
})

DEFAULT_INTERVAL_MIN = {"bot": 5, "user": 15}

SETTINGS_DEFAULTS: dict[str, int] = {
    "max_file_size": 104857600,
    "recheck_pages": 1,
    "mirror_interval_s": 60,
    "profile_delay_s": 3,
    "request_delay_s": 0,
    "report_channel_id": 0,
    "report_interval_h": 24,
}

_SETTINGS_MIN: dict[str, int] = {
    "max_file_size": 0,
    "recheck_pages": 0,
    "mirror_interval_s": 1,
    "profile_delay_s": 0,
    "request_delay_s": 0,
    "report_channel_id": 0,
    "report_interval_h": 1,
}


def _sniff_image(path: Path) -> str:
    """Older rows (server icons) were stored without a content type: tell images by their first bytes."""
    with open(path, "rb") as f:
        head = f.read(12)
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _parse_id(value: str, label: str = "id") -> int:
    val = db.parse_id(value)
    if val is None:
        raise HTTPException(404, f"Invalid {label}")
    return val


def _nitro_label(premium_type: int | None) -> str | None:
    return {1: "Nitro Classic", 2: "Nitro", 3: "Nitro Basic"}.get(premium_type or 0)


def _resolve_ui_dir() -> Path:
    env_dir = os.environ.get("ARCHICORD_UI_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent.parent / "web" / "ui" / "dist"


def _dm_channel_icon(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    if row["icon_sha256"]:
        return blob_url(row["icon_sha256"])
    if row["type"] == 1 and row["recipients"]:
        try:
            rids = json.loads(row["recipients"])
        except Exception:
            rids = []
        if rids:
            try:
                uid = int(rids[0])
            except (TypeError, ValueError):
                return None
            u = conn.execute("select avatar_sha256 from users where id = ?", (uid,)).fetchone()
            if u and u["avatar_sha256"]:
                return blob_url(u["avatar_sha256"])
    return None


def _serialize_account(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "name": row["name"],
        "userId": str(row["user_id"]) if row["user_id"] is not None else None,
        "avatarUrl": blob_url(row["avatar_sha256"]),
        "state": row["state"],
        "activity": row["activity"],
        "error": row["error"],
        "lastSyncAt": row["last_sync_at"],
        "syncIntervalMin": row["sync_interval_min"],
        "defaultIntervalMin": DEFAULT_INTERVAL_MIN.get(row["kind"], 15),
        "updatedAt": row["updated_at"],
    }


# settings that are text, not numbers
TEXT_SETTINGS: dict[str, str] = {
    # discord user ids allowed to use the bot's slash commands (/mirror, ...), comma separated.
    # ARCHICORD_ADMINS in the environment adds more
    "admin_user_ids": "",
}


def _read_settings(conn: sqlite3.Connection) -> dict[str, int | str]:
    out: dict[str, int | str] = {}
    for key, default in TEXT_SETTINGS.items():
        out[key] = db.get_setting(conn, key, default) or ""
    for key, default in SETTINGS_DEFAULTS.items():
        raw = db.get_setting(conn, key)
        try:
            value = int(raw) if raw is not None else default
        except ValueError:
            value = default
        # discord ids do not fit a js number: send them as strings ("" = unset)
        out[key] = (str(value) if value else "") if key.endswith("_id") else value
    return out


class AddAccountBody(BaseModel):
    kind: str
    token: str


class AccountPatchBody(BaseModel):
    syncIntervalMin: int | None = None
    sync_interval_min: int | None = None


class AccountGuildPatchBody(BaseModel):
    messages: bool | None = None
    members: bool | None = None


class AccountChannelPatchBody(BaseModel):
    enabled: bool | None = None
    priority: bool | None = None


class BulkChannelsPatchBody(BaseModel):
    enabled: bool


class ExportGuildBody(BaseModel):
    guildId: str | None = None
    guild_id: str | None = None


def create_app(data_dir: Path | str, readonly: bool = False) -> FastAPI:
    """Build the FastAPI app backed by SQLite + BlobStore in data_dir."""
    data_path = Path(data_dir)
    conn = db.connect(data_path, readonly=readonly)
    blobs = BlobStore(data_path)
    exports_dir = data_path / "exports"
    ui_dir = _resolve_ui_dir()
    # Serialize access to the shared sqlite3 connection across worker threads.
    lock = threading.RLock()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            with lock:
                conn.close()

    app = FastAPI(title="archicord", lifespan=lifespan)
    app.state.conn = conn
    app.state.blobs = blobs
    app.state.readonly = readonly

    def require_writable() -> None:
        if readonly:
            raise HTTPException(403, "Archive is opened in read-only mode")

    # ------------------------------------------------------------------ Blobs

    @app.get("/api/blob/{sha256}")
    def serve_blob(sha256: str):
        if not _SHA256_RE.fullmatch(sha256):
            raise HTTPException(400, "Invalid blob hash")
        path = blobs.path(sha256)
        if not path.is_file():
            raise HTTPException(404, "Blob not found")
        with lock:
            row = conn.execute("select content_type from blobs where sha256 = ?", (sha256,)).fetchone()
        mime = ((row["content_type"] if row else None) or "").split(";", 1)[0].strip().lower() or _sniff_image(path)
        # same origin as the admin api: anything that could run script (html, svg) is only
        # ever downloaded, never shown
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        }
        if mime in _INLINE_MEDIA_TYPES:
            media_type = mime
        else:
            media_type = "application/octet-stream"
            headers["Content-Disposition"] = "attachment"
        return FileResponse(
            path,
            media_type=media_type,
            headers=headers,
        )

    # ------------------------------------------------------------ Browser API

    @app.get("/api/bootstrap")
    def bootstrap():
        with lock:
            guilds = conn.execute(
                "select id, name, icon_sha256, is_dm, synced_at from guilds order by lower(name)"
            ).fetchall()
            syncing = conn.execute("select exists (select 1 from accounts where state = 'syncing')").fetchone()[0]

        server_guilds = []
        dm_guilds = []
        for g in guilds:
            item = {
                "id": str(g["id"]),
                "name": g["name"],
                "iconUrl": blob_url(g["icon_sha256"]),
                "description": None,
                "lastSyncedAt": g["synced_at"],
            }
            if g["is_dm"]:
                dm_guilds.append(item)
            else:
                server_guilds.append(item)

        return {
            "guilds": server_guilds,
            "dmGuilds": dm_guilds,
            "hasSyncing": bool(syncing),
            "readonly": readonly,
        }

    @app.get("/api/home")
    def home():
        with lock:
            stats = conn.execute(
                """select
                     (select count(*) from guilds where is_dm = 0) as guild_count,
                     (select count(*) from channels) as channel_count,
                     (select count(*) from messages) as message_count,
                     (select count(*) from users) as user_count"""
            ).fetchone()
            rows = conn.execute(
                """select g.id, g.name, g.icon_sha256, g.is_dm, g.synced_at,
                          (select count(*) from channels c where c.guild_id = g.id) as channel_count,
                          (select count(*) from messages m join channels c on c.id = m.channel_id
                           where c.guild_id = g.id) as message_count
                   from guilds g
                   order by g.is_dm desc, lower(g.name)"""
            ).fetchall()

        return {
            "stats": {
                "guilds": stats["guild_count"],
                "channels": stats["channel_count"],
                "messages": stats["message_count"],
                "users": stats["user_count"],
            },
            "guilds": [
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "iconUrl": blob_url(r["icon_sha256"]),
                    "description": None,
                    "isDm": bool(r["is_dm"]),
                    "lastSyncedAt": r["synced_at"],
                    "channelCount": r["channel_count"],
                    "messageCount": r["message_count"],
                }
                for r in rows
            ],
        }

    @app.get("/api/guilds/{guild_id}")
    def get_guild(guild_id: str):
        gid = _parse_id(guild_id, "guild_id")
        with lock:
            g = conn.execute(
                "select id, name, icon_sha256, owner_id, created_at, is_dm, synced_at from guilds where id = ?",
                (gid,),
            ).fetchone()
            if not g:
                raise HTTPException(404, "Guild not found")
            channels = conn.execute(
                """select c.id, c.parent_id, c.name, c.type, c.topic, c.position, c.nsfw, c.archived,
                          c.recipients, c.icon_sha256,
                          (select max(m.created_at) from messages m where m.channel_id = c.id) as last_message_at
                   from channels c
                   where c.guild_id = ?
                   order by c.position, lower(c.name)""",
                (gid,),
            ).fetchall()
            roles = conn.execute(
                "select id, name, color, position from roles where guild_id = ? order by position desc, id asc",
                (gid,),
            ).fetchall()
            counts = conn.execute(
                """select
                     (select count(*) from members where guild_id = ?) as members,
                     (select count(*) from messages m join channels c on c.id = m.channel_id
                      where c.guild_id = ?) as messages""",
                (gid, gid),
            ).fetchone()
            chan_list = [
                {
                    "id": str(c["id"]),
                    "parentId": str(c["parent_id"]) if c["parent_id"] is not None else None,
                    "name": c["name"],
                    "type": c["type"],
                    "topic": c["topic"],
                    "position": c["position"],
                    "isNsfw": bool(c["nsfw"]),
                    "archived": bool(c["archived"]),
                    "iconUrl": _dm_channel_icon(conn, c) if c["type"] in (1, 3) else blob_url(c["icon_sha256"]),
                    "lastMessageAt": c["last_message_at"],
                }
                for c in channels
            ]

        is_dm = bool(g["is_dm"])
        if is_dm:
            chan_list.sort(key=lambda x: x["lastMessageAt"] or "", reverse=True)

        return {
            "id": str(g["id"]),
            "name": g["name"],
            "iconUrl": blob_url(g["icon_sha256"]),
            "description": None,
            "isDm": is_dm,
            "createdAt": g["created_at"],
            "lastSyncedAt": g["synced_at"],
            "memberCount": counts["members"],
            "messageCount": counts["messages"],
            "channels": chan_list,
            "roles": [
                {"id": str(r["id"]), "name": r["name"], "color": role_hex(r["color"]), "position": r["position"]}
                for r in roles
            ],
        }

    @app.get("/api/dms")
    def list_dms():
        with lock:
            dm_guilds = conn.execute("select id, owner_id, name from guilds where is_dm = 1 order by id").fetchall()
            groups = []
            for g in dm_guilds:
                acc = conn.execute("select username from users where id = ?", (g["id"],)).fetchone()
                chans = conn.execute(
                    """select c.id, c.name, c.type, c.recipients, c.icon_sha256,
                              count(m.id) as msg_count,
                              max(m.created_at) as last_msg
                       from channels c
                       left join messages m on m.channel_id = c.id
                       where c.guild_id = ?
                       group by c.id
                       order by case when max(m.created_at) is null then 1 else 0 end,
                                max(m.created_at) desc, lower(c.name)""",
                    (g["id"],),
                ).fetchall()
                groups.append(
                    {
                        "guildId": str(g["id"]),
                        "account": "@" + (acc["username"] if acc else str(g["id"])),
                        "conversations": [
                            {
                                "id": str(c["id"]),
                                "guildId": str(g["id"]),
                                "name": c["name"],
                                "type": c["type"],
                                "iconUrl": _dm_channel_icon(conn, c),
                                "messageCount": c["msg_count"],
                                "lastMessageAt": c["last_msg"],
                            }
                            for c in chans
                        ],
                    }
                )
        return {"groups": groups}

    @app.get("/api/channels/{channel_id}/messages")
    def get_messages(
        channel_id: str,
        before: str | None = None,
        after: str | None = None,
        around: str | None = None,
        limit: int = Query(50, ge=1, le=100),
    ):
        cid = _parse_id(channel_id, "channel_id")
        cols = "id, channel_id, author_id, content, created_at, edited_at, deleted_at, pinned, reply_to"

        with lock:
            ch = conn.execute("select id, guild_id, name, type, topic from channels where id = ?", (cid,)).fetchone()
            if not ch:
                raise HTTPException(404, "Channel not found")
            total = conn.execute("select count(*) from messages where channel_id = ?", (cid,)).fetchone()[0]

            has_more_older = False
            has_more_newer = False

            if around is not None:
                mid = _parse_id(around, "around")
                anchor = conn.execute(
                    f"select {cols} from messages where channel_id = ? and id = ?", (cid, mid)
                ).fetchone()
                if not anchor:
                    raise HTTPException(404, "Message not found")
                half = max(10, limit // 2)
                older = conn.execute(
                    f"""select {cols} from messages
                        where channel_id = ? and (created_at < ? or (created_at = ? and id < ?))
                        order by created_at desc, id desc limit ?""",
                    (cid, anchor["created_at"], anchor["created_at"], anchor["id"], half + 1),
                ).fetchall()
                has_more_older = len(older) > half
                older = list(reversed(older[:half]))

                newer = conn.execute(
                    f"""select {cols} from messages
                        where channel_id = ? and (created_at > ? or (created_at = ? and id > ?))
                        order by created_at asc, id asc limit ?""",
                    (cid, anchor["created_at"], anchor["created_at"], anchor["id"], half + 1),
                ).fetchall()
                has_more_newer = len(newer) > half
                newer = list(newer[:half])
                rows = older + [anchor] + newer

            elif before is not None:
                mid = _parse_id(before, "before")
                anchor = conn.execute(
                    "select created_at, id from messages where channel_id = ? and id = ?", (cid, mid)
                ).fetchone()
                if not anchor:
                    rows = []
                else:
                    fetched = conn.execute(
                        f"""select {cols} from messages
                            where channel_id = ? and (created_at < ? or (created_at = ? and id < ?))
                            order by created_at desc, id desc limit ?""",
                        (cid, anchor["created_at"], anchor["created_at"], anchor["id"], limit + 1),
                    ).fetchall()
                    has_more_older = len(fetched) > limit
                    rows = list(reversed(fetched[:limit]))
                    has_more_newer = True

            elif after is not None:
                mid = _parse_id(after, "after")
                anchor = conn.execute(
                    "select created_at, id from messages where channel_id = ? and id = ?", (cid, mid)
                ).fetchone()
                if not anchor:
                    rows = []
                else:
                    fetched = conn.execute(
                        f"""select {cols} from messages
                            where channel_id = ? and (created_at > ? or (created_at = ? and id > ?))
                            order by created_at asc, id asc limit ?""",
                        (cid, anchor["created_at"], anchor["created_at"], anchor["id"], limit + 1),
                    ).fetchall()
                    has_more_newer = len(fetched) > limit
                    rows = list(fetched[:limit])
                    has_more_older = True

            else:
                fetched = conn.execute(
                    f"""select {cols} from messages
                        where channel_id = ?
                        order by created_at desc, id desc limit ?""",
                    (cid, limit + 1),
                ).fetchall()
                has_more_older = len(fetched) > limit
                rows = list(reversed(fetched[:limit]))
                has_more_newer = False

            hydrated = hydrate_messages(conn, rows, ch["guild_id"])

        return {
            "channel": {
                "id": str(ch["id"]),
                "guildId": str(ch["guild_id"]),
                "name": ch["name"],
                "type": ch["type"],
                "topic": ch["topic"],
            },
            "total": total,
            "hasMoreOlder": has_more_older,
            "hasMoreNewer": has_more_newer,
            "messages": hydrated,
        }

    @app.get("/api/guilds/{guild_id}/search")
    def search_guild(
        guild_id: str,
        q: str = "",
        regex: bool = False,
        oldest: bool = False,
        offset: int = Query(0, ge=0),
        limit: int = Query(search.PAGE_SIZE, ge=1, le=50),
        page: int | None = Query(None, ge=0),
    ):
        gid = _parse_id(guild_id, "guild_id")
        with lock:
            if page is not None:
                return search.run(conn, gid, q, regex, page, oldest, limit=limit)
            return search.run(conn, gid, q, regex, 0, oldest, limit=limit, offset=offset)

    @app.get("/api/search")
    def search_all(
        q: str = "",
        regex: bool = False,
        oldest: bool = False,
        offset: int = Query(0, ge=0),
        limit: int = Query(search.PAGE_SIZE, ge=1, le=50),
        page: int | None = Query(None, ge=0),
    ):
        with lock:
            if page is not None:
                return search.run(conn, None, q, regex, page, oldest, limit=limit)
            return search.run(conn, None, q, regex, 0, oldest, limit=limit, offset=offset)

    @app.get("/api/users")
    def list_users(
        q: str = "",
        server: str = "",
        nitro: bool = False,
        sort: str = "name",
        offset: int = Query(0, ge=0),
        limit: int = Query(60, ge=1, le=100),
    ):
        where = ["1 = 1"]
        params: list[Any] = []

        if server:
            sid = _parse_id(server, "server")
            where.append(
                """(exists (select 1 from members gm where gm.guild_id = ? and gm.user_id = u.id)
                  or exists (select 1 from messages m join channels c on c.id = m.channel_id
                             where c.guild_id = ? and m.author_id = u.id))"""
            )
            params.extend([sid, sid])

        qt = q.strip()
        if qt:
            pat = f"%{escape_like(qt)}%"
            clauses = [
                "lower(u.username) like lower(?) escape '\\'",
                "lower(coalesce(u.global_name, '')) like lower(?) escape '\\'",
                "lower(coalesce(u.bio, '')) like lower(?) escape '\\'",
                "exists (select 1 from members gm where gm.user_id = u.id and lower(coalesce(gm.nick, '')) like lower(?) escape '\\')",
                "exists (select 1 from nick_history nh where nh.user_id = u.id and lower(nh.nick) like lower(?) escape '\\')",
            ]
            sub_params: list[Any] = [pat, pat, pat, pat, pat]
            if (uid := db.parse_id(qt)) is not None:
                clauses.insert(0, "u.id = ?")
                sub_params.insert(0, uid)
            where.append("(" + " or ".join(clauses) + ")")
            params.extend(sub_params)

        if nitro:
            where.append("u.premium_type is not null and u.premium_type > 0")

        where_sql = " and ".join(where)
        order_sql = {
            "messages": "msg_count desc, lower(coalesce(u.global_name, u.username)) asc",
            "recent": "case when u.seen_at is null then 1 else 0 end, u.seen_at desc",
            "age": "case when u.created_at is null then 1 else 0 end, u.created_at asc",
        }.get(sort, "lower(coalesce(u.global_name, u.username)) asc")

        with lock:
            total = conn.execute(f"select count(*) from users u where {where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"""select u.id, u.username, u.global_name, u.avatar_sha256, u.bot, u.bio,
                           u.premium_type, u.premium_since, u.created_at, u.seen_at,
                           (select count(*) from messages m where m.author_id = u.id) as msg_count
                    from users u
                    where {where_sql}
                    order by {order_sql}
                    limit ? offset ?""",
                [*params, limit, offset],
            ).fetchall()

            server_opts: list[dict[str, str]] = []
            if offset == 0:
                srows = conn.execute(
                    "select id, name from guilds where is_dm = 0 order by lower(name)"
                ).fetchall()
                server_opts = [{"id": str(r["id"]), "name": r["name"]} for r in srows]

        return {
            "total": total,
            "hasMore": offset + len(rows) < total,
            "servers": server_opts,
            "users": [
                {
                    "id": str(r["id"]),
                    "username": r["username"],
                    "displayName": r["global_name"] or r["username"],
                    "avatarUrl": blob_url(r["avatar_sha256"]),
                    "isBot": bool(r["bot"]),
                    "bio": r["bio"],
                    "nitro": _nitro_label(r["premium_type"]),
                    "nitroSince": r["premium_since"],
                    "messages": r["msg_count"],
                }
                for r in rows
            ],
        }

    @app.get("/api/guilds/{guild_id}/members")
    def list_members(
        guild_id: str,
        q: str = "",
        role: str = "",
        sort: str = "joined",
        offset: int = Query(0, ge=0),
        limit: int = Query(60, ge=1, le=100),
    ):
        gid = _parse_id(guild_id, "guild_id")
        where = ["gm.guild_id = ?"]
        params: list[Any] = [gid]

        qt = q.strip()
        if qt:
            pat = f"%{escape_like(qt)}%"
            where.append(
                """(lower(coalesce(gm.nick, '')) like lower(?) escape '\\'
                  or lower(coalesce(u.username, '')) like lower(?) escape '\\'
                  or lower(coalesce(u.global_name, '')) like lower(?) escape '\\')"""
            )
            params.extend([pat, pat, pat])

        if role:
            where.append("exists (select 1 from json_each(gm.roles) where cast(json_each.value as text) = ?)")
            params.append(role)

        where_sql = " and ".join(where)
        order_sql = {
            "name": "lower(coalesce(gm.nick, u.global_name, u.username, '')) asc",
            "messages": "msg_count desc, lower(coalesce(gm.nick, u.global_name, u.username, '')) asc",
        }.get(sort, "case when gm.joined_at is null then 1 else 0 end, gm.joined_at desc")

        with lock:
            total = conn.execute(
                f"select count(*) from members gm left join users u on u.id = gm.user_id where {where_sql}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                f"""select gm.user_id, gm.nick, gm.joined_at, gm.roles,
                           u.username, u.global_name, u.avatar_sha256, u.bot,
                           (select count(*) from messages m join channels c on c.id = m.channel_id
                            where c.guild_id = ? and m.author_id = gm.user_id) as msg_count
                    from members gm
                    left join users u on u.id = gm.user_id
                    where {where_sql}
                    order by {order_sql}
                    limit ? offset ?""",
                [gid, *params, limit, offset],
            ).fetchall()
            roles_rows = conn.execute(
                "select id, name, color, position from roles where guild_id = ? order by position desc, id asc",
                (gid,),
            ).fetchall()

        role_map = {
            str(r["id"]): {"id": str(r["id"]), "name": r["name"], "color": role_hex(r["color"])}
            for r in roles_rows
        }

        members_out = []
        for r in rows:
            try:
                rids = json.loads(r["roles"] or "[]")
            except Exception:
                rids = []
            members_out.append(
                {
                    "userId": str(r["user_id"]),
                    "username": r["username"] or "unknown",
                    "displayName": r["nick"] or r["global_name"] or r["username"] or "Unknown",
                    "avatarUrl": blob_url(r["avatar_sha256"]),
                    "isBot": bool(r["bot"]) if r["bot"] is not None else False,
                    "joinedAt": r["joined_at"],
                    "messages": r["msg_count"],
                    "roles": [role_map[str(rid)] for rid in rids if str(rid) in role_map],
                }
            )

        return {
            "total": total,
            "hasMore": offset + len(rows) < total,
            "roles": list(role_map.values()),
            "members": members_out,
        }

    @app.get("/api/users/{user_id}/profile")
    def get_user_profile(user_id: str, guildId: str | None = None):
        uid = _parse_id(user_id, "user_id")
        gid = _parse_id(guildId, "guildId") if guildId else None

        with lock:
            u = conn.execute(
                """select id, username, global_name, avatar_sha256, bot, created_at, bio,
                          premium_type, premium_since
                   from users where id = ?""",
                (uid,),
            ).fetchone()
            if not u:
                raise HTTPException(404, "User not found")

            member = None
            roles_out: list[dict[str, str]] = []
            nicknames: list[dict[str, Any]] = []
            banner_color = "#5865f2"

            if gid is not None:
                member = conn.execute(
                    "select nick, roles from members where user_id = ? and guild_id = ?", (uid, gid)
                ).fetchone()
                try:
                    rids = {str(x) for x in json.loads(member["roles"] or "[]")} if member else set()
                except Exception:
                    rids = set()
                if rids:
                    for r in conn.execute(
                        "select id, name, color, position from roles where guild_id = ? order by position desc, id asc",
                        (gid,),
                    ).fetchall():
                        if str(r["id"]) in rids:
                            c = role_hex(r["color"])
                            if c and banner_color == "#5865f2":
                                banner_color = c
                            roles_out.append({"id": str(r["id"]), "name": r["name"], "color": c or "#80848e"})
                nrows = conn.execute(
                    "select nick, first_seen_at from nick_history where guild_id = ? and user_id = ? order by first_seen_at desc",
                    (gid, uid),
                ).fetchall()
                nicknames = [{"nickname": n["nick"], "firstSeenAt": n["first_seen_at"]} for n in nrows]
                msg_count = conn.execute(
                    """select count(*) from messages m join channels c on c.id = m.channel_id
                       where m.author_id = ? and c.guild_id = ?""",
                    (uid, gid),
                ).fetchone()[0]
            else:
                msg_count = conn.execute("select count(*) from messages where author_id = ?", (uid,)).fetchone()[0]

            avatars = conn.execute(
                "select avatar_sha256, first_seen_at from avatar_history where user_id = ? order by first_seen_at desc",
                (uid,),
            ).fetchall()

            gm_rows = conn.execute("select guild_id, nick from members where user_id = ?", (uid,)).fetchall()
            msg_gids = conn.execute(
                "select distinct c.guild_id from messages m join channels c on c.id = m.channel_id where m.author_id = ?",
                (uid,),
            ).fetchall()
            all_gids = sorted({r["guild_id"] for r in gm_rows} | {r["guild_id"] for r in msg_gids})
            gm_nicks = {r["guild_id"]: r["nick"] for r in gm_rows if r["nick"]}

            servers = []
            if all_gids:
                marks = ",".join("?" * len(all_gids))
                for g in conn.execute(
                    f"select id, name, icon_sha256 from guilds where is_dm = 0 and id in ({marks}) order by lower(name)",
                    all_gids,
                ).fetchall():
                    servers.append(
                        {
                            "guildId": str(g["id"]),
                            "name": g["name"],
                            "iconUrl": blob_url(g["icon_sha256"]),
                            "archived": True,
                            "nickname": gm_nicks.get(g["id"]),
                            "viaAccount": None,
                        }
                    )

        return {
            "id": str(u["id"]),
            "username": u["username"],
            "displayName": (member["nick"] if member and member["nick"] else None) or u["global_name"] or u["username"],
            "serverNickname": member["nick"] if member else None,
            "avatarUrl": blob_url(u["avatar_sha256"]),
            "isBot": bool(u["bot"]),
            "createdAt": u["created_at"],
            "bio": u["bio"],
            "premiumType": u["premium_type"],
            "nitro": _nitro_label(u["premium_type"]),
            "nitroSince": u["premium_since"],
            "messageCount": msg_count,
            "bannerColor": banner_color,
            "roles": roles_out,
            "avatars": [
                {"url": blob_url(a["avatar_sha256"]), "firstSeenAt": a["first_seen_at"]}
                for a in avatars
            ],
            "nicknames": nicknames,
            "servers": servers,
        }

    # -------------------------------------------------------------- Admin API

    @app.get("/api/admin/accounts")
    def admin_list_accounts():
        with lock:
            rows = conn.execute(
                """select id, kind, user_id, name, avatar_sha256, sync_interval_min,
                          state, activity, error, last_sync_at, updated_at
                   from accounts order by id asc"""
            ).fetchall()
        return {"accounts": [_serialize_account(r) for r in rows]}

    @app.post("/api/admin/accounts")
    def admin_add_account(body: AddAccountBody):
        require_writable()
        kind = body.kind.strip().lower()
        if kind not in ("bot", "user"):
            raise HTTPException(400, "Account kind must be 'bot' or 'user'")
        token = body.token.strip().strip('"').strip("'")
        if not token:
            raise HTTPException(400, "Empty token")
        with lock:
            try:
                with conn:
                    cur = conn.execute(
                        "insert into accounts (kind, token, state, updated_at) values (?, ?, 'offline', ?)",
                        (kind, token, db.now()),
                    )
                    acc_id = cur.lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Account with this token already exists")
            row = conn.execute(
                """select id, kind, user_id, name, avatar_sha256, sync_interval_min,
                          state, activity, error, last_sync_at, updated_at
                   from accounts where id = ?""",
                (acc_id,),
            ).fetchone()
        return _serialize_account(row)

    @app.get("/api/admin/accounts/{account_id}")
    def admin_get_account(account_id: str):
        aid = _parse_id(account_id, "account_id")
        with lock:
            acc = conn.execute(
                """select id, kind, user_id, name, avatar_sha256, sync_interval_min,
                          state, activity, error, last_sync_at, updated_at
                   from accounts where id = ?""",
                (aid,),
            ).fetchone()
            if not acc:
                raise HTTPException(404, "Account not found")

            guilds = conn.execute(
                """select ag.guild_id, ag.name, ag.icon_url, ag.member_count, ag.is_dm, ag.messages, ag.members,
                          g.icon_sha256 as archived_icon_sha256
                   from account_guilds ag
                   left join guilds g on g.id = ag.guild_id
                   where ag.account_id = ?
                   order by ag.is_dm desc, lower(ag.name)""",
                (aid,),
            ).fetchall()

            chans = conn.execute(
                """select ac.channel_id, ac.guild_id, ac.name, ac.category, ac.icon_url, ac.position,
                          ac.enabled, ac.priority,
                          ch.icon_sha256 as archived_icon_sha256,
                          ss.complete, ss.oldest_id, ss.newest_id, ss.error as sync_error, ss.updated_at as sync_updated_at,
                          (select count(*) from messages m where m.channel_id = ac.channel_id)
                          + (select count(*) from messages m join channels t on t.id = m.channel_id
                             where t.parent_id = ac.channel_id) as msg_count  -- with its threads/posts
                   from account_channels ac
                   left join channels ch on ch.id = ac.channel_id
                   left join sync_state ss on ss.channel_id = ac.channel_id
                   where ac.account_id = ?
                   order by ac.position, lower(ac.name)""",
                (aid,),
            ).fetchall()

        chans_by_guild: dict[int, list[dict[str, Any]]] = {}
        for c in chans:
            has_sync = (
                c["complete"] is not None
                or c["oldest_id"] is not None
                or c["newest_id"] is not None
                or c["sync_error"] is not None
            )
            chans_by_guild.setdefault(c["guild_id"], []).append(
                {
                    "channelId": str(c["channel_id"]),
                    "guildId": str(c["guild_id"]),
                    "name": c["name"],
                    "category": c["category"],
                    "iconUrl": blob_url(c["archived_icon_sha256"]) or c["icon_url"],
                    "position": c["position"],
                    "enabled": bool(c["enabled"]),
                    "priority": bool(c["priority"]),
                    "messageCount": c["msg_count"],
                    "sync": {
                        "complete": bool(c["complete"]),
                        "oldestId": str(c["oldest_id"]) if c["oldest_id"] is not None else None,
                        "newestId": str(c["newest_id"]) if c["newest_id"] is not None else None,
                        "error": c["sync_error"],
                        "updatedAt": c["sync_updated_at"],
                    }
                    if has_sync
                    else None,
                }
            )

        return {
            "account": _serialize_account(acc),
            "guilds": [
                {
                    "guildId": str(g["guild_id"]),
                    "name": g["name"],
                    "iconUrl": blob_url(g["archived_icon_sha256"]) or g["icon_url"],
                    "memberCount": g["member_count"],
                    "isDm": bool(g["is_dm"]),
                    "messages": bool(g["messages"]),
                    "members": bool(g["members"]),
                    "channels": chans_by_guild.get(g["guild_id"], []),
                }
                for g in guilds
            ],
        }

    @app.patch("/api/admin/accounts/{account_id}")
    def admin_update_account(account_id: str, body: AccountPatchBody):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        fields = body.model_fields_set
        if "syncIntervalMin" in fields:
            interval = body.syncIntervalMin
        elif "sync_interval_min" in fields:
            interval = body.sync_interval_min
        else:
            raise HTTPException(400, "No updatable fields provided")

        if interval is not None and interval < 1:
            raise HTTPException(400, "sync_interval_min must be >= 1 or null")

        with lock:
            with conn:
                cur = conn.execute(
                    "update accounts set sync_interval_min = ?, updated_at = ? where id = ?",
                    (interval, db.now(), aid),
                )
            if cur.rowcount == 0:
                raise HTTPException(404, "Account not found")
            row = conn.execute(
                """select id, kind, user_id, name, avatar_sha256, sync_interval_min,
                          state, activity, error, last_sync_at, updated_at
                   from accounts where id = ?""",
                (aid,),
            ).fetchone()
        return _serialize_account(row)

    @app.delete("/api/admin/accounts/{account_id}")
    def admin_delete_account(account_id: str):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        with lock:
            with conn:
                cur = conn.execute("delete from accounts where id = ?", (aid,))
        if cur.rowcount == 0:
            raise HTTPException(404, "Account not found")
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/sync")
    def admin_sync_account_now(account_id: str):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        with lock:
            with conn:
                cur = conn.execute(
                    "update accounts set last_sync_at = null, updated_at = ? where id = ?",
                    (db.now(), aid),
                )
        if cur.rowcount == 0:
            raise HTTPException(404, "Account not found")
        return {"ok": True}

    @app.patch("/api/admin/accounts/{account_id}/guilds/{guild_id}")
    def admin_toggle_account_guild(account_id: str, guild_id: str, body: AccountGuildPatchBody):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        gid = _parse_id(guild_id, "guild_id")
        with lock:
            row = conn.execute(
                "select 1 from account_guilds where account_id = ? and guild_id = ?", (aid, gid)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Account guild not found")
            with conn:
                if body.messages is not None:
                    conn.execute(
                        "update account_guilds set messages = ? where account_id = ? and guild_id = ?",
                        (int(body.messages), aid, gid),
                    )
                if body.members is not None:
                    conn.execute(
                        "update account_guilds set members = ? where account_id = ? and guild_id = ?",
                        (int(body.members), aid, gid),
                    )
        return {"ok": True}

    @app.patch("/api/admin/accounts/{account_id}/guilds/{guild_id}/channels")
    def admin_bulk_account_channels(account_id: str, guild_id: str, body: BulkChannelsPatchBody):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        gid = _parse_id(guild_id, "guild_id")
        with lock:
            with conn:
                conn.execute(
                    "update account_channels set enabled = ? where account_id = ? and guild_id = ?",
                    (int(body.enabled), aid, gid),
                )
        return {"ok": True}

    @app.patch("/api/admin/accounts/{account_id}/channels/{channel_id}")
    def admin_toggle_account_channel(account_id: str, channel_id: str, body: AccountChannelPatchBody):
        require_writable()
        aid = _parse_id(account_id, "account_id")
        cid = _parse_id(channel_id, "channel_id")
        with lock:
            row = conn.execute(
                "select 1 from account_channels where account_id = ? and channel_id = ?", (aid, cid)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Account channel not found")
            with conn:
                if body.enabled is not None:
                    conn.execute(
                        "update account_channels set enabled = ? where account_id = ? and channel_id = ?",
                        (int(body.enabled), aid, cid),
                    )
                if body.priority is not None:
                    conn.execute(
                        "update account_channels set priority = ? where account_id = ? and channel_id = ?",
                        (int(body.priority), aid, cid),
                    )
        return {"ok": True}

    @app.get("/api/admin/guilds")
    def admin_list_guilds():
        with lock:
            rows = conn.execute(
                """select g.id, g.name, g.icon_sha256, g.is_dm, g.synced_at,
                          (select count(*) from channels c where c.guild_id = g.id) as channel_count,
                          (select count(*) from messages m join channels c on c.id = m.channel_id
                           where c.guild_id = g.id) as message_count,
                          (select count(*) from attachments a
                           join messages m on m.id = a.message_id
                           join channels c on c.id = m.channel_id
                           where c.guild_id = g.id) as attachment_count
                   from guilds g
                   order by g.is_dm asc, lower(g.name)"""
            ).fetchall()
            out = []
            for r in rows:
                gid = r["id"]
                blob_bytes = conn.execute(
                    """select coalesce(sum(b.size), 0) from blobs b
                       where b.sha256 in (
                           select icon_sha256 from guilds where id = ? and icon_sha256 is not null
                           union
                           select icon_sha256 from channels where guild_id = ? and icon_sha256 is not null
                           union
                           select a.sha256 from attachments a
                           join messages m on m.id = a.message_id
                           join channels c on c.id = m.channel_id
                           where c.guild_id = ? and a.sha256 is not null
                       )""",
                    (gid, gid, gid),
                ).fetchone()[0]
                out.append(
                    {
                        "id": str(gid),
                        "name": r["name"],
                        "iconUrl": blob_url(r["icon_sha256"]),
                        "isDm": bool(r["is_dm"]),
                        "syncedAt": r["synced_at"],
                        "channelCount": r["channel_count"],
                        "messageCount": r["message_count"],
                        "attachmentCount": r["attachment_count"],
                        "blobBytes": blob_bytes,
                    }
                )
        return {"guilds": out}

    @app.delete("/api/admin/guilds/{guild_id}")
    def admin_remove_guild(guild_id: str, force: bool = False):
        require_writable()
        gid = _parse_id(guild_id, "guild_id")
        job = running_job(gid, "snapshot")
        if job and not force:
            # removing now would delete what the snapshot is still copying
            raise HTTPException(409, "a snapshot of this server is still being made")
        with lock:
            exists = conn.execute("select 1 from guilds where id = ?", (gid,)).fetchone()
            if not exists:
                raise HTTPException(404, "Guild not found")
            gc_files, gc_bytes = store.remove_guild(conn, blobs, gid)
        return {"ok": True, "gcFiles": gc_files, "gcBytes": gc_bytes}

    @app.get("/api/admin/settings")
    def admin_get_settings():
        with lock:
            values = _read_settings(conn)
        return {"settings": values, "defaults": {**TEXT_SETTINGS, **SETTINGS_DEFAULTS},
                "envAdminIds": [p for p in re.split(r"[\s,;]+", os.environ.get("ARCHICORD_ADMINS", "")) if p]}

    @app.patch("/api/admin/settings")
    @app.put("/api/admin/settings")
    def admin_update_settings(body: dict[str, Any]):
        require_writable()
        updates: dict[str, int | str] = {}
        for key, raw in body.items():
            if key in TEXT_SETTINGS:
                ids = [p for p in re.split(r"[\s,;]+", str(raw or "")) if p]
                if not all(db.parse_id(p) is not None for p in ids):
                    raise HTTPException(400, f"{key} must be discord user ids separated by commas")
                updates[key] = ",".join(dict.fromkeys(ids))
                continue
            if key not in SETTINGS_DEFAULTS:
                raise HTTPException(400, f"Unknown setting: {key}")
            if isinstance(raw, bool):
                raise HTTPException(400, f"Invalid integer value for {key}")
            if raw == "" and key.endswith("_id"):
                raw = 0
            try:
                val = int(raw)
            except (TypeError, ValueError):
                raise HTTPException(400, f"Invalid integer value for {key}")
            if not _SETTINGS_MIN[key] <= val <= db.MAX_INT:
                raise HTTPException(400, f"{key} must be between {_SETTINGS_MIN[key]} and {db.MAX_INT}")
            updates[key] = val

        with lock:
            for key, val in updates.items():
                db.set_setting(conn, key, str(val))
            values = _read_settings(conn)
        return {"settings": values, "defaults": {**TEXT_SETTINGS, **SETTINGS_DEFAULTS},
                "envAdminIds": [p for p in re.split(r"[\s,;]+", os.environ.get("ARCHICORD_ADMINS", "")) if p]}

    @app.get("/api/admin/mirrors")
    def admin_list_mirrors():
        with lock:
            rows = conn.execute(
                """select mr.id, mr.source_channel_id, mr.dest_channel_id, mr.webhook_id,
                          mr.created_by, mr.created_at,
                          sc.name as source_channel_name, sg.name as source_guild_name,
                          dc.name as dest_channel_name, dg.name as dest_guild_name,
                          (select count(*) from mirror_map mm where mm.mirror_id = mr.id) as mirrored_count
                   from mirrors mr
                   left join channels sc on sc.id = mr.source_channel_id
                   left join guilds sg on sg.id = sc.guild_id
                   left join channels dc on dc.id = mr.dest_channel_id
                   left join guilds dg on dg.id = dc.guild_id
                   order by mr.id desc"""
            ).fetchall()
        return {
            "mirrors": [
                {
                    "id": str(r["id"]),
                    "sourceChannelId": str(r["source_channel_id"]),
                    "sourceChannelName": r["source_channel_name"],
                    "sourceGuildName": r["source_guild_name"],
                    "destChannelId": str(r["dest_channel_id"]),
                    "destChannelName": r["dest_channel_name"],
                    "destGuildName": r["dest_guild_name"],
                    "webhookId": str(r["webhook_id"]) if r["webhook_id"] is not None else None,
                    "createdBy": str(r["created_by"]) if r["created_by"] is not None else None,
                    "createdAt": r["created_at"],
                    "mirroredCount": r["mirrored_count"],
                }
                for r in rows
            ]
        }

    @app.delete("/api/admin/mirrors/{mirror_id}")
    def admin_delete_mirror(mirror_id: str):
        require_writable()
        mid = _parse_id(mirror_id, "mirror_id")
        with lock:
            with conn:
                cur = conn.execute("delete from mirrors where id = ?", (mid,))
        if cur.rowcount == 0:
            raise HTTPException(404, "Mirror not found")
        return {"ok": True}

    @app.get("/api/admin/exports")
    def admin_list_exports():
        files = []
        if exports_dir.is_dir():
            for entry in exports_dir.iterdir():
                if not entry.is_file() or entry.name.startswith("."):
                    continue  # dotfiles are exports still being written
                st = entry.stat()
                files.append(
                    {
                        "filename": entry.name,
                        "size": st.st_size,
                        "modifiedAt": db.iso(datetime.fromtimestamp(st.st_mtime, timezone.utc)),
                    }
                )
        files.sort(key=lambda f: f["modifiedAt"] or "", reverse=True)
        return {"files": files}

    # snapshots and dce exports run in a background thread; the ui polls /api/admin/jobs
    jobs: dict[str, dict[str, Any]] = {}
    jobs_lock = threading.Lock()

    def running_job(gid: int, kind: str | None = None) -> dict[str, Any] | None:
        with jobs_lock:
            return next((j for j in jobs.values() if j["state"] == "running" and j["guildId"] == str(gid)
                         and (kind is None or j["kind"] == kind)), None)

    def start_job(kind: str, gid: int, work) -> dict[str, Any]:
        with lock:
            row = conn.execute("select name from guilds where id = ?", (gid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Guild not found")
        if running_job(gid, kind):
            raise HTTPException(409, f"a {kind} of this server is already being made")
        job = {"id": os.urandom(6).hex(), "kind": kind, "guildId": str(gid), "guildName": row["name"],
               "state": "running", "filename": None, "size": 0,
               "error": None, "startedAt": db.now(), "finishedAt": None}

        def run() -> None:
            try:
                path = Path(work())
                job.update(state="done", filename=path.name,
                           size=path.stat().st_size if path.is_file() else 0)
            except Exception as exc:  # shown in the ui; the thread must not die silently
                job.update(state="failed", error=str(exc) or type(exc).__name__)
            finally:
                job["finishedAt"] = db.now()

        with jobs_lock:
            jobs[job["id"]] = job
            for old in sorted((j for j in jobs.values() if j["state"] != "running"),
                              key=lambda j: j["startedAt"])[:-20]:
                jobs.pop(old["id"], None)  # keep the last 20 finished
        threading.Thread(target=run, name=f"{kind}-{gid}", daemon=True).start()
        return job

    def export_guild_id(body) -> int:
        raw_gid = body.guildId or body.guild_id
        if not raw_gid:
            raise HTTPException(400, "guildId is required")
        return _parse_id(raw_gid, "guildId")

    @app.get("/api/admin/jobs")
    def admin_list_jobs():
        with jobs_lock:
            items = sorted(jobs.values(), key=lambda j: j["startedAt"], reverse=True)
            return {"jobs": [dict(j) for j in items]}

    @app.post("/api/admin/exports/snapshot", status_code=202)
    def admin_create_snapshot(body: ExportGuildBody):
        require_writable()
        gid = export_guild_id(body)
        from . import exports as archicord_exports

        exports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        final = exports_dir / f"snapshot-{gid}-{stamp}.zip"

        def work():
            # written under a hidden name so the file list never shows a half-made zip
            part = exports_dir / f".{final.name}.part"
            try:
                archicord_exports.snapshot(data_path, gid, part)
                os.replace(part, final)
            finally:
                part.unlink(missing_ok=True)
            return final

        return {"ok": True, "job": start_job("snapshot", gid, work)}

    @app.post("/api/admin/exports/dce", status_code=202)
    def admin_create_dce_export(body: ExportGuildBody):
        require_writable()
        gid = export_guild_id(body)
        from . import exports as archicord_exports

        exports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

        def work():
            staging = exports_dir / f".dce-{gid}-{stamp}"
            made = Path(archicord_exports.export_dce(data_path, gid, staging, zip=True))
            final = exports_dir / f"dce-{gid}-{stamp}.zip"
            os.replace(made, final)
            shutil.rmtree(staging, ignore_errors=True)
            return final

        return {"ok": True, "job": start_job("dce", gid, work)}

    @app.get("/api/admin/exports/{filename}")
    def admin_download_export(filename: str):
        if Path(filename).name != filename or filename in (".", ".."):
            raise HTTPException(400, "Invalid filename")
        if not exports_dir.is_dir():
            raise HTTPException(404, "Export not found")
        target = (exports_dir / filename).resolve()
        if target.parent != exports_dir.resolve() or not target.is_file():
            raise HTTPException(404, "Export not found")
        return FileResponse(target, filename=filename)

    @app.delete("/api/admin/exports/{filename}")
    def admin_delete_export(filename: str):
        require_writable()
        if Path(filename).name != filename or filename in (".", ".."):
            raise HTTPException(400, "Invalid filename")
        if not exports_dir.is_dir():
            raise HTTPException(404, "Export not found")
        target = (exports_dir / filename).resolve()
        if target.parent != exports_dir.resolve() or not target.is_file():
            raise HTTPException(404, "Export not found")
        target.unlink()
        return {"ok": True}

    # ----------------------------------------------------- Static UI + SPA

    if (ui_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=ui_dir / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(404)
        if full_path and ui_dir.is_dir():
            candidate = (ui_dir / full_path).resolve()
            try:
                candidate.relative_to(ui_dir.resolve())
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass
        if full_path and _STATIC_EXT_RE.search(Path(full_path).name):
            raise HTTPException(404)
        index = ui_dir / "index.html"
        if index.is_file():
            return FileResponse(index)
        return JSONResponse({"status": "api running; build web/ui to serve frontend"})

    return app
