"""Guild snapshots and DiscordChatExporter-compatible JSON exports.

A snapshot is a self-contained .zip holding a manifest, a pruned archicord.db
with only one guild (no accounts, tokens, settings, or mirrors), and only the
blobs referenced by that guild. Extracting it into an empty directory yields a
data directory ready to be served read-only.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from . import blobs as blobs_mod
from . import db
from .ingest import CDN, emoji_url, sticker_url
from .search import poll_json

MANIFEST_NAME = "archicord.json"
MANIFEST_FORMAT = "archicord"
MANIFEST_VERSION = 1

# DiscordChatExporter ChannelKind names (DiscordChatExporter.Core/Discord/Data/ChannelKind.cs)
CHANNEL_TYPES: dict[int, str] = {
    0: "GuildTextChat",
    1: "DirectTextChat",
    2: "GuildVoiceChat",
    3: "DirectGroupTextChat",
    4: "GuildCategory",
    5: "GuildNews",
    10: "GuildNewsThread",
    11: "GuildPublicThread",
    12: "GuildPrivateThread",
    13: "GuildStageVoice",
    14: "GuildDirectory",
    15: "GuildForum",
    16: "GuildMedia",
}

# DiscordChatExporter MessageKind names (DiscordChatExporter.Core/Discord/Data/MessageKind.cs)
MESSAGE_TYPES: dict[int, str] = {
    0: "Default",
    1: "RecipientAdd",
    2: "RecipientRemove",
    3: "Call",
    4: "ChannelNameChange",
    5: "ChannelIconChange",
    6: "ChannelPinnedMessage",
    7: "GuildMemberJoin",
    18: "ThreadCreated",
    19: "Reply",
    21: "ThreadStarterMessage",
    46: "PollResult",
}

# Explicit extensions for common Discord MIME types (avoids platform quirks like .jpe)
MIME_EXTENSIONS: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/flac": ".flac",
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/json": ".json",
    "text/plain": ".txt",
}

_BLOB_ARCNAME_RE = re.compile(r"^blobs/([0-9a-f]{2})/([0-9a-f]{2})/([0-9a-f]{64})$")
_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
_UNSAFE_PATH_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MENTION_RE = re.compile(r"<@!?(\d+)>")
_INLINE_EMOJI_RE = re.compile(r"<(a?):([^:\s>]+):(\d+)>")
_STREAM_CHUNK = 1 << 20  # 1 MiB
_MESSAGE_BATCH = 1000
STICKER_FORMATS = {1: "Png", 2: "Apng", 3: "Lottie", 4: "Gif"}


def _col(row: sqlite3.Row, name: str):
    """A column a later schema added: missing in an older archive."""
    return row[name] if name in row.keys() else None


def _merge_galleries(embeds: list[dict]) -> list[dict]:
    """Like dce: a twitter post with several pictures arrives as one embed per picture
    sharing the url; fold them into the first one's images."""
    out: list[dict] = []
    for e in embeds:
        prev = out[-1] if out else None
        if prev is not None and e.get("url") and e.get("url") == prev.get("url") and e.get("image") \
                and not e.get("title") and not e.get("description"):
            prev["_images"].append(e["image"])
        else:
            out.append({**e, "_images": [e["image"]] if e.get("image") else []})
    return out


def _collect_keep_users(conn: sqlite3.Connection, guild_id: int, is_dm: bool) -> set[int]:
    keep: set[int] = set()
    for sql in (
        "select distinct author_id from messages",
        "select distinct user_id from members",
        "select distinct user_id from nick_history",
        "select owner_id from guilds where owner_id is not null",
    ):
        for (uid,) in conn.execute(sql):
            keep.add(int(uid))
    if is_dm:
        # DM container guild id is the account owner's user id.
        keep.add(int(guild_id))
    for (raw,) in conn.execute("select recipients from channels where recipients is not null"):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(items, list):
            for item in items:
                try:
                    keep.add(int(item))
                except (TypeError, ValueError):
                    pass
    return keep


