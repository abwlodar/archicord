"""Discord-style message search over SQLite (FTS5 trigram + SQL filters + regex)."""

from __future__ import annotations

import json
import mimetypes
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import iso, parse_id

PAGE_SIZE = 25

_TOKEN_RE = re.compile(
    r'(?P<key>from|mentions|in|has|before|after|during|on|author_type|pinned|is):(?:"(?P<qval>[^"]*)"|(?P<val>\S+))',
    re.IGNORECASE,
)


def blob_url(sha256: str | None) -> str | None:
    return f"/api/blob/{sha256}" if sha256 else None


def role_hex(color: int | None) -> str | None:
    return f"#{color:06x}" if color and color > 0 else None


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_date(text: str) -> datetime | None:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _placeholders(n: int) -> str:
    return ",".join("?" * n)


def hydrate_messages(
    conn: sqlite3.Connection,
    rows: list[sqlite3.Row],
    guild_id: int | None = None,
) -> list[dict[str, Any]]:
    """Expand raw message rows into the JSON payload expected by the UI."""
    if not rows:
        return []

    msg_ids = [r["id"] for r in rows]
    author_ids = list({r["author_id"] for r in rows})
    m_marks = _placeholders(len(msg_ids))
    a_marks = _placeholders(len(author_ids))

    # Resolve guild_id per message when searching across multiple guilds.
    msg_guild: dict[int, int] = {}
    if guild_id is not None:
        guild_ids = [guild_id]
        for r in rows:
            msg_guild[r["id"]] = guild_id
    else:
        cids = list({r["channel_id"] for r in rows})
        c_rows = conn.execute(
            f"select id, guild_id from channels where id in ({_placeholders(len(cids))})",
            cids,
        ).fetchall()
        c_guild = {c["id"]: c["guild_id"] for c in c_rows}
        guild_ids = list(set(c_guild.values()))
        for r in rows:
            msg_guild[r["id"]] = c_guild.get(r["channel_id"], 0)

    atts = conn.execute(  # * : alt text and duration exist from schema 2 on
        f"""select * from attachments where message_id in ({m_marks}) order by id""",
        msg_ids,
    ).fetchall()
    reacts = conn.execute(
        f"""select message_id, emoji, count from reactions
            where message_id in ({m_marks}) order by count desc, emoji asc""",
        msg_ids,
    ).fetchall()
    versions = conn.execute(
        f"""select message_id, content, edited_at, seen_at from message_versions
            where message_id in ({m_marks}) order by seen_at asc, rowid asc""",
        msg_ids,
    ).fetchall()
    users = conn.execute(
        f"select id, username, global_name, avatar_sha256, bot from users where id in ({a_marks})",
        author_ids,
    ).fetchall()

    member_map: dict[tuple[int, int], sqlite3.Row] = {}
    role_colors: dict[tuple[int, str], tuple[int, str]] = {}
    if guild_ids:
        g_marks = _placeholders(len(guild_ids))
        for m in conn.execute(
            f"select guild_id, user_id, nick, roles from members where guild_id in ({g_marks}) and user_id in ({a_marks})",
            [*guild_ids, *author_ids],
        ).fetchall():
            member_map[(m["guild_id"], m["user_id"])] = m
        for r in conn.execute(
            f"select guild_id, id, color, position from roles where guild_id in ({g_marks}) and color > 0 order by position desc",
            guild_ids,
        ).fetchall():
            hex_c = role_hex(r["color"])
            if hex_c:
                role_colors[(r["guild_id"], str(r["id"]))] = (r["position"], hex_c)

    user_map = {u["id"]: u for u in users}

    def author_color(gid: int, uid: int) -> str | None:
        mem = member_map.get((gid, uid))
        if not mem:
            return None
        try:
            rids = json.loads(mem["roles"] or "[]")
        except Exception:
            rids = []
        best: tuple[int, str] | None = None
        for rid in rids:
            rc = role_colors.get((gid, str(rid)))
            if rc and (best is None or rc[0] > best[0]):
                best = rc
        return best[1] if best else None

    att_by_msg: dict[int, list[dict[str, Any]]] = {}
    for a in atts:
        # older attachments came without a type: tell it by the file name
        ct = a["content_type"] or mimetypes.guess_type(a["filename"] or "")[0] or ""
        att_by_msg.setdefault(a["message_id"], []).append(
            {
                "id": str(a["id"]),
                "filename": a["filename"],
                "size": a["size"] or 0,
                "width": a["width"],
                "height": a["height"],
                "contentType": ct,
                "url": blob_url(a["sha256"]),
                "status": a["status"],
                "isImage": ct.lower().startswith("image/"),
                "isVideo": ct.lower().startswith("video/"),
                "isAudio": ct.lower().startswith("audio/"),
                "description": a["description"] if "description" in a.keys() else None,
                "durationSecs": a["duration_secs"] if "duration_secs" in a.keys() else None,
            }
        )

    react_by_msg: dict[int, list[dict[str, Any]]] = {}
    for r in reacts:
        react_by_msg.setdefault(r["message_id"], []).append({"emote": r["emoji"], "count": r["count"]})

    ver_by_msg: dict[int, list[dict[str, Any]]] = {}
    for v in versions:
        ver_by_msg.setdefault(v["message_id"], []).append(
            {
                "content": v["content"],
                "editedAt": v["edited_at"],
                "seenAt": v["seen_at"],
            }
        )

    ref_ids = list({r["reply_to"] for r in rows if r["reply_to"] is not None})
    ref_map: dict[int, dict[str, Any]] = {}
    if ref_ids:
        refs = conn.execute(
            f"""select m.id, m.content, m.author_id, u.username, u.global_name, mb.nick
                from messages m left join users u on u.id = m.author_id
                left join members mb on mb.user_id = m.author_id and mb.guild_id = ?
                where m.id in ({_placeholders(len(ref_ids))})""",
            [guild_id, *ref_ids],
        ).fetchall()
        for rf in refs:
            ref_map[rf["id"]] = {
                "id": str(rf["id"]),
                "authorName": rf["nick"] or rf["global_name"] or rf["username"] or "Unknown",
                "content": (rf["content"] or "")[:140],
                "emojis": {},
            }
    if ref_ids:  # custom emoji in the previews
        for rid, x in _extras(conn, ref_ids).items():
            if rid in ref_map:
                ref_map[rid]["emojis"] = x["emojis"]

    extras = _extras(conn, msg_ids)
    # the replied-to previews are shown with names too
    mentions = _mentions(conn, [r["content"] or "" for r in rows] + [x["content"] for x in ref_map.values()], guild_id)
    out: list[dict[str, Any]] = []
    for r in rows:
        gid = msg_guild[r["id"]]
        u = user_map.get(r["author_id"])
        mem = member_map.get((gid, r["author_id"]))
        display = (mem["nick"] if mem and mem["nick"] else None) or (
            (u["global_name"] or u["username"]) if u else "Unknown"
        )
        out.append(
            {
                "id": str(r["id"]),
                "channelId": str(r["channel_id"]),
                "author": {
                    "id": str(r["author_id"]),
                    "username": u["username"] if u else "unknown",
                    "displayName": display,
                    "avatarUrl": blob_url(u["avatar_sha256"]) if u else None,
                    "isBot": bool(u["bot"]) if u else False,
                    "color": author_color(gid, r["author_id"]),
                },
                "content": r["content"] or "",
                "rawContent": r["content"] or "",
                "timestamp": r["created_at"],
                "editedTimestamp": r["edited_at"],
                "deletedAt": r["deleted_at"],
                "versions": ver_by_msg.get(r["id"], []),
                "isPinned": bool(r["pinned"]),
                "replyTo": ref_map.get(r["reply_to"]) if r["reply_to"] is not None else None,
                "attachments": att_by_msg.get(r["id"], []),
                "reactions": react_by_msg.get(r["id"], []),
                "embeds": [],
                "stickers": [],
                "poll": None,
                "forwarded": None,
                "interaction": None,
                "emojis": {},
                "mentions": mentions,
                **extras.get(r["id"], {}),
            }
        )
    return out


