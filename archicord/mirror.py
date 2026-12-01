"""/mirror <source> <dest>: copy a channel into another one, like a matrix bridge.

Messages from the source show up in the destination through a webhook with the
author's name and avatar. Any account in the instance that can read the source
is used to read it (polling every mirror_interval_s); the bot posts. Edits and
deletions in the source are carried over within the re-read window (newest page).

The bot receives slash commands over a minimal gateway connection: no intents,
nothing but INTERACTION_CREATE, reconnect from scratch on any error.
"""

import asyncio
import json
import logging
import sqlite3

import os
import re

import aiohttp

from . import ingest
from .db import get_setting, now
from .rest import API, BotApi, DiscordError

log = logging.getLogger(__name__)

EPHEMERAL = 64
WEBHOOK_FILE_LIMIT = 10 * 1024 * 1024  # what a webhook may upload without server boosts
MAX_BACKFILL = 1000

COMMANDS = [
    {"name": "mirror", "description": "Copy messages of a channel (from any server archicord can read) into another",
     "options": [{"type": 3, "name": "source", "description": "source channel id", "required": True},
                 {"type": 7, "name": "dest", "description": "destination channel", "required": True},
                 {"type": 4, "name": "backfill", "description": "also copy this many earlier messages",
                  "min_value": 1, "max_value": MAX_BACKFILL}]},
    {"name": "unmirror", "description": "Stop copying a channel",
     "options": [{"type": 3, "name": "source", "description": "source channel id", "required": True},
                 {"type": 7, "name": "dest", "description": "destination channel", "required": True}]},
    {"name": "mirrors", "description": "List channel mirrors posting into this server"},
]