def _prune_snapshot_db(snap_path: Path, guild_id: int) -> tuple[dict, list[str], int]:
    """Strip everything outside guild_id plus all secrets/config, then vacuum."""
    conn = sqlite3.connect(snap_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("pragma foreign_keys = on")
        guild = conn.execute("select id, name, is_dm from guilds where id = ?", (guild_id,)).fetchone()
        if guild is None:
            raise ValueError(f"guild {guild_id} not found")
        schema_version = conn.execute("pragma user_version").fetchone()[0]

        with conn:
            # Remove all tokens, account mappings, instance settings, and mirror webhook secrets.
            conn.execute("delete from settings")
            conn.execute("delete from account_channels")
            conn.execute("delete from account_guilds")
            conn.execute("delete from accounts")
            conn.execute("delete from mirror_map")
            conn.execute("delete from mirrors")

            # Cascades remove other guilds' channels, roles, members, nick_history,
            # messages, message_versions, attachments, reactions, and FTS entries.
            conn.execute("delete from guilds where id != ?", (guild_id,))
            conn.execute("delete from sync_state where channel_id not in (select id from channels)")

            keep_users = _collect_keep_users(conn, guild_id, bool(guild["is_dm"]))
            conn.execute("create temp table _keep_users (id integer primary key)")
            conn.executemany(
                "insert or ignore into _keep_users (id) values (?)",
                [(uid,) for uid in keep_users],
            )
            conn.execute("delete from avatar_history where user_id not in (select id from _keep_users)")
            conn.execute("delete from users where id not in (select id from _keep_users)")
            conn.execute("drop table _keep_users")

            ref_union = " union ".join(
                f"select {col} from {table} where {col} is not null"
                for table, col in blobs_mod.REFERENCES
            )
            conn.execute(f"delete from blobs where sha256 not in ({ref_union})")

            if conn.execute(
                "select 1 from sqlite_master where type = 'table' and name = 'sqlite_sequence'"
            ).fetchone():
                conn.execute("delete from sqlite_sequence")

        # fts5 keeps deleted rows' tokens until segments merge: without a rebuild the copy
        # still carries the search index of every other server (most of the file)
        with conn:
            conn.execute("insert into messages_fts (messages_fts) values ('rebuild')")
        # Rollback journal mode ensures the exported DB opens on read-only mounts without -shm.
        conn.execute("pragma journal_mode = delete")
        # Reclaim freed pages so deleted tokens and other guilds' rows do not linger in the file.
        conn.execute("vacuum")

        counts = {
            "channels": conn.execute("select count(*) from channels").fetchone()[0],
            "roles": conn.execute("select count(*) from roles").fetchone()[0],
            "members": conn.execute("select count(*) from members").fetchone()[0],
            "users": conn.execute("select count(*) from users").fetchone()[0],
            "messages": conn.execute("select count(*) from messages").fetchone()[0],
            "message_versions": conn.execute("select count(*) from message_versions").fetchone()[0],
            "attachments": conn.execute("select count(*) from attachments").fetchone()[0],
            "reactions": conn.execute("select count(*) from reactions").fetchone()[0],
            "blobs": conn.execute("select count(*) from blobs").fetchone()[0],
        }
        shas = [row[0] for row in conn.execute("select sha256 from blobs order by sha256")]
        meta = {
            "guild": {"id": str(guild["id"]), "name": guild["name"]},
            "counts": counts,
        }
        return meta, shas, schema_version
    finally:
        conn.close()


def snapshot(data_dir: Path, guild_id: int, out_path: Path) -> Path:
    """Write a portable .zip snapshot containing a single guild and its referenced blobs."""
    data_dir = Path(data_dir)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Verify the guild exists and copy the live DB quickly via VACUUM INTO so writers are not stalled.
    with tempfile.TemporaryDirectory(prefix="archicord-snap-") as tmp_dir:
        tmp_db = Path(tmp_dir) / db.DB_NAME
        src = db.connect(data_dir, readonly=True)
        try:
            exists = src.execute("select 1 from guilds where id = ?", (guild_id,)).fetchone()
            if exists is None:
                raise ValueError(f"guild {guild_id} not found")
            src.execute("vacuum into ?", (str(tmp_db),))
        finally:
            src.close()

        meta, shas, schema_version = _prune_snapshot_db(tmp_db, guild_id)
        manifest = {
            "format": MANIFEST_FORMAT,
            "version": MANIFEST_VERSION,
            "schema_version": schema_version,
            "guild": meta["guild"],
            "exported_at": db.now(),
            "counts": meta["counts"],
        }

        blob_store = blobs_mod.BlobStore(data_dir)
        fd, tmp_zip_name = tempfile.mkstemp(dir=out_path.parent, suffix=".tmp")
        os.close(fd)
        tmp_zip = Path(tmp_zip_name)
        try:
            with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as zf:
                zf.writestr(
                    MANIFEST_NAME,
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                    compress_type=zipfile.ZIP_DEFLATED,
                )
                # ZipFile.write streams from disk rather than buffering the file in memory.
                zf.write(tmp_db, arcname=db.DB_NAME, compress_type=zipfile.ZIP_DEFLATED)
                for sha in shas:
                    blob_path = blob_store.path(sha)
                    if blob_path.is_file():
                        arcname = f"blobs/{sha[:2]}/{sha[2:4]}/{sha}"
                        zf.write(blob_path, arcname=arcname, compress_type=zipfile.ZIP_STORED)
            os.replace(tmp_zip, out_path)
        except BaseException:
            tmp_zip.unlink(missing_ok=True)
            raise

    return out_path


def _validate_snapshot_member(name: str) -> bool:
    if name in (MANIFEST_NAME, db.DB_NAME):
        return True
    m = _BLOB_ARCNAME_RE.match(name)
    if not m:
        return False
    p1, p2, digest = m.groups()
    return digest.startswith(p1 + p2)


def import_snapshot(zip_path: Path, data_dir: Path) -> dict:
    """Extract a snapshot .zip into an empty data directory for read-only serving.

    Refuses to write into a non-empty directory. Merging a snapshot into an
    existing archicord instance is out of scope. Returns the manifest counts.
    """
    zip_path = Path(zip_path)
    data_dir = Path(data_dir)

    if data_dir.exists():
        if not data_dir.is_dir():
            raise ValueError(f"target path is not a directory: {data_dir}")
        if any(data_dir.iterdir()):
            raise ValueError(f"target directory is not empty: {data_dir}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        names = {info.filename for info in infos if not info.is_dir()}
        if MANIFEST_NAME not in names or db.DB_NAME not in names:
            raise ValueError("invalid snapshot: missing manifest or database")

        try:
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("invalid snapshot manifest json") from exc

        if not isinstance(manifest, dict):
            raise ValueError("invalid snapshot manifest: expected object")
        if manifest.get("format") != MANIFEST_FORMAT:
            raise ValueError(f"unsupported snapshot format: {manifest.get('format')!r}")
        if manifest.get("version") != MANIFEST_VERSION:
            raise ValueError(f"unsupported snapshot version: {manifest.get('version')!r}")

        schema_version = manifest.get("schema_version")
        if not isinstance(schema_version, int) or schema_version < 1 or schema_version > db.SCHEMA_VERSION:
            raise ValueError(
                f"unsupported schema version {schema_version!r} (max {db.SCHEMA_VERSION})"
            )

        counts = manifest.get("counts")
        if not isinstance(counts, dict):
            raise ValueError("invalid snapshot manifest: missing counts")

        # Validate every member before writing anything to disk (prevents path traversal).
        for info in infos:
            if info.is_dir():
                continue
            if not _validate_snapshot_member(info.filename):
                raise ValueError(f"unexpected entry in snapshot: {info.filename!r}")

        data_dir.mkdir(parents=True, exist_ok=True)
        for info in infos:
            if info.is_dir():
                continue
            dest = data_dir / info.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, _STREAM_CHUNK)

    return dict(counts)


def _safe_name(name: str, max_len: int = 100) -> str:
    cleaned = _UNSAFE_PATH_CHARS_RE.sub("_", name or "").strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return "unknown"
    return cleaned[:max_len].rstrip(" .") or "unknown"


def _hex_color(color: int | None) -> str | None:
    if not color:
        return None
    return f"#{int(color) & 0xFFFFFF:06x}"


def _sniff_extension(path: Path) -> str | None:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"%PDF-"):
        return ".pdf"
    if head.startswith(b"PK\x03\x04"):
        return ".zip"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return ".mp4"
    return None