def _embed(e: dict, i: int, files: dict[str, str]) -> dict[str, Any]:
    """Discord's embed json -> the ui's shape; pictures from the archive when stored."""
    def media(key: str) -> str | None:
        o = e.get(key) or {}
        # stored under the original address (earlier: the proxy one); unstored, the proxy still shows it
        return files.get(o.get("url")) or files.get(o.get("proxy_url")) or o.get("proxy_url") or o.get("url")
    return {
        "id": i,
        "type": e.get("type"),
        "title": e.get("title"),
        "description": e.get("description"),
        "url": e.get("url"),
        "timestamp": e.get("timestamp"),
        "color": role_hex(e.get("color")),
        "authorName": (e.get("author") or {}).get("name") or (e.get("provider") or {}).get("name"),
        "footerText": (e.get("footer") or {}).get("text"),
        "imageUrl": media("image") or media("thumbnail"),
        "thumbUrl": media("thumbnail"),
        "videoUrl": media("video") if e.get("type") == "gifv" else None,
        "fields": [{"name": f.get("name") or "", "value": f.get("value") or "", "inline": bool(f.get("inline"))}
                   for f in e.get("fields") or []],
    }


def poll_json(p: dict) -> dict[str, Any]:
    """Discord's poll json -> question, answers with their vote counts (ui and dce export)."""
    counts = {c["id"]: c.get("count") or 0 for c in (p.get("results") or {}).get("answer_counts") or []}
    answers = [{"text": (a.get("poll_media") or {}).get("text") or "",
                "emoji": ((a.get("poll_media") or {}).get("emoji") or {}).get("name"),
                "count": counts.get(a.get("answer_id"), 0)} for a in p.get("answers") or []]
    return {"question": (p.get("question") or {}).get("text") or "", "answers": answers,
            "total": sum(a["count"] for a in answers), "expiry": p.get("expiry"),
            "finalized": bool((p.get("results") or {}).get("is_finalized"))}