class Bridge:
    # discord lets webhooks post about 30 messages a minute per channel
    post_delay = 2.0

    def __init__(self, conn: sqlite3.Connection, session: aiohttp.ClientSession, bot: BotApi,
                 readers: callable):
        """readers() -> list of apis (bot and user accounts) to try for reading a source."""
        self.conn = conn
        self.session = session
        self.bot = bot
        self.readers = readers

    # ------------------------------------------------------------ commands

    async def register_commands(self) -> None:
        me = await self.bot.me()
        await self.bot.request("PUT", f"/applications/{me['id']}/commands", route="/applications/commands",
                               json=COMMANDS)

    def admins(self) -> set[str]:
        """Who may use the bot's commands: ids from ARCHICORD_ADMINS plus the admin panel
        (settings.admin_user_ids). The only role for now is admin."""
        raw = os.environ.get("ARCHICORD_ADMINS", "") + "," + (get_setting(self.conn, "admin_user_ids") or "")
        return {p for p in re.split(r"[\s,;]+", raw) if p.isdigit()}

    async def on_interaction(self, i: dict) -> None:
        name = (i.get("data") or {}).get("name")
        opts = {o["name"]: o["value"] for o in (i.get("data") or {}).get("options") or []}
        user_id = ((i.get("member") or {}).get("user") or i.get("user") or {}).get("id")
        admins = self.admins()
        if name not in ("mirror", "unmirror", "mirrors"):
            return
        # answer "thinking..." first: discord drops interactions not answered within 3 s,
        # and reading a source for a backfill can take longer
        await self.bot.request("POST", f"/interactions/{i['id']}/{i['token']}/callback",
                               route="/interactions/callback", json={"type": 5, "data": {"flags": EPHEMERAL}})
        try:
            if not admins:
                text = ("no archicord admins are configured: add your discord user id in "
                        "/admin -> settings (or ARCHICORD_ADMINS)")
            elif str(user_id) not in admins:
                text = "only archicord admins can use this"
            elif name == "mirror":
                text = await self.add(int(opts["source"]), int(opts["dest"]), int(user_id),
                                      min(int(opts.get("backfill") or 0), MAX_BACKFILL))
            elif name == "unmirror":
                text = self.remove(int(opts["source"]), int(opts["dest"]))
            else:
                text = self.describe(int(i.get("guild_id") or 0))
        except (ValueError, KeyError):
            text = "source must be a channel id"
        await self.bot.request("PATCH", f"/webhooks/{i['application_id']}/{i['token']}/messages/@original",
                               route="/webhooks/interaction", json={"content": text})

    async def add(self, source: int, dest: int, by: int, backfill: int = 0) -> str:
        """backfill: start that many messages back. on an existing mirror it moves the cursor
        back; messages already copied are skipped."""
        if source == dest:
            return "source and destination are the same channel"
        reader = await self._reader(source)
        if reader is None:
            return f"no account in this archicord can read <#{source}>"
        newest = await reader.messages(source, limit=1)
        cursor = int(newest[0]["id"]) if newest else None
        before = None
        while backfill > 0 and cursor:
            page = await reader.messages(source, before=before, limit=min(backfill, 100))
            if not page:
                break
            backfill -= len(page)
            before = min(int(x["id"]) for x in page)
            cursor = before - 1  # copying starts after the cursor
        old = self.conn.execute("select webhook_id, webhook_token from mirrors where source_channel_id = ? "
                                "and dest_channel_id = ?", (source, dest)).fetchone()
        if old:  # keep the webhook: only it can edit and delete the copies it posted
            hook = {"id": old[0], "token": old[1]}
        else:
            try:
                hook = await self.bot.request("POST", f"/channels/{dest}/webhooks", route="/channels/webhooks",
                                              json={"name": "archicord mirror"})
            except DiscordError:
                return f"i cannot create webhooks in <#{dest}> (needs manage webhooks)"
        with self.conn:
            self.conn.execute(
                """insert into mirrors (source_channel_id, dest_channel_id, webhook_id, webhook_token, created_by,
                                        created_at, cursor_id) values (?, ?, ?, ?, ?, ?, ?)
                   on conflict (source_channel_id, dest_channel_id) do update set webhook_id = excluded.webhook_id,
                       webhook_token = excluded.webhook_token,
                       cursor_id = case when ? then min(excluded.cursor_id, coalesce(mirrors.cursor_id, excluded.cursor_id))
                                   else mirrors.cursor_id end""",
                (source, dest, int(hook["id"]), hook["token"], by, now(), cursor, before is not None))
        extra = " and earlier messages (one every 2 s)" if before else ""
        return f"mirroring <#{source}> into <#{dest}>. new messages{extra} appear within a minute"

    def remove(self, source: int, dest: int) -> str:
        with self.conn:
            cur = self.conn.execute("delete from mirrors where source_channel_id = ? and dest_channel_id = ?",
                                    (source, dest))
        return "mirror removed" if cur.rowcount else "no such mirror"

    def describe(self, guild_id: int) -> str:
        # a destination that is not archived has no known server: list it rather than hide it
        rows = self.conn.execute("select m.source_channel_id, m.dest_channel_id from mirrors m "
                                 "left join channels c on c.id = m.dest_channel_id "
                                 "where c.guild_id = ? or c.id is null order by m.id", (guild_id,)).fetchall()
        text = "\n".join(f"<#{r[0]}> -> <#{r[1]}>" for r in rows) or "no mirrors"
        return text if len(text) <= 2000 else text[:1999] + "…"

    async def _reader(self, channel_id: int):
        for api in self.readers():
            try:
                await api.messages(channel_id, limit=1)
                return api
            except DiscordError:
                continue
        return None

    # ------------------------------------------------------------ copying

    async def run_once(self) -> None:
        for m in self.conn.execute("select * from mirrors").fetchall():
            try:
                await self._copy(m)
            except (DiscordError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.warning("mirror %s -> %s: %s", m["source_channel_id"], m["dest_channel_id"], e)

    async def _copy(self, m: sqlite3.Row) -> None:
        reader = await self._reader(m["source_channel_id"])
        if reader is None:
            return
        cursor = m["cursor_id"]
        copied = 0
        # new messages, oldest first
        while True:
            # no cursor = the source was empty when mirrored: everything is new
            page = await reader.messages(m["source_channel_id"], after=cursor or 1)
            if not page:
                break
            for msg in sorted(page, key=lambda x: int(x["id"])):
                if msg.get("webhook_id") and int(msg["webhook_id"]) == m["webhook_id"]:
                    continue  # our own copy (source == another mirror's dest): never loop
                if not self.conn.execute("select 1 from mirror_map where mirror_id = ? and source_message_id = ?",
                                         (m["id"], int(msg["id"]))).fetchone():  # a backfill re-reads copies
                    if copied:
                        await asyncio.sleep(self.post_delay)
                    await self._post(m, msg)
                    copied += 1
                cursor = int(msg["id"])
                with self.conn:
                    self.conn.execute("update mirrors set cursor_id = ? where id = ?", (cursor, m["id"]))
        if copied:
            log.info("mirror %s -> %s: copied %d", m["source_channel_id"], m["dest_channel_id"], copied)
        # edits and deletions among the newest messages
        page = await reader.messages(m["source_channel_id"])
        if not page:
            return
        current = {int(x["id"]): x for x in page}
        low = min(current)
        for row in self.conn.execute("select * from mirror_map where mirror_id = ? and source_message_id >= ?",
                                     (m["id"], low)).fetchall():
            src = current.get(row["source_message_id"])
            hook = f"{API}/webhooks/{m['webhook_id']}/{m['webhook_token']}/messages/{row['dest_message_id']}"
            if src is None:
                async with self.session.delete(hook) as r:
                    if r.status >= 400 and r.status != 404:
                        continue  # e.g. rate limited: try again next round
                with self.conn:
                    self.conn.execute("delete from mirror_map where mirror_id = ? and source_message_id = ?",
                                      (m["id"], row["source_message_id"]))
            elif src.get("edited_timestamp") and src["edited_timestamp"] != row["edited_at"]:
                async with self.session.patch(hook, json={"content": self._content(src)}) as r:
                    if r.status >= 400:
                        continue
                with self.conn:
                    self.conn.execute("update mirror_map set edited_at = ? where mirror_id = ? and source_message_id = ?",
                                      (src["edited_timestamp"], m["id"], row["source_message_id"]))

    def _content(self, msg: dict, limit: int = 2000) -> str:
        text = msg.get("content") or ""
        ref = msg.get("referenced_message")
        if ref:
            quoted = (ref.get("content") or "").replace("\n", " ")[:100]
            who = ref["author"].get("global_name") or ref["author"]["username"]
            text = f"> **{who}**: {quoted}\n{text}"
        return text[:limit]

    async def _post(self, m: sqlite3.Row, msg: dict) -> None:
        author = msg["author"]
        payload = {"content": self._content(msg), "username": (author.get("global_name") or author["username"])[:80],
                   "avatar_url": ingest.avatar_url(author), "allowed_mentions": {"parse": []}}
        form = aiohttp.FormData()
        skipped = []
        for n, a in enumerate(msg.get("attachments") or []):
            if (a.get("size") or 0) > WEBHOOK_FILE_LIMIT:
                skipped.append(a["filename"])
                continue
            async with self.session.get(a["url"]) as r:  # fresh link: the message was just read
                if r.status == 200:
                    form.add_field(f"files[{n}]", await r.read(), filename=a["filename"],
                                   content_type=a.get("content_type") or "application/octet-stream")
        if skipped:
            # discord rejects content over 2000 chars, and a rejected post would stall the mirror
            note = " ".join(f"[{name}: too large to mirror]" for name in skipped)[:1000]
            payload["content"] = (self._content(msg, 1999 - len(note)) + "\n" + note).strip()
        if not payload["content"].strip() and not msg.get("attachments"):
            return  # nothing to show (e.g. a sticker or embed-only message)
        form.add_field("payload_json", json.dumps(payload), content_type="application/json")
        async with self.session.post(f"{API}/webhooks/{m['webhook_id']}/{m['webhook_token']}?wait=true",
                                     data=form) as r:
            if r.status == 404:  # webhook deleted on discord: drop the mirror
                with self.conn:
                    self.conn.execute("delete from mirrors where id = ?", (m["id"],))
                raise DiscordError(404, "webhook gone, mirror removed")
            if r.status >= 400:
                raise DiscordError(r.status, await r.text())
            sent = await r.json()
        with self.conn:
            self.conn.execute("insert into mirror_map (mirror_id, source_message_id, dest_message_id, edited_at) "
                              "values (?, ?, ?, ?) on conflict do nothing",
                              (m["id"], int(msg["id"]), int(sent["id"]), msg.get("edited_timestamp")))


async def gateway(bot: BotApi, session: aiohttp.ClientSession, on_interaction) -> None:
    """Receive slash commands. Reconnects from scratch on any error (no resume: KISS)."""
    while True:
        try:
            url = (await bot.request("GET", "/gateway/bot"))["url"]
            async with session.ws_connect(f"{url}?v=10&encoding=json") as ws:
                hello = await ws.receive_json()
                interval = hello["d"]["heartbeat_interval"] / 1000
                seq = None

                async def beat():
                    while True:
                        await asyncio.sleep(interval)
                        await ws.send_json({"op": 1, "d": seq})

                heart = asyncio.create_task(beat())
                await ws.send_json({"op": 2, "d": {"token": bot.token, "intents": 0, "properties": {
                    "os": "linux", "browser": "archicord", "device": "archicord"}}})
                try:
                    async for raw in ws:
                        if raw.type != aiohttp.WSMsgType.TEXT:
                            break
                        data = raw.json()
                        seq = data.get("s") or seq
                        if data["op"] == 0 and data["t"] == "INTERACTION_CREATE":
                            asyncio.create_task(on_interaction(data["d"]))
                        elif data["op"] == 1:
                            await ws.send_json({"op": 1, "d": seq})
                        elif data["op"] in (7, 9):  # reconnect requested / invalid session
                            break
                finally:
                    heart.cancel()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("gateway: %s", e)
        await asyncio.sleep(5)