def _pick_extension(content_type: str | None, filename: str | None, blob_path: Path) -> str:
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime and mime != "application/octet-stream":
            if mime in MIME_EXTENSIONS:
                return MIME_EXTENSIONS[mime]
            guessed = mimetypes.guess_extension(mime)
            if guessed and _SAFE_EXT_RE.match(guessed.lower()):
                return guessed.lower()
    if filename:
        suffix = Path(filename).suffix.lower()
        if _SAFE_EXT_RE.match(suffix):
            return suffix
    sniffed = _sniff_extension(blob_path)
    if sniffed:
        return sniffed
    return ".bin"


def _parse_reaction_emoji(raw: str) -> dict:
    # ingest.py stores unicode emoji verbatim, or "name:id" for custom emoji.
    if ":" in raw:
        left, right = raw.rsplit(":", 1)
        if right.isdigit():
            animated = False
            name = left
            if left.startswith("a:") and len(left) > 2:
                animated = True
                name = left[2:]
            return {
                "id": right,
                "name": name,
                "code": name,
                "isAnimated": animated,
                "imageUrl": None,
            }
    # DCE serializes null Snowflake? via .ToString(), which yields "".
    return {
        "id": "",
        "name": raw,
        "code": raw,
        "isAnimated": False,
        "imageUrl": None,
    }