_USER_MENTION_RE = re.compile(r"<@!?(\d+)>")
_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
_CHANNEL_MENTION_RE = re.compile(r"<#(\d+)>")


def _mentions(conn: sqlite3.Connection, texts: list[str], guild_id: int | None = None) -> dict[str, dict[str, Any]]:
    """Names for the <@user>, <@&role> and <#channel> mentions in these texts (one lookup for the page).
    People by their nickname in the server, like discord shows them."""
    text = "\n".join(texts)
    out: dict[str, dict[str, Any]] = {"users": {}, "roles": {}, "channels": {}}
    for key, regex, sql, args in (
        ("users", _USER_MENTION_RE, "select u.id, coalesce(m.nick, u.global_name, u.username) as name from users u "
                                    "left join members m on m.user_id = u.id and m.guild_id = ? where u.id in ({})",
         [guild_id]),
        ("roles", _ROLE_MENTION_RE, "select id, name, color from roles where id in ({})", []),
        ("channels", _CHANNEL_MENTION_RE, "select id, name from channels where id in ({})", []),
    ):
        ids = [i for i in {parse_id(x) for x in regex.findall(text)} if i is not None]
        if not ids:
            continue
        for row in conn.execute(sql.format(_placeholders(len(ids))), args + ids):
            out[key][str(row["id"])] = (
                {"name": row["name"], "color": role_hex(row["color"])} if key == "roles" else row["name"]
            )
    return out


_EMOJI_FILE_RE = re.compile(r"/emojis/(\d+)\.")


