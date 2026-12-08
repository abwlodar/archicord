import asyncio

import pytest

from archicord import db
from archicord.blobs import BlobStore
from archicord.rest import DiscordError, NotFound
from archicord.sync import Syncer

GUILD, CHANNEL, FORUM = 1000, 2000, 3000


def snowflake(n: int) -> int:
    return (n + 1_000_000) << 22  # increasing ids, valid timestamps


class FakeApi:
    """Mimics discord's pagination: pages of up to 100, newest first."""
    kind = "bot"

    def __init__(self, count: int, fail_after_calls: int | None = None):
        self.store = {CHANNEL: [self.msg(CHANNEL, i) for i in range(count)]}
        self.threads = []
        self.calls = 0
        self.fail_after_calls = fail_after_calls

    @staticmethod
    def msg(channel, i, content=None, attachments=None):
        return {"id": str(snowflake(i + channel)), "channel_id": str(channel),
                "author": {"id": str(10 + i % 3), "username": f"user{i % 3}", "avatar": None},
                "content": content or f"message {i}", "timestamp": None, "attachments": attachments or []}

    async def guilds(self):
        return [{"id": str(GUILD), "name": "demo", "icon": None}]

    async def guild(self, gid):
        return {"id": str(GUILD), "name": "demo", "owner_id": "10", "roles": [{"id": "1", "name": "@everyone"}]}

    async def channels(self, gid):
        return [{"id": str(CHANNEL), "guild_id": str(GUILD), "type": 0, "name": "general"},
                {"id": str(FORUM), "guild_id": str(GUILD), "type": 15, "name": "forum"}]

    async def messages(self, channel_id, before=None, after=None, limit=100):
        self.calls += 1
        if self.fail_after_calls and self.calls > self.fail_after_calls:
            raise DiscordError(500, "boom")
        msgs = sorted(self.store.get(channel_id, []), key=lambda m: int(m["id"]))
        if before:
            msgs = [m for m in msgs if int(m["id"]) < before][-limit:]
        elif after:
            msgs = [m for m in msgs if int(m["id"]) > after][:limit]
        else:
            msgs = msgs[-limit:]
        return list(reversed(msgs))

    async def active_threads(self, gid):
        return self.threads

    async def archived_threads(self, channel_id, private, before=None):
        if channel_id not in (CHANNEL, FORUM):
            raise DiscordError(400, "Cannot execute action on this channel type")
        if private:
            raise NotFound(404, "no")
        return {"threads": [], "has_more": False}

    async def private_channels(self):
        return []

    async def me(self):
        return {"id": "10"}


def files(fail_urls=()):
    async def fetch(url):
        if url in fail_urls:
            raise DiscordError(404, "expired")
        yield f"bytes of {url.split('/')[-1].split('?')[0]}".encode()
    return fetch


@pytest.fixture
def env(tmp_path):
    conn = db.connect(tmp_path)
    with conn:
        conn.execute("insert into accounts (id, kind, token) values (1, 'bot', 't')")
    return conn, BlobStore(tmp_path)


def select_all(conn):
    with conn:
        conn.execute("update account_guilds set messages = 1")


def run(coro):
    return asyncio.run(coro)


def test_discover_and_full_backfill(env):
    conn, blobs = env
    api = FakeApi(250)
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    assert conn.execute("select count(*) from account_channels").fetchone()[0] == 2
    select_all(conn)
    run(s.run_once())
    assert conn.execute("select count(*) from messages").fetchone()[0] == 250
    state = conn.execute("select * from sync_state where channel_id = ?", (CHANNEL,)).fetchone()
    assert state["complete"] == 1
    # authors share default avatars: 3 users, avatars stored once each url
    assert conn.execute("select count(*) from users where avatar_sha256 is not null").fetchone()[0] == 3


def test_resume_after_interruption(env):
    conn, blobs = env
    api = FakeApi(450, fail_after_calls=2)  # dies after two pages
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    assert conn.execute("select count(*) from messages").fetchone()[0] == 200
    assert conn.execute("select complete, error from sync_state").fetchone()[0] == 0
    api.fail_after_calls = None
    api.calls = 0
    run(s.run_once())
    assert conn.execute("select count(*) from messages").fetchone()[0] == 450
    assert api.calls <= 5  # resumed below the oldest stored, did not start over