def _extract_inline_emojis(content: str) -> list[dict]:
    seen: set[str] = set()
    result: list[dict] = []
    for animated, name, emoji_id in _INLINE_EMOJI_RE.findall(content):
        if name in seen:
            continue
        seen.add(name)
        result.append({
            "id": emoji_id,
            "name": name,
            "code": name,
            "isAnimated": bool(animated),
            "imageUrl": None,
        })
    return result


class _DceExporter:
    def __init__(self, conn: sqlite3.Connection, blob_store: blobs_mod.BlobStore,
                 guild: sqlite3.Row, guild_dir: Path):
        self.conn = conn
        self.blob_store = blob_store
        self.guild = guild
        self.guild_dir = guild_dir
        self.media_dir = guild_dir / "media"

        self.channels: dict[int, sqlite3.Row] = {
            r["id"]: r
            for r in conn.execute(
                "select id, parent_id, name, type, topic, icon_sha256 "
                "from channels where guild_id = ? order by position, id",
                (guild["id"],),
            )
        }
        self.roles: dict[int, sqlite3.Row] = {
            r["id"]: r
            for r in conn.execute(
                "select id, name, color, position from roles where guild_id = ?",
                (guild["id"],),
            )
        }
        self.members: dict[int, sqlite3.Row] = {
            r["user_id"]: r
            for r in conn.execute(
                "select user_id, nick, roles from members where guild_id = ?",
                (guild["id"],),
            )
        }
        self._users: dict[int, sqlite3.Row | None] = {}
        self._formatted_users: dict[tuple[int, bool], dict] = {}
        self._blob_meta: dict[str, tuple[int | None, str | None]] = {}
        self._media_urls: dict[str, str | None] = {}
        self.has_media = conn.execute("pragma user_version").fetchone()[0] >= 2  # message_media exists

    def _get_blob_meta(self, sha256: str) -> tuple[int | None, str | None]:
        if sha256 not in self._blob_meta:
            row = self.conn.execute(
                "select size, content_type from blobs where sha256 = ?", (sha256,)
            ).fetchone()
            self._blob_meta[sha256] = (row["size"], row["content_type"]) if row else (None, None)
        return self._blob_meta[sha256]

    def export_media(self, sha256: str | None, filename: str | None = None) -> str | None:
        if not sha256:
            return None
        if sha256 in self._media_urls:
            return self._media_urls[sha256]

        src = self.blob_store.path(sha256)
        if not src.is_file():
            self._media_urls[sha256] = None
            return None

        _, content_type = self._get_blob_meta(sha256)
        ext = _pick_extension(content_type, filename, src)
        rel = f"media/{sha256}{ext}"
        dst = self.guild_dir / rel
        self.media_dir.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            try:
                os.link(src, dst)
            except OSError:
                with open(src, "rb") as s, open(dst, "wb") as d:
                    shutil.copyfileobj(s, d, _STREAM_CHUNK)
        self._media_urls[sha256] = rel
        return rel

    def _get_user_row(self, user_id: int) -> sqlite3.Row | None:
        if user_id not in self._users:
            self._users[user_id] = self.conn.execute(
                "select * from users where id = ?",
                (user_id,),
            ).fetchone()
        return self._users[user_id]

    def format_user(self, user_id: int, is_webhook: bool = False) -> dict:
        key = (user_id, is_webhook)
        if key in self._formatted_users:
            return self._formatted_users[key]

        user = self._get_user_row(user_id)
        member = self.members.get(user_id)

        role_rows: list[sqlite3.Row] = []
        if member is not None:
            try:
                role_ids = json.loads(member["roles"] or "[]")
            except json.JSONDecodeError:
                role_ids = []
            for rid in role_ids:
                try:
                    role = self.roles.get(int(rid))
                except (TypeError, ValueError):
                    role = None
                if role is not None:
                    role_rows.append(role)
            role_rows.sort(key=lambda r: r["position"], reverse=True)

        roles_json = [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "color": _hex_color(r["color"]),
                "position": r["position"],
            }
            for r in role_rows
        ]
        user_color = next((r["color"] for r in roles_json if r["color"] is not None), None)

        name = user["username"] if user is not None else "unknown"
        nickname = (
            (member["nick"] if member is not None else None)
            or (user["global_name"] if user is not None else None)
            or name
        )
        avatar_url = self.export_media(user["avatar_sha256"]) if user is not None else None

        obj = {
            "id": str(user_id),
            "name": name,
            "discriminator": f"{int(d):04d}" if (d := _col(user, "discriminator") if user else None)
                             and d.isdigit() else "0000",  # "0" since discord's new usernames
            "nickname": nickname,
            "color": user_color,
            "isBot": bool(user["bot"]) if user is not None else is_webhook,
            "roles": roles_json,
            "avatarUrl": avatar_url,
        }
        self._formatted_users[key] = obj
        return obj

    def _format_mentions(self, content: str) -> list[dict]:
        seen: set[int] = set()
        result: list[dict] = []
        for match in _MENTION_RE.findall(content):
            uid = int(match)
            if uid in seen:
                continue
            seen.add(uid)
            if self._get_user_row(uid) is not None or uid in self.members:
                result.append(self.format_user(uid))
        return result

    def _file_url(self, url: str | None, files: dict[str, str]) -> str | None:
        """A picture the archive stored is exported next to the json; otherwise its address."""
        if not url:
            return None
        return self.export_media(files.get(url)) or url

    def _with_emoji_images(self, emojis: list[dict], files: dict[str, str]) -> list[dict]:
        for e in emojis:
            if e["id"]:
                e["imageUrl"] = self._file_url(emoji_url(e["id"], e["isAnimated"]), files)
        return emojis

    def _embed(self, e: dict, files: dict[str, str]) -> dict:
        """Discord's embed json -> dce's shape (JsonMessageWriter.WriteEmbedAsync)."""
        def picture(o: dict | None) -> dict | None:
            if not o or not (o.get("url") or o.get("proxy_url")):
                return None
            stored = files.get(o.get("url")) or files.get(o.get("proxy_url"))
            return {"url": self.export_media(stored) or o.get("proxy_url") or o.get("url"),
                    "canonicalUrl": o.get("url"), "width": o.get("width"), "height": o.get("height")}

        out: dict = {"title": e.get("title"), "url": e.get("url"), "timestamp": e.get("timestamp"),
                     "description": e.get("description")}
        if e.get("color") is not None:
            out["color"] = f"#{int(e['color']) & 0xFFFFFF:06x}"
        if author := e.get("author"):
            out["author"] = {"name": author.get("name"), "url": author.get("url")}
            if author.get("icon_url"):
                out["author"]["iconUrl"] = author.get("proxy_icon_url") or author["icon_url"]
                out["author"]["iconCanonicalUrl"] = author["icon_url"]
        for key in ("thumbnail", "image", "video"):
            if pic := picture(e.get(key)):
                out[key] = pic
        if footer := e.get("footer"):
            out["footer"] = {"text": footer.get("text")}
            if footer.get("icon_url"):
                out["footer"]["iconUrl"] = footer.get("proxy_icon_url") or footer["icon_url"]
                out["footer"]["iconCanonicalUrl"] = footer["icon_url"]
        out["images"] = [pic for i in e.get("_images") or [] if (pic := picture(i))]
        out["fields"] = [{"name": f.get("name") or "", "value": f.get("value") or "", "isInline": bool(f.get("inline"))}
                         for f in e.get("fields") or []]
        out["inlineEmojis"] = self._with_emoji_images(_extract_inline_emojis(e.get("description") or ""), files)
        return out

    def _stickers(self, stickers: list[dict], files: dict[str, str]) -> list[dict]:
        return [{"id": str(st["id"]), "name": st.get("name") or "", "format": STICKER_FORMATS.get(st.get("format_type"), "Unknown"),
                 "sourceUrl": self._file_url(sticker_url(st), files) or f"{CDN}/stickers/{st['id']}.json"}
                for st in stickers]

    def _export_channel(self, ch: sqlite3.Row, guild_obj: dict, exported_at: str) -> None:
        parent = self.channels.get(ch["parent_id"]) if ch["parent_id"] is not None else None
        channel_obj: dict = {
            "id": str(ch["id"]),
            "type": CHANNEL_TYPES.get(ch["type"], str(ch["type"])),
            "categoryId": str(ch["parent_id"]) if ch["parent_id"] is not None else None,
            "category": parent["name"] if parent is not None else None,
            "name": ch["name"],
            "topic": ch["topic"],
        }
        if ch["icon_sha256"]:
            icon_url = self.export_media(ch["icon_sha256"])
            if icon_url:
                channel_obj["iconUrl"] = icon_url

        out_file = self.guild_dir / f"{_safe_name(ch['name'])} [{ch['id']}].json"
        header = {
            "guild": guild_obj,
            "channel": channel_obj,
            "dateRange": {"after": None, "before": None},
            "exportedAt": exported_at,
        }
        header_text = json.dumps(header, ensure_ascii=False, indent=2)

        with open(out_file, "w", encoding="utf-8") as f:
            f.write(header_text[:-2])
            f.write(',\n  "messages": [')

            count = 0
            last_id = -1
            while True:
                batch = self.conn.execute(
                    "select * from messages where channel_id = ? and id > ? order by id asc limit ?",
                    (ch["id"], last_id, _MESSAGE_BATCH),
                ).fetchall()
                if not batch:
                    break
                last_id = batch[-1]["id"]
                msg_ids = [m["id"] for m in batch]
                placeholders = ",".join("?" * len(msg_ids))

                atts_by_msg: dict[int, list[sqlite3.Row]] = {}
                for att in self.conn.execute(
                    f"select id, message_id, filename, size, url, sha256 "
                    f"from attachments where message_id in ({placeholders}) order by id asc",
                    msg_ids,
                ):
                    atts_by_msg.setdefault(att["message_id"], []).append(att)

                reacts_by_msg: dict[int, list[sqlite3.Row]] = {}
                for react in self.conn.execute(
                    f"select message_id, emoji, count "
                    f"from reactions where message_id in ({placeholders}) order by rowid asc",
                    msg_ids,
                ):
                    reacts_by_msg.setdefault(react["message_id"], []).append(react)

                # stored emoji, sticker and embed pictures of these messages: url -> blob
                files_by_msg: dict[int, dict[str, str]] = {}
                if self.has_media:
                    for fm in self.conn.execute(
                        f"select message_id, url, sha256 from message_media "
                        f"where message_id in ({placeholders}) and sha256 is not null",
                        msg_ids,
                    ):
                        files_by_msg.setdefault(fm["message_id"], {})[fm["url"]] = fm["sha256"]

                reply_ids = sorted({m["reply_to"] for m in batch if m["reply_to"] is not None})
                reply_channels: dict[int, int] = {}
                if reply_ids:
                    r_placeholders = ",".join("?" * len(reply_ids))
                    for rid, rcid in self.conn.execute(
                        f"select id, channel_id from messages where id in ({r_placeholders})",
                        reply_ids,
                    ):
                        reply_channels[rid] = rcid

                for m in batch:
                    content = m["content"] or ""
                    files = files_by_msg.get(m["id"], {})
                    forwarded = json.loads(_col(m, "forwarded") or "null")
                    forwarded_ids = set(forwarded.get("attachment_ids") or []) if forwarded else set()
                    attachments_json = []
                    forwarded_attachments = []
                    for att in atts_by_msg.get(m["id"], ()):
                        media_url = self.export_media(att["sha256"], att["filename"])
                        size = att["size"]
                        if size is None and att["sha256"]:
                            size, _ = self._get_blob_meta(att["sha256"])
                        # a forward's files are stored with the forward; dce lists them under it
                        (forwarded_attachments if str(att["id"]) in forwarded_ids else attachments_json).append({
                            "id": str(att["id"]),
                            "url": media_url if media_url is not None else (att["url"] or ""),
                            "fileName": att["filename"],
                            "fileSizeBytes": int(size) if size is not None else 0,
                        })

                    reactions_json = [
                        {
                            "emoji": self._with_emoji_images([_parse_reaction_emoji(r["emoji"])], files)[0],
                            "count": r["count"],
                            "users": [],
                        }
                        for r in reacts_by_msg.get(m["id"], ())
                    ]

                    msg_obj: dict = {
                        "id": str(m["id"]),
                        "type": MESSAGE_TYPES.get(m["type"], str(m["type"])),
                        "timestamp": m["created_at"],
                        "timestampEdited": m["edited_at"],
                        "callEndedTimestamp": _col(m, "call_ended_at"),
                        "isPinned": bool(m["pinned"]),
                        "content": content,
                        "author": self.format_user(m["author_id"], is_webhook=m["webhook_id"] is not None),
                        "attachments": attachments_json,
                        "embeds": [self._embed(e, files) for e in _merge_galleries(json.loads(_col(m, "embeds") or "[]"))],
                        "stickers": self._stickers(json.loads(_col(m, "stickers") or "[]"), files),
                        "reactions": reactions_json,
                        "mentions": self._format_mentions(content),
                    }
                    if m["reply_to"] is not None:
                        ref_channel_id = reply_channels.get(m["reply_to"], m["channel_id"])
                        msg_obj["reference"] = {
                            "type": "Forward" if forwarded else "Default",
                            "messageId": str(m["reply_to"]),
                            "channelId": str(ref_channel_id),
                            "guildId": None if self.guild["is_dm"] else str(self.guild["id"]),
                        }
                    if forwarded:
                        msg_obj["forwardedMessage"] = {
                            "timestamp": forwarded.get("timestamp"),
                            "timestampEdited": forwarded.get("edited_timestamp"),
                            "content": forwarded.get("content") or "",
                            "attachments": forwarded_attachments,
                            "embeds": [self._embed(e, files) for e in _merge_galleries(forwarded.get("embeds") or [])],
                            "stickers": self._stickers(forwarded.get("stickers") or [], files),
                        }
                    if interaction := json.loads(_col(m, "interaction") or "null"):
                        msg_obj["interaction"] = {"id": interaction.get("id") or "", "name": interaction.get("name") or "",
                                                  "user": self.format_user(int(interaction["user_id"]))}
                    msg_obj["inlineEmojis"] = self._with_emoji_images(_extract_inline_emojis(content), files)
                    # archicord additions dce does not write: votes of a poll, deleted messages
                    if poll := json.loads(_col(m, "poll") or "null"):
                        msg_obj["poll"] = poll_json(poll)
                    if m["deleted_at"] is not None:
                        msg_obj["isDeleted"] = True

                    if count > 0:
                        f.write(",")
                    f.write("\n")
                    dumped = json.dumps(msg_obj, ensure_ascii=False, indent=2)
                    f.write("\n".join("    " + line for line in dumped.splitlines()))
                    count += 1

            if count > 0:
                f.write("\n  ")
            f.write(f'],\n  "messageCount": {count}\n}}\n')

    def run(self) -> None:
        channel_ids_with_messages = [
            row[0]
            for row in self.conn.execute(
                "select c.id from channels c "
                "where c.guild_id = ? and exists (select 1 from messages m where m.channel_id = c.id) "
                "order by c.position, c.id",
                (self.guild["id"],),
            )
        ]
        if not channel_ids_with_messages:
            return

        exported_at = db.now()
        guild_obj = {
            "id": str(self.guild["id"]),
            "name": self.guild["name"],
            "iconUrl": self.export_media(self.guild["icon_sha256"]),
        }
        for cid in channel_ids_with_messages:
            self._export_channel(self.channels[cid], guild_obj, exported_at)


