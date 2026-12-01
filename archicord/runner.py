"""Runs every account in the database, plus channel mirrors.

The admin panel only writes rows (accounts, selections, settings); this loop
notices them within a few seconds. Each account syncs on its own interval
(bot 5 min, user 15 min by default); clearing accounts.last_sync_at asks for
an immediate pass.
"""

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from . import db, ingest, report
from .blobs import BlobStore
from .mirror import Bridge, gateway
from .rest import BotApi, DiscordError, http_chunks
from .sync import Syncer

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_MIN = {"bot": 5, "user": 15}
TICK = 10


def setting(conn: sqlite3.Connection, key: str, default: float) -> float:
    value = db.get_setting(conn, key)
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


class Runner:
    def __init__(self, data_dir: Path):
        self.conn = db.connect(data_dir)
        self.blobs = BlobStore(data_dir)
        self.session: aiohttp.ClientSession | None = None
        self.workers: dict[int, tuple[str, asyncio.Task]] = {}
        self.apis: dict[int, object] = {}  # account id -> live api, for mirrors

    async def run(self) -> None:
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600))
        mirror_task = None
        try:
            while True:
                self.reconcile()
                if mirror_task is None or mirror_task.done():
                    mirror_task = asyncio.create_task(self.mirrors())
                await asyncio.sleep(TICK)
        finally:
            for _, task in self.workers.values():
                task.cancel()
            await self.session.close()

    def reconcile(self) -> None:
        rows = {r["id"]: r for r in self.conn.execute("select id, kind, token from accounts")}
        for account_id, row in rows.items():
            current = self.workers.get(account_id)
            if current is None or current[0] != row["token"]:
                if current:
                    current[1].cancel()
                self.workers[account_id] = (row["token"],
                                            asyncio.create_task(self.account(account_id, row["kind"], row["token"])))
        for account_id in [a for a in self.workers if a not in rows]:
            self.workers.pop(account_id)[1].cancel()
            self.apis.pop(account_id, None)

    def status(self, account_id: int, state: str, activity: str | None = None, error: str | None = None) -> None:
        with self.conn:
            self.conn.execute("update accounts set state = ?, activity = ?, error = ?, updated_at = ? where id = ?",
                              (state, activity, error, db.now(), account_id))

    def due(self, account_id: int, kind: str) -> bool:
        row = self.conn.execute("select sync_interval_min, last_sync_at from accounts where id = ?",
                                (account_id,)).fetchone()
        if row is None or row["last_sync_at"] is None:
            return True
        interval = row["sync_interval_min"] or DEFAULT_INTERVAL_MIN[kind]
        last = datetime.fromisoformat(row["last_sync_at"].replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - last >= timedelta(minutes=interval)

    async def account(self, account_id: int, kind: str, token: str) -> None:
        api = None
        try:
            self.status(account_id, "connecting")
            if kind == "bot":
                api = BotApi(token, self.session)
            else:
                from .userapi import UserApi
                api = await UserApi.start(token)
            me = await api.me()
            syncer = self.syncer(api, account_id)
            with self.conn:
                downloads = ingest.save_user(self.conn, me)
                self.conn.execute("update accounts set user_id = ?, name = ? where id = ?",
                                  (int(me["id"]), me.get("global_name") or me["username"], account_id))
            await syncer.download(downloads)
            with self.conn:
                self.conn.execute("update accounts set avatar_sha256 = (select avatar_sha256 from users where id = ?) "
                                  "where id = ?", (int(me["id"]), account_id))
            self.apis[account_id] = api
            self.status(account_id, "idle")
            while True:
                if self.due(account_id, kind):
                    await self.sync_pass(account_id, api)
                await asyncio.sleep(TICK)
        except asyncio.CancelledError:
            raise
        except DiscordError as e:
            # 401: token rejected (logged out, changed password). stays until the token changes
            self.status(account_id, "error", error="token rejected" if e.status == 401 else str(e)[:500])
        except Exception as e:
            log.exception("account %s stopped", account_id)
            self.status(account_id, "error", error=str(e)[:500] or type(e).__name__)
        finally:
            self.apis.pop(account_id, None)
            if api is not None and hasattr(api, "close"):
                await api.close()

    def syncer(self, api, account_id: int) -> Syncer:
        def progress(text: str) -> None:
            self.status(account_id, "syncing", text)
        return Syncer(self.conn, self.blobs, api, account_id,
                      lambda url: http_chunks(self.session, url),
                      max_file_size=int(setting(self.conn, "max_file_size", 100 * 1024 * 1024)),
                      recheck_pages=int(setting(self.conn, "recheck_pages", 1)),
                      # no fixed delay between pages, like DiscordChatExporter: both clients
                      # wait whenever discord's rate limit headers say so
                      delay=setting(self.conn, "request_delay_s", 0),
                      on_progress=progress)

    async def sync_pass(self, account_id: int, api) -> None:
        syncer = self.syncer(api, account_id)
        self.status(account_id, "syncing", "looking for servers and channels")
        try:
            await syncer.discover()
            await syncer.run_once()
            for (gid,) in self.conn.execute("select guild_id from account_guilds where account_id = ? and members = 1 "
                                            "and is_dm = 0", (account_id,)).fetchall():
                self.status(account_id, "syncing", "collecting members")
                await syncer.sync_structure(gid, False)
                await syncer.sync_members(gid)
            await syncer.sync_profiles(limit=20, delay=setting(self.conn, "profile_delay_s", 3))
            with self.conn:
                self.conn.execute("update accounts set last_sync_at = ? where id = ?", (db.now(), account_id))
            self.status(account_id, "idle")
        except DiscordError as e:
            if e.status == 401:
                raise
            # transient: try again next interval
            with self.conn:
                self.conn.execute("update accounts set last_sync_at = ? where id = ?", (db.now(), account_id))
            self.status(account_id, "error", error=str(e)[:500])

    async def mirrors(self) -> None:
        """Mirrors and the daily report need a bot to post; any account may read a source."""
        bot = next((self.apis[a] for a in self.apis if getattr(self.apis[a], "kind", None) == "bot"), None)
        if bot is None:
            await asyncio.sleep(TICK)
            return
        bridge = Bridge(self.conn, self.session, bot, lambda: [bot] + [a for a in self.apis.values() if a is not bot])
        commands = asyncio.create_task(gateway(bot, self.session, bridge.on_interaction))
        try:
            try:
                await bridge.register_commands()
            except (DiscordError, aiohttp.ClientError, asyncio.TimeoutError) as e:  # e.g. invited without the applications.commands scope
                log.warning("cannot register slash commands: %s", e)
            while bot in self.apis.values():
                await bridge.run_once()
                try:
                    await report.post_if_due(self.conn, bot)
                except (DiscordError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                    log.warning("report not posted: %s", e)
                await asyncio.sleep(setting(self.conn, "mirror_interval_s", 60))
        finally:
            commands.cancel()