def test_new_messages_and_edits(env):
    conn, blobs = env
    api = FakeApi(120)
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    api.store[CHANNEL] += [FakeApi.msg(CHANNEL, 120 + i) for i in range(150)]
    run(s.run_once())
    assert conn.execute("select count(*) from messages").fetchone()[0] == 270
    latest = api.store[CHANNEL][-1]
    latest["content"] = "edited text"
    run(s.run_once())  # the newest page is re-read on every pass
    versions = conn.execute("select content from message_versions").fetchall()
    assert [v[0] for v in versions] == ["message 269"]
    assert conn.execute("select content from messages where id = ?", (int(latest["id"]),)).fetchone()[0] == "edited text"


def test_deletion_in_recheck_window(env):
    conn, blobs = env
    api = FakeApi(150)
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    gone_recent = api.store[CHANNEL].pop(-5)   # inside the newest page
    gone_old = api.store[CHANNEL].pop(3)       # far outside the re-read window
    run(s.run_once())
    deleted = {r[0] for r in conn.execute("select id from messages where deleted_at is not null")}
    assert deleted == {int(gone_recent["id"])}
    assert conn.execute("select count(*) from messages").fetchone()[0] == 150  # nothing removed


def test_profiles_for_authors_user_accounts_only(env):
    conn, blobs = env
    api = FakeApi(6)
    api.kind = "user"
    asked = []

    async def profile(uid):
        asked.append(uid)
        return {"user": {"id": str(uid), "bio": f"bio of {uid}"}, "premium_type": 2,
                "premium_since": "2021-06-10T00:00:00+00:00"}
    api.profile = profile
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    assert run(s.sync_profiles(limit=10, delay=0)) == 3
    row = conn.execute("select bio, premium_type, premium_since from users where id = 11").fetchone()
    assert row["bio"] == "bio of 11" and row["premium_type"] == 2 and row["premium_since"].startswith("2021-06-10")
    assert run(s.sync_profiles(limit=10, delay=0)) == 0  # fresh for a week
    api.kind = "bot"
    with conn:
        conn.execute("update users set profile_fetched_at = null")
    assert run(s.sync_profiles(limit=10, delay=0)) == 0  # bots cannot read profiles


def test_threads_are_archived_as_channels(env):
    conn, blobs = env
    api = FakeApi(5)
    thread_id = 3100
    api.threads = [{"id": str(thread_id), "guild_id": str(GUILD), "parent_id": str(FORUM), "type": 11,
                    "name": "a forum post", "thread_metadata": {"archived": False}}]
    api.store[thread_id] = [FakeApi.msg(thread_id, i) for i in range(3)]
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    row = conn.execute("select parent_id, name from channels where id = ?", (thread_id,)).fetchone()
    assert row["parent_id"] == FORUM and row["name"] == "a forum post"
    assert conn.execute("select count(*) from messages where channel_id = ?", (thread_id,)).fetchone()[0] == 3
    # the forum itself shows the state and messages of its posts, not "0 msgs, queued"
    assert conn.execute("select complete from sync_state where channel_id = ?", (FORUM,)).fetchone()[0] == 1
    from pathlib import Path
    from fastapi.testclient import TestClient
    from archicord.web import create_app
    data = Path(conn.execute("pragma database_list").fetchone()[2]).parent
    with TestClient(create_app(data)) as client:
        chans = [c for g in client.get("/api/admin/accounts/1").json()["guilds"] for c in g["channels"]]
    forum = next(c for c in chans if c["channelId"] == str(FORUM))
    assert forum["messageCount"] == 3 and forum["sync"]["complete"] is True