def _zip_dce_dir(guild_dir: Path, zip_path: Path) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=zip_path.parent, suffix=".tmp")
    os.close(fd)
    tmp_zip = Path(tmp_name)
    root_name = guild_dir.name
    try:
        with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as zf:
            for path in sorted(guild_dir.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(guild_dir)
                arcname = f"{root_name}/{rel.as_posix()}"
                compress = zipfile.ZIP_STORED if rel.parts[0] == "media" else zipfile.ZIP_DEFLATED
                zf.write(path, arcname=arcname, compress_type=compress)
        os.replace(tmp_zip, zip_path)
    except BaseException:
        tmp_zip.unlink(missing_ok=True)
        raise
    return zip_path


def export_dce(data_dir: Path, guild_id: int, out_dir: Path, zip: bool = False) -> Path:
    """Export one guild as DiscordChatExporter-compatible JSON plus deduplicated media.

    Writes one JSON file per channel or thread that has messages into
    `<out_dir>/<guild-name> - <guild-id>/`, with media files hardlinked (or copied)
    into `media/<sha256>.<ext>` and referenced via relative URLs.
    When `zip=True`, packages that folder into `<out_dir>/<guild-name> - <guild-id>.zip`
    (ZIP_STORED for media, ZIP_DEFLATED for JSON) and returns the zip path.
    """
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)

    conn = db.connect(data_dir, readonly=True)
    try:
        guild = conn.execute(
            "select id, name, icon_sha256, is_dm from guilds where id = ?",
            (guild_id,),
        ).fetchone()
        if guild is None:
            raise ValueError(f"guild {guild_id} not found")

        folder_name = f"{_safe_name(guild['name'])} - {guild['id']}"
        blob_store = blobs_mod.BlobStore(data_dir)

        if zip:
            out_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".archicord-dce-", dir=out_dir) as tmp_dir:
                staging_dir = Path(tmp_dir) / folder_name
                staging_dir.mkdir(parents=True, exist_ok=True)
                _DceExporter(conn, blob_store, guild, staging_dir).run()
                return _zip_dce_dir(staging_dir, out_dir / f"{folder_name}.zip")

        guild_dir = out_dir / folder_name
        guild_dir.mkdir(parents=True, exist_ok=True)
        _DceExporter(conn, blob_store, guild, guild_dir).run()
        return guild_dir
    finally:
        conn.close()
