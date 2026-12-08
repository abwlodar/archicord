"""Optional daily report posted by the bot: growth since the last report and
compared with the period before. Off until settings.report_channel_id is set;
the last two reports are kept in settings so restarts never double-post."""

import json
import sqlite3
from datetime import datetime, timezone

from . import db

INTERVAL_H = 24


def totals(conn: sqlite3.Connection) -> dict:
    return {
        "at": db.now(),
        "messages": conn.execute("select count(*) from messages").fetchone()[0],
        "files": conn.execute("select count(*) from attachments where status = 'done'").fetchone()[0],
        "bytes": conn.execute("select coalesce(sum(size), 0) from blobs").fetchone()[0],  # on disk, deduplicated
    }


def size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n} B"


def compare(now: int, prev: int | None) -> str:
    if prev is None:
        return ""
    change = f", {(now - prev) * 100 / prev:+.0f}%" if prev else ""
    return f" (previous period: +{prev:,}{change})"


def due(conn: sqlite3.Connection, early_h: float = 0) -> bool:
    if not db.get_setting(conn, "report_channel_id"):
        return False
    last = json.loads(db.get_setting(conn, "report_last", "null") or "null")
    if last is None:
        return True
    hours = float(db.get_setting(conn, "report_interval_h", str(INTERVAL_H)) or INTERVAL_H)
    elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(last["at"].replace("Z", "+00:00"))
    return elapsed.total_seconds() >= (hours - early_h) * 3600


def build(conn: sqlite3.Connection) -> tuple[dict, dict]:
    """Returns (embed, the new totals to remember once it was sent)."""
    now = totals(conn)
    last = json.loads(db.get_setting(conn, "report_last", "null") or "null")
    before = json.loads(db.get_setting(conn, "report_before", "null") or "null")
    if last is None:
        return {"title": "Archive report", "color": 0x5865F2, "description": "First report, totals only.",
                "fields": [{"name": "Messages", "value": f"{now['messages']:,}", "inline": True},
                           {"name": "Files", "value": f"{now['files']:,} ({size(now['bytes'])})", "inline": True}]}, now
    since = int(datetime.fromisoformat(last["at"].replace("Z", "+00:00")).timestamp())
    d_msg, d_files, d_bytes = (now[k] - last[k] for k in ("messages", "files", "bytes"))
    p_msg, p_files = ((last[k] - before[k]) if before else None for k in ("messages", "files"))
    return {"title": "Archive report", "color": 0x5865F2, "description": f"Since <t:{since}:f> (<t:{since}:R>)",
            "fields": [
                {"name": "Messages", "value": f"**+{d_msg:,}**{compare(d_msg, p_msg)}\ntotal {now['messages']:,}"},
                {"name": "Files", "value": f"**+{d_files:,}**{compare(d_files, p_files)}\ntotal {now['files']:,}"},
                {"name": "Disk", "value": f"**+{size(d_bytes)}**\ntotal {size(now['bytes'])}"},
            ]}, now


def remember(conn: sqlite3.Connection, now: dict) -> None:
    last = db.get_setting(conn, "report_last")
    if last:
        db.set_setting(conn, "report_before", last)
    db.set_setting(conn, "report_last", json.dumps(now))


async def post_if_due(conn: sqlite3.Connection, bot, early_h: float = 0) -> bool:
    if not due(conn, early_h):
        return False
    embed, now = build(conn)
    channel = int(db.get_setting(conn, "report_channel_id"))
    await bot.request("POST", f"/channels/{channel}/messages", route="/channels/messages", json={"embeds": [embed]})
    remember(conn, now)
    return True
