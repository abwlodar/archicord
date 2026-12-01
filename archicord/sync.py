"""Archive what an account can see: discovery, history backfill, threads, members.

Works with any api object exposing the methods of rest.BotApi (raw json in,
raw json out), so the same code serves bot tokens and user accounts.

Per channel, sync_state holds the stored range [oldest_id, newest_id]. A run
first catches up forward from newest_id, then (until `complete`) walks back
from oldest_id. Progress is committed after every page, so an interrupted run
resumes exactly where it stopped.
"""

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator, Callable

from . import ingest, store
from .blobs import BlobStore, TooLarge
from datetime import datetime, timedelta, timezone

from .db import iso, now
from .rest import DiscordError, Forbidden, NotFound

log = logging.getLogger(__name__)
PAGE = 100

# fetch(url) -> async iterator of bytes
Fetch = Callable[[str], AsyncIterator[bytes]]


class Syncer:
    def __init__(self, conn: sqlite3.Connection, blobs: BlobStore, api, account_id: int, fetch: Fetch,
                 max_file_size: int = 100 * 1024 * 1024, delay: float = 0.0, concurrency: int = 4,
                 recheck_pages: int = 1,
                 on_progress: Callable[[str], None] | None = None):
        self.conn = conn
        self.blobs = blobs
        self.api = api
        self.account_id = account_id
        self.fetch = fetch
        self.max_file_size = max_file_size
        self.delay = delay
        self.sem = asyncio.Semaphore(concurrency)
        # pages of the newest messages re-read on every pass: edits (and in live
        # mode nothing else) are only noticed by reading a message again
        self.recheck_pages = recheck_pages
        self.on_progress = on_progress or (lambda text: None)

    # ------------------------------------------------------------ discovery

    async def discover(self) -> None:
        """Record every server, channel and dm this account can see (not archived yet)."""
        acc = self.account_id
        seen = []
        for g in await self.api.guilds():
            gid = int(g["id"])
            seen.append(gid)
            try:
                channels = await self.api.channels(gid)
            except (Forbidden, NotFound):
                channels = []
            categories = {c["id"]: c["name"] for c in channels if c["type"] == ingest.CATEGORY}
            with self.conn:
                self.conn.execute(
                    """insert into account_guilds (account_id, guild_id, name, icon_url, member_count)
                       values (?, ?, ?, ?, ?)
                       on conflict (account_id, guild_id) do update set name = excluded.name,
                           icon_url = excluded.icon_url, member_count = excluded.member_count""",
                    (acc, gid, g["name"], ingest.icon_url(g), g.get("approximate_member_count") or 0))
                keep = []
                for c in channels:
                    if c["type"] not in ingest.MESSAGEABLE | ingest.THREAD_ONLY:
                        continue
                    keep.append(int(c["id"]))
                    self._account_channel(gid, c, categories.get(c.get("parent_id")))
                self._forget_channels(gid, keep)

        dms = await self.api.private_channels()
        if dms or self.api.kind == "user":
            me = await self.api.me()
            dm_gid = int(me["id"])
            seen.append(dm_gid)
            with self.conn:
                self.conn.execute(
                    """insert into account_guilds (account_id, guild_id, name, member_count, is_dm)
                       values (?, ?, 'Direct Messages', ?, 1)
                       on conflict (account_id, guild_id) do update set member_count = excluded.member_count""",
                    (acc, dm_gid, len(dms)))
                for i, c in enumerate(sorted(dms, key=lambda c: int(c.get("last_message_id") or 0), reverse=True)):
                    self._account_channel(dm_gid, {**c, "position": i}, "Group DMs" if c["type"] == ingest.GROUP_DM
                                          else None)
                self._forget_channels(dm_gid, [int(c["id"]) for c in dms])

        with self.conn:
            marks = ",".join("?" * len(seen)) or "null"
            self.conn.execute(f"delete from account_guilds where account_id = ? and guild_id not in ({marks})",
                              (acc, *seen))

    def _account_channel(self, gid: int, c: dict, category: str | None) -> None:
        name = c.get("name")
        icon = None
        if c["type"] in (ingest.DM, ingest.GROUP_DM):
            people = c.get("recipients") or []
            name = name or ", ".join(p.get("global_name") or p["username"] for p in people)
            icon = ingest.avatar_url(people[0]) if c["type"] == ingest.DM and people else None
        self.conn.execute(
            """insert into account_channels (account_id, channel_id, guild_id, name, category, icon_url, position)
               values (?, ?, ?, ?, ?, ?, ?)
               on conflict (account_id, channel_id) do update set name = excluded.name,
                   category = excluded.category, icon_url = excluded.icon_url, position = excluded.position""",
            (self.account_id, int(c["id"]), gid, name or "unknown", category, icon, c.get("position") or 0))

    def _forget_channels(self, gid: int, keep: list[int]) -> None:
        marks = ",".join("?" * len(keep)) or "null"
        self.conn.execute(f"delete from account_channels where account_id = ? and guild_id = ? "
                          f"and channel_id not in ({marks})", (self.account_id, gid, *keep))

    # ------------------------------------------------------------ one pass

    def selection(self) -> list[sqlite3.Row]:
        """Selected channels in order: starred first, then dms, then server/channel order."""
        return self.conn.execute(
            """select c.channel_id, c.guild_id, g.is_dm from account_channels c
               join account_guilds g on g.account_id = c.account_id and g.guild_id = c.guild_id
               where c.account_id = ? and g.messages = 1 and c.enabled = 1
               order by c.priority desc, g.is_dm desc, g.name, c.position""", (self.account_id,)).fetchall()

    async def run_once(self) -> None:
        """Structure of selected servers, then every selected channel and its threads."""
        rows = self.selection()
        guilds = {(r["guild_id"], r["is_dm"]) for r in rows}
        for gid, is_dm in guilds:
            try:
                await self.sync_structure(gid, bool(is_dm))
            except (Forbidden, NotFound) as e:  # left the server or lost access: skip it
                log.warning("structure of %s: %s", gid, e)
        for r in rows:
            channel = self.conn.execute("select type from channels where id = ?", (r["channel_id"],)).fetchone()
            if channel is None:
                continue
            if channel["type"] in ingest.MESSAGEABLE:
                await self.sync_channel(r["channel_id"], r["guild_id"])
            if channel["type"] in ingest.THREAD_PARENTS:
                for thread_id in await self.sync_threads(r["channel_id"], r["guild_id"]):
                    await self.sync_channel(thread_id, r["guild_id"])
                if channel["type"] in ingest.THREAD_ONLY:
                    self._sum_up_threads(r["channel_id"])
        await self.download_pending()

    async def sync_structure(self, gid: int, is_dm: bool) -> None:
        downloads = []
        if is_dm:
            me = await self.api.me()
            with self.conn:
                ingest.save_guild(self.conn, {"id": gid, "name": "Direct Messages", "owner_id": me["id"]}, True)
                for c in await self.api.private_channels():
                    for person in c.get("recipients") or []:
                        downloads += ingest.save_user(self.conn, person)
                    ingest.save_channel(self.conn, c, gid)
        else:
            g = await self.api.guild(gid)
            channels = await self.api.channels(gid)
            with self.conn:
                downloads += ingest.save_guild(self.conn, g)
                for r in g.get("roles") or []:
                    ingest.save_role(self.conn, gid, r)
                for c in sorted(channels, key=lambda c: c["type"] != ingest.CATEGORY):
                    ingest.save_channel(self.conn, c)
        await self.download(downloads)

    async def sync_threads(self, channel_id: int, gid: int) -> list[int]:
        """Active and archived threads (and forum posts) of a channel; returns their ids."""
        found: dict[int, dict] = {}
        try:
            if hasattr(self.api, "active_threads"):
                for t in await self.api.active_threads(gid):
                    if int(t.get("parent_id") or 0) == channel_id:
                        found[int(t["id"])] = t
        except DiscordError:
            pass
        for private in (False, True):
            before = None
            while True:
                try:
                    page = await self.api.archived_threads(channel_id, private, before)
                except DiscordError:  # no access, or a channel type without threads
                    break
                threads = page.get("threads") or []
                for t in threads:
                    found[int(t["id"])] = t
                if not page.get("has_more") or not threads:
                    break
                before = threads[-1]["thread_metadata"]["archive_timestamp"]
        with self.conn:
            for t in found.values():
                ingest.save_channel(self.conn, t)
        return sorted(found)

    async def sync_channel(self, channel_id: int, gid: int) -> int:
        """Catch up and backfill one channel. Returns how many messages were stored."""
        row = self.conn.execute("select * from sync_state where channel_id = ?", (channel_id,)).fetchone()
        oldest, newest, complete = (row["oldest_id"], row["newest_id"], row["complete"]) if row else (None, None, 0)
        gid_for_members = None if self._is_dm_guild(gid) else gid
        name = self.conn.execute("select name from channels where id = ?", (channel_id,)).fetchone()
        label = f"#{name[0] if name else channel_id}"
        total = 0
        try:
            # 0. re-read the newest messages: a changed text is an edit, a stored
            #    message in the re-read id range that discord no longer returns
            #    was deleted. older deletions are not noticed (no api for them)
            before = None
            for _ in range(self.recheck_pages if row and newest else 0):
                page = await self.api.messages(channel_id, before=before)
                if not page:
                    break
                known = [m for m in page if int(m["id"]) <= newest]
                await self._store(known, gid_for_members)
                low = min(int(m["id"]) for m in page)
                high = before - 1 if before else newest
                self._mark_missing(channel_id, low, high, {int(m["id"]) for m in page})
                before = low
            # 1. forward: everything newer than what is stored (or the newest page)
            while True:
                page = await self.api.messages(channel_id, after=newest) if newest else \
                    await self.api.messages(channel_id)
                if not page:
                    break
                ids = [int(m["id"]) for m in page]
                await self._store(page, gid_for_members)
                total += len(page)
                newest = max(ids + ([newest] if newest else []))
                oldest = min(ids + ([oldest] if oldest else []))
                self._save_state(channel_id, oldest, newest, complete)
                if len(page) < PAGE or not row:
                    break  # first run: the backfill below takes over from here
                await asyncio.sleep(self.delay)
            # 2. backward: older history until the start of the channel
            while not complete and oldest:
                page = await self.api.messages(channel_id, before=oldest)
                if page:
                    await self._store(page, gid_for_members)
                    total += len(page)
                    oldest = min(int(m["id"]) for m in page)
                complete = int(len(page) < PAGE)
                self._save_state(channel_id, oldest, newest, complete)
                self.on_progress(f"{label}: {total:,} messages, at {ingest.snowflake_time(oldest)[:10]}")
                await asyncio.sleep(self.delay)
            if not oldest:
                complete = 1  # empty channel
                self._save_state(channel_id, oldest, newest, complete)
        except Forbidden:
            self._save_state(channel_id, oldest, newest, complete, "missing access")
        except DiscordError as e:
            self._save_state(channel_id, oldest, newest, complete, str(e)[:500])
            log.warning("%s failed: %s", label, e)
        return total

    def _mark_missing(self, channel_id: int, low: int, high: int, present: set[int]) -> None:
        with self.conn:
            for (mid,) in self.conn.execute(
                    "select id from messages where channel_id = ? and id between ? and ? and deleted_at is null",
                    (channel_id, low, high)).fetchall():
                if mid not in present:
                    store.mark_deleted(self.conn, mid)

    def _is_dm_guild(self, gid: int) -> bool:
        row = self.conn.execute("select is_dm from guilds where id = ?", (gid,)).fetchone()
        return bool(row and row[0])

    def _sum_up_threads(self, channel_id: int) -> None:
        """A forum or media channel has no messages of its own: its state is that of its posts."""
        oldest, newest, complete, error = self.conn.execute(
            """select min(s.oldest_id), max(s.newest_id), coalesce(min(coalesce(s.complete, 0)), 1), max(s.error)
               from channels t left join sync_state s on s.channel_id = t.id where t.parent_id = ?""",
            (channel_id,)).fetchone()
        self._save_state(channel_id, oldest, newest, complete, error)

    def _save_state(self, channel_id, oldest, newest, complete, error=None) -> None:
        with self.conn:
            self.conn.execute(
                """insert into sync_state (channel_id, oldest_id, newest_id, complete, error, updated_at)
                   values (?, ?, ?, ?, ?, ?)
                   on conflict (channel_id) do update set oldest_id = excluded.oldest_id,
                       newest_id = excluded.newest_id, complete = excluded.complete, error = excluded.error,
                       updated_at = excluded.updated_at""",
                (channel_id, oldest, newest, complete, error, now()))

    async def _store(self, page: list[dict], gid: int | None) -> None:
        # files right away: attachment links are signed and expire in about a day
        downloads = ingest.save_messages(self.conn, page, gid)
        if page and not self._files_wanted(int(page[0]["channel_id"])):
            for d in downloads:
                if d.kind == "attachment":
                    ingest.store_download(self.conn, d, None, ingest.FILES_OFF)
            downloads = [d for d in downloads if d.kind != "attachment"]
        await self.download(downloads)

    def _files_wanted(self, channel_id: int) -> bool:
        """Attachments are fetched unless switched off for the server (or the dms) or the channel
        (or dm); a thread follows its parent channel."""
        threads = ",".join(str(t) for t in ingest.THREADS)
        row = self.conn.execute(
            f"""select ac.attachments and ag.attachments from channels c
                join account_channels ac on ac.account_id = ?
                    and ac.channel_id = case when c.type in ({threads}) then c.parent_id else c.id end
                join account_guilds ag on ag.account_id = ac.account_id and ag.guild_id = ac.guild_id
                where c.id = ?""", (self.account_id, channel_id)).fetchone()
        return row is None or bool(row[0])

    # ------------------------------------------------------------ members

    async def sync_members(self, gid: int) -> int:
        """Bot tokens list members over rest (needs the server members intent)."""
        count, after = 0, None
        while True:
            try:
                page = await self.api.members(gid, after)
            except (Forbidden, NotFound, NotImplementedError):
                break
            if not page:
                break
            downloads = []
            with self.conn:
                for m in page:
                    downloads += ingest.save_member(self.conn, gid, m)
            await self.download(downloads)
            count += len(page)
            after = max(int(m["user"]["id"]) for m in page)
            if len(page) < 1000:
                break
        return count

    # ------------------------------------------------------------ profiles

    async def sync_profiles(self, limit: int = 20, delay: float = 3.0, max_age_days: int = 7) -> int:
        """Bio and nitro (and since when) of people this user account shares a
        selected server or a dm with. Slow on purpose: profile lookups are the
        kind of request that gets accounts flagged. Bots cannot read profiles."""
        if self.api.kind != "user":
            return 0
        me = self.conn.execute("select user_id from accounts where id = ?", (self.account_id,)).fetchone()
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
        rows = self.conn.execute(
            """select u.id from users u
               where u.bot = 0 and u.id is not ? and (u.profile_fetched_at is null or u.profile_fetched_at < ?)
                 and (exists (select 1 from members m join account_guilds g on g.guild_id = m.guild_id
                              where m.user_id = u.id and g.account_id = ? and (g.members = 1 or g.messages = 1))
                      or exists (select 1 from messages m join channels c on c.id = m.channel_id
                                 join account_guilds g on g.guild_id = c.guild_id
                                 where m.author_id = u.id and g.account_id = ? and g.messages = 1)
                      or exists (select 1 from channels c join account_guilds g on g.guild_id = c.guild_id
                                 where g.account_id = ? and g.is_dm = 1
                                   and c.recipients like '%"' || u.id || '"%'))
               order by u.profile_fetched_at nulls first limit ?""",
            (me[0] if me else None, iso(cutoff), self.account_id, self.account_id, self.account_id, limit)).fetchall()
        done = 0
        for (uid,) in rows:
            try:
                profile = await self.api.profile(uid)
                with self.conn:
                    ingest.save_profile(self.conn, uid, profile or {})
            except (Forbidden, NotFound):
                with self.conn:  # no shared server any more: do not ask again for a while
                    self.conn.execute("update users set profile_fetched_at = ? where id = ?", (now(), uid))
            done += 1
            await asyncio.sleep(delay)
        return done

    # ------------------------------------------------------------ files

    async def download(self, downloads: list[ingest.Download]) -> None:
        unique = {(d.kind, d.key): d for d in downloads}.values()  # one avatar per user per page
        await asyncio.gather(*(self._download_one(d) for d in unique))

    async def _download_one(self, d: ingest.Download) -> None:
        if d.size and d.size > self.max_file_size:
            ingest.store_download(self.conn, d, None, f"skipped: larger than {self.max_file_size} bytes")
            return
        async with self.sem:
            try:
                sha = await self.blobs.put_stream(self.conn, self.fetch(d.url), d.content_type, self.max_file_size)
                ingest.store_download(self.conn, d, sha)
            except TooLarge as e:
                ingest.store_download(self.conn, d, None, f"skipped: {e}")
            except (DiscordError, OSError, asyncio.TimeoutError) as e:
                ingest.store_download(self.conn, d, None, str(e)[:500])

    async def download_pending(self) -> None:
        """Retry attachments that failed or were left pending (e.g. the run was interrupted).
        Old links may have expired; those stay failed."""
        rows = self.conn.execute("select id, url, content_type, size from attachments "
                                 "where status = 'pending' and url is not null limit 500").fetchall()
        await self.download([ingest.Download(r["url"], "attachment", r["id"], r["content_type"], r["size"])
                             for r in rows])
        # 429 (rate limited) is worth another try, a dead link is not
        media = self.conn.execute("select distinct url from message_media where sha256 is null "
                                  "and (error is null or error like '429%') limit 500").fetchall()
        await self.download([ingest.Download(r["url"], "media", r["url"]) for r in media])