def _extras(conn: sqlite3.Connection, msg_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Embeds, stickers, polls, forwards and bot commands. They exist from schema 2 on: an older
    archive opened read-only simply has none."""
    from .ingest import sticker_url

    marks = _placeholders(len(msg_ids))
    try:
        rows = conn.execute(f"select id, embeds, stickers, poll, forwarded, interaction from messages "
                            f"where id in ({marks})", msg_ids).fetchall()
        stored = conn.execute(f"select message_id, url, sha256 from message_media "
                              f"where message_id in ({marks}) and sha256 is not null", msg_ids).fetchall()
    except sqlite3.OperationalError:
        return {}
    files: dict[int, dict[str, str]] = {}
    for f in stored:
        files.setdefault(f["message_id"], {})[f["url"]] = blob_url(f["sha256"])
    who = {json.loads(r["interaction"])["user_id"] for r in rows if r["interaction"]}
    names = {str(u["id"]): u["global_name"] or u["username"] for u in conn.execute(
        f"select id, username, global_name from users where id in ({_placeholders(len(who))})",
        [int(w) for w in who]).fetchall()} if who else {}

    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        f = files.get(r["id"], {})
        item: dict[str, Any] = {
            "embeds": [_embed(e, i, f) for i, e in enumerate(json.loads(r["embeds"] or "[]"))],
            "stickers": [{"id": s["id"], "name": s.get("name") or "sticker", "url": f.get(sticker_url(s) or "")}
                         for s in json.loads(r["stickers"] or "[]")],
            "emojis": {m.group(1): blob for url, blob in f.items() if (m := _EMOJI_FILE_RE.search(url))},
        }
        if r["poll"]:
            item["poll"] = poll_json(json.loads(r["poll"]))
        if r["forwarded"]:
            fw = json.loads(r["forwarded"])
            item["forwarded"] = {"content": fw.get("content") or "", "timestamp": fw.get("timestamp"),
                                 "embeds": [_embed(e, i, f) for i, e in enumerate(fw.get("embeds") or [])]}
        if r["interaction"]:
            it = json.loads(r["interaction"])
            item["interaction"] = {"name": it.get("name"), "userId": it["user_id"],
                                   "userName": names.get(it["user_id"], "someone")}
        out[r["id"]] = item
    return out


def _resolve_users(conn: sqlite3.Connection, guild_id: int | None, names: list[str]) -> list[int]:
    ids: set[int] = set()
    for raw in names:
        if (uid := parse_id(raw)) is not None:
            ids.add(uid)
            continue
        for row in conn.execute(
            "select id from users where username = ? collate nocase or global_name = ? collate nocase",
            (raw, raw),
        ).fetchall():
            ids.add(row["id"])
        if guild_id is not None:
            mrows = conn.execute(
                "select user_id from members where guild_id = ? and nick = ? collate nocase",
                (guild_id, raw),
            ).fetchall()
        else:
            mrows = conn.execute(
                "select user_id from members where nick = ? collate nocase",
                (raw,),
            ).fetchall()
        for row in mrows:
            ids.add(row["user_id"])
    return sorted(ids)


def run(
    conn: sqlite3.Connection,
    guild_id: int | None,
    query: str = "",
    regex: bool = False,
    page: int = 0,
    oldest_first: bool = False,
    *,
    limit: int = PAGE_SIZE,
    offset: int | None = None,
) -> dict[str, Any]:
    """Run a Discord-style search query and return paginated hydrated messages.

    page is 0-based (25 messages per page by default). Repeating the same filter
    key combines its values with OR; different keys combine with AND.
    """
    from_vals: list[str] = []
    mention_vals: list[str] = []
    in_vals: list[str] = []
    has_vals: list[str] = []
    before_dts: list[datetime] = []
    after_dts: list[datetime] = []
    during_dts: list[datetime] = []
    author_types: list[str] = []
    pinned_vals: list[str] = []
    is_vals: list[str] = []

    def _consume(match: re.Match[str]) -> str:
        key = match.group("key").lower()
        val = (match.group("qval") if match.group("qval") is not None else match.group("val")).strip()
        if key == "from":
            from_vals.append(val.lstrip("@"))
        elif key == "mentions":
            mention_vals.append(val.lstrip("@"))
        elif key == "in":
            in_vals.append(val.lstrip("#"))
        elif key == "has":
            has_vals.append(val.lower())
        elif key == "before":
            dt = _parse_date(val)
            if dt is not None:
                before_dts.append(dt)
        elif key == "after":
            dt = _parse_date(val)
            if dt is not None:
                after_dts.append(dt)
        elif key in ("during", "on"):
            dt = _parse_date(val)
            if dt is not None:
                during_dts.append(dt)
        elif key == "author_type":
            author_types.append(val.lower())
        elif key == "pinned":
            pinned_vals.append(val.lower())
        elif key == "is":
            is_vals.append(val.lower())
        return " "

    remainder = _TOKEN_RE.sub(_consume, query or "")
    # Preserve inner spaces in regex mode; collapse whitespace for normal text search.
    free_text = remainder.strip() if regex else re.sub(r"\s+", " ", remainder).strip()

    if guild_id is not None:
        chans = conn.execute("select id, name from channels where guild_id = ?", (guild_id,)).fetchall()
    else:
        chans = conn.execute("select id, name from channels").fetchall()
    chan_names = {str(c["id"]): c["name"] for c in chans}

    where: list[str] = []
    params: list[Any] = []

    if guild_id is not None:
        where.append("c.guild_id = ?")
        params.append(guild_id)

    if free_text:
        if regex:
            try:
                re.compile(free_text)
            except re.error as exc:
                return {
                    "total": 0,
                    "hasMore": False,
                    "page": page,
                    "channelNames": chan_names,
                    "messages": [],
                    "error": f"Invalid regex: {exc}",
                }
            where.append("m.content regexp ?")
            params.append(free_text)
        elif len(free_text) >= 3:
            # Trigram FTS5 matches quoted phrases as case-insensitive substrings.
            phrase = '"' + free_text.replace('"', '""') + '"'
            where.append("m.id in (select rowid from messages_fts where messages_fts match ?)")
            params.append(phrase)
        else:
            where.append("lower(m.content) like lower(?) escape '\\'")
            params.append(f"%{escape_like(free_text)}%")

    if from_vals:
        uids = _resolve_users(conn, guild_id, from_vals)
        if uids:
            where.append(f"m.author_id in ({_placeholders(len(uids))})")
            params.extend(uids)
        else:
            where.append("1 = 0")

    if mention_vals:
        uids = _resolve_users(conn, guild_id, mention_vals)
        if uids:
            parts = []
            for uid in uids:
                parts.append("m.content like ? or m.content like ?")
                params.append(f"%<@{uid}>%")
                params.append(f"%<@!{uid}>%")
            where.append("(" + " or ".join(parts) + ")")
        else:
            where.append("1 = 0")

    if in_vals:
        cids = [
            c["id"]
            for c in chans
            if any(v == str(c["id"]) or v.lower() == c["name"].lower() for v in in_vals)
        ]
        if cids:
            where.append(f"m.channel_id in ({_placeholders(len(cids))})")
            params.extend(cids)
        else:
            where.append("1 = 0")

    if has_vals:
        parts = []
        for hv in dict.fromkeys(has_vals):
            if hv == "link":
                parts.append("(lower(m.content) like '%http://%' or lower(m.content) like '%https://%')")
            elif hv == "embed":
                parts.append("m.embeds is not null")
            elif hv == "sticker":
                parts.append("m.stickers is not null")
            elif hv == "poll":
                parts.append("m.poll is not null")
            elif hv == "forward":
                parts.append("m.forwarded is not null")
            elif hv == "file":
                parts.append("exists (select 1 from attachments a where a.message_id = m.id)")
            elif hv == "image":
                parts.append(
                    "exists (select 1 from attachments a where a.message_id = m.id "
                    "and lower(coalesce(a.content_type, '')) like 'image/%')"
                )
            elif hv == "video":
                parts.append(
                    "exists (select 1 from attachments a where a.message_id = m.id "
                    "and lower(coalesce(a.content_type, '')) like 'video/%')"
                )
            elif hv == "sound":
                parts.append(
                    "exists (select 1 from attachments a where a.message_id = m.id "
                    "and lower(coalesce(a.content_type, '')) like 'audio/%')"
                )
            else:
                parts.append("0")
        where.append("(" + " or ".join(parts) + ")")

    if before_dts:
        parts = []
        for dt in before_dts:
            parts.append("m.created_at < ?")
            params.append(iso(dt))
        where.append("(" + " or ".join(parts) + ")")

    if after_dts:
        parts = []
        for dt in after_dts:
            parts.append("m.created_at >= ?")
            params.append(iso(dt + timedelta(days=1)))
        where.append("(" + " or ".join(parts) + ")")

    if during_dts:
        parts = []
        for dt in during_dts:
            parts.append("(m.created_at >= ? and m.created_at < ?)")
            params.append(iso(dt))
            params.append(iso(dt + timedelta(days=1)))
        where.append("(" + " or ".join(parts) + ")")

    if author_types:
        parts = []
        for at in dict.fromkeys(author_types):
            if at == "user":
                parts.append("coalesce(u.bot, 0) = 0")
            elif at == "bot":
                parts.append("coalesce(u.bot, 0) = 1")
            else:
                parts.append("0")
        where.append("(" + " or ".join(parts) + ")")

    if pinned_vals:
        parts = []
        for pv in dict.fromkeys(pinned_vals):
            if pv == "true":
                parts.append("m.pinned = 1")
            elif pv == "false":
                parts.append("m.pinned = 0")
            else:
                parts.append("0")
        where.append("(" + " or ".join(parts) + ")")

    if is_vals:
        parts = []
        for iv in dict.fromkeys(is_vals):
            if iv == "deleted":
                parts.append("m.deleted_at is not null")
            elif iv == "edited":
                parts.append(
                    "(m.edited_at is not null or exists (select 1 from message_versions mv where mv.message_id = m.id))"
                )
            else:
                parts.append("0")
        where.append("(" + " or ".join(parts) + ")")

    where_sql = " and ".join(where) if where else "1 = 1"
    order_sql = "m.created_at asc, m.id asc" if oldest_first else "m.created_at desc, m.id desc"
    actual_offset = offset if offset is not None else max(0, page) * limit

    try:
        total = conn.execute(
            f"""select count(*) from messages m
                join channels c on c.id = m.channel_id
                left join users u on u.id = m.author_id
                where {where_sql}""",
            params,
        ).fetchone()[0]

        rows = conn.execute(
            f"""select m.id, m.channel_id, m.author_id, m.content, m.created_at,
                       m.edited_at, m.deleted_at, m.pinned, m.reply_to
                from messages m
                join channels c on c.id = m.channel_id
                left join users u on u.id = m.author_id
                where {where_sql}
                order by {order_sql}
                limit ? offset ?""",
            [*params, limit, actual_offset],
        ).fetchall()
    except sqlite3.Error as exc:
        return {
            "total": 0,
            "hasMore": False,
            "page": page,
            "channelNames": chan_names,
            "messages": [],
            "error": f"Invalid query: {exc}",
        }

    hydrated = hydrate_messages(conn, rows, guild_id)
    return {
        "total": total,
        "hasMore": actual_offset + len(hydrated) < total,
        "page": page,
        "channelNames": chan_names,
        "messages": hydrated,
        "error": None,
    }