def test_attachments_dedup_and_expired_links(env):
    conn, blobs = env
    api = FakeApi(0)
    same = [{"id": str(500 + i), "filename": "cat.png", "url": f"https://cdn/x/{i}/cat.png?ex=1", "size": 10,
             "content_type": "image/png"} for i in range(3)]
    api.store[CHANNEL] = [FakeApi.msg(CHANNEL, i, attachments=[same[i]]) for i in range(3)]
    expired = {"id": "600", "filename": "old.png", "url": "https://cdn/old.png", "size": 5}
    api.store[CHANNEL].append(FakeApi.msg(CHANNEL, 3, attachments=[expired]))
    # identical bytes behind three different signed urls
    async def fetch(url):
        if "old.png" in url:
            raise DiscordError(404, "expired")
        yield b"same cat picture" if "cat.png" in url else b"avatar"
    s = Syncer(conn, blobs, api, 1, fetch)
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    rows = conn.execute("select status, sha256 from attachments order by id").fetchall()
    assert [r["status"] for r in rows] == ["done", "done", "done", "failed"]
    assert len({r["sha256"] for r in rows[:3]}) == 1
    assert conn.execute("select count(*) from blobs").fetchone()[0] == 2  # the cat + one avatar


def test_oversized_attachment_skipped(env):
    conn, blobs = env
    api = FakeApi(0)
    big = {"id": "700", "filename": "big.mp4", "url": "https://cdn/big.mp4", "size": 10 ** 9}
    api.store[CHANNEL] = [FakeApi.msg(CHANNEL, 0, attachments=[big])]
    s = Syncer(conn, blobs, api, 1, files(), max_file_size=1000)
    run(s.discover())
    select_all(conn)
    run(s.run_once())
    assert conn.execute("select status from attachments").fetchone()[0] == "skipped"


def test_attachments_can_be_left_out_per_channel_and_server(env):
    conn, blobs = env
    api = FakeApi(0)
    thread_id = 2100
    api.threads = [{"id": str(thread_id), "guild_id": str(GUILD), "parent_id": str(CHANNEL), "type": 11,
                    "name": "a thread", "thread_metadata": {"archived": False}}]
    pic = lambda i: {"id": str(800 + i), "filename": f"{i}.png", "url": f"https://cdn/{i}.png", "size": 1}
    api.store[CHANNEL] = [FakeApi.msg(CHANNEL, 0, attachments=[pic(0)])]
    api.store[thread_id] = [FakeApi.msg(thread_id, 0, attachments=[pic(1)])]
    s = Syncer(conn, blobs, api, 1, files())
    run(s.discover())
    select_all(conn)
    with conn:
        conn.execute("update account_channels set attachments = 0 where channel_id = ?", (CHANNEL,))
    run(s.run_once())
    rows = conn.execute("select status, error from attachments order by id").fetchall()
    assert [r["status"] for r in rows] == ["skipped", "skipped"]  # the thread follows its channel
    assert rows[0]["error"].startswith("skipped: attachments are switched off")

    # switched back on: the next pass fetches what it reads again
    with conn:
        conn.execute("update account_channels set attachments = 1")
    run(s.run_once())
    assert conn.execute("select status from attachments where id = 800").fetchone()[0] == "done"

    # the server's switch covers all its channels
    with conn:
        conn.execute("update account_guilds set attachments = 0")
    assert not s._files_wanted(CHANNEL) and not s._files_wanted(thread_id)


def test_sync_command_makes_one_pass_and_returns(tmp_path, monkeypatch):
    from archicord import runner
    api = FakeApi(150)
    api.me = lambda: asyncio.sleep(0, {"id": "10", "username": "archibot"})
    monkeypatch.setattr(runner, "BotApi", lambda token, session: api)
    monkeypatch.setattr(runner, "http_chunks", lambda session, url: files()(url))
    conn = db.connect(tmp_path)
    with conn:
        conn.execute("insert into accounts (id, kind, token) values (1, 'bot', 't')")
    run(runner.Runner(tmp_path).once())  # first run: finds the servers, nothing is selected yet
    select_all(conn)
    run(runner.Runner(tmp_path).once())
    assert conn.execute("select count(*) from messages").fetchone()[0] == 150
    assert conn.execute("select state, name from accounts").fetchone()[:] == ("idle", "archibot")
