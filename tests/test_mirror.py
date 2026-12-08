import asyncio
import json

import pytest

from archicord import db
from archicord.mirror import Bridge

SRC, DEST, HOOK = 111, 222, 999
Bridge.post_delay = 0


def msg(i, content=None, **kw):
    return {"id": str(1000 + i), "channel_id": str(SRC), "content": content or f"m{i}",
            "author": {"id": "5", "username": "mira", "global_name": "Mira", "avatar": None},
            "attachments": [], **kw}


class Reader:
    kind = "user"

    def __init__(self, msgs):
        self.msgs = msgs

    async def messages(self, channel_id, before=None, after=None, limit=100):
        ms = sorted(self.msgs, key=lambda m: int(m["id"]))
        if before:
            ms = [m for m in ms if int(m["id"]) < before]
        if after:
            ms = [m for m in ms if int(m["id"]) > after][:limit]
        else:
            ms = ms[-limit:]
        return list(reversed(ms))


class Resp:
    def __init__(self, status=200, body=None):
        self.status, self.body = status, body or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self):
        return self.body

    async def text(self):
        return json.dumps(self.body)

    async def read(self):
        return b"file"


class Session:
    def __init__(self):
        self.posts, self.patches, self.deletes = [], [], []
        self.status = 200

    def post(self, url, data=None):
        payload = next(f[2] for f in data._fields if f[0]["name"] == "payload_json")
        self.posts.append(json.loads(payload))
        return Resp(self.status, {"id": str(5000 + len(self.posts))})

    def patch(self, url, json=None):
        self.patches.append((url, json))
        return Resp()

    def delete(self, url):
        self.deletes.append(url)
        return Resp(204)

    def get(self, url):
        return Resp()


@pytest.fixture
def env(tmp_path):
    conn = db.connect(tmp_path)
    with conn:
        conn.execute("insert into mirrors (source_channel_id, dest_channel_id, webhook_id, webhook_token, created_at, "
                     "cursor_id) values (?, ?, ?, 'tok', 'now', 1000)", (SRC, DEST, HOOK))
    return conn


def test_copies_new_messages_in_order_and_skips_own_webhook(env):
    reader = Reader([msg(0), msg(1), msg(2, webhook_id=str(HOOK)),
                     msg(3, referenced_message=msg(1))])
    session = Session()
    bridge = Bridge(env, session, bot=None, readers=lambda: [reader])
    asyncio.run(bridge.run_once())
    assert [p["content"] for p in session.posts] == ["m1", "> **Mira**: m1\nm3"]
    assert session.posts[0]["username"] == "Mira"
    assert session.posts[0]["allowed_mentions"] == {"parse": []}
    assert env.execute("select cursor_id from mirrors").fetchone()[0] == 1003
    asyncio.run(bridge.run_once())  # nothing new: nothing posted again
    assert len(session.posts) == 2


def test_edits_and_deletions_follow(env):
    reader = Reader([msg(0), msg(1), msg(2)])
    session = Session()
    bridge = Bridge(env, session, bot=None, readers=lambda: [reader])
    asyncio.run(bridge.run_once())
    reader.msgs[1] = msg(1, "m1 edited", edited_timestamp="2026-12-01T10:00:00+00:00")
    del reader.msgs[2]
    asyncio.run(bridge.run_once())
    assert session.patches[0][1] == {"content": "m1 edited"}
    assert len(session.deletes) == 1
    assert env.execute("select count(*) from mirror_map").fetchone()[0] == 1


def test_deleted_webhook_drops_mirror(env):
    reader = Reader([msg(0), msg(1)])
    session = Session()
    session.status = 404
    bridge = Bridge(env, session, bot=None, readers=lambda: [reader])
    asyncio.run(bridge.run_once())
    assert env.execute("select count(*) from mirrors").fetchone()[0] == 0


def run_command(env, user_id, name="list"):
    sent = []

    class Bot:
        async def request(self, method, path, route=None, json=None, **kw):
            sent.append(json)

    bridge = Bridge(env, Session(), Bot(), readers=lambda: [])
    asyncio.run(bridge.on_interaction({"id": "1", "token": "t", "application_id": "3", "guild_id": "9", "data": {
        "name": "mirror", "options": [{"type": 1, "name": name, "options": [
            {"name": "source", "value": str(SRC)}, {"name": "dest", "value": str(DEST)}]}]},
        "member": {"permissions": str(1 << 3), "user": {"id": user_id}}}))
    assert sent[0] == {"type": 5, "data": {"flags": 64}}  # deferred, only the caller sees it
    return sent[-1]["content"]


def test_commands_need_an_instance_admin(env, monkeypatch):
    monkeypatch.delenv("ARCHICORD_ADMINS", raising=False)
    # a server administrator is not enough, and with no admins nobody can
    assert "no archicord admins" in run_command(env, "5", "set")
    db.set_setting(env, "admin_user_ids", "7,8")
    for name in ("set", "remove", "list"):
        assert "only archicord admins" in run_command(env, "5", name)
    assert "only archicord admins" not in run_command(env, "8")
    monkeypatch.setenv("ARCHICORD_ADMINS", "5")
    assert "only archicord admins" not in run_command(env, "5")


def test_backfill_copies_earlier_messages_once(env):
    reader = Reader([msg(i) for i in range(10)])
    session = Session()

    class Bot:
        async def request(self, method, path, route=None, json=None, **kw):
            return {"id": "1", "token": "x"}

    bridge = Bridge(env, session, Bot(), readers=lambda: [reader])
    env.execute("update mirrors set cursor_id = 1009")  # mirror made when m9 was the newest
    asyncio.run(bridge.run_once())
    assert session.posts == []
    text = asyncio.run(bridge.add(SRC, DEST, 5, backfill=3))
    assert "the 3 before" in text
    asyncio.run(bridge.run_once())
    assert [p["content"] for p in session.posts] == ["m7", "m8", "m9"]
    # same webhook kept, so earlier copies stay editable
    assert env.execute("select webhook_id from mirrors").fetchone()[0] == HOOK
    asyncio.run(bridge.add(SRC, DEST, 5, backfill=5))  # overlaps: m7..m9 are not posted again
    asyncio.run(bridge.run_once())
    assert [p["content"] for p in session.posts][3:] == ["m5", "m6"]


def test_skipped_file_note_keeps_content_under_2000(env):
    from archicord.mirror import WEBHOOK_FILE_LIMIT
    big = {"filename": "huge.zip", "size": WEBHOOK_FILE_LIMIT + 1, "url": "https://x"}
    reader = Reader([msg(0), msg(1, "a" * 1995, attachments=[big])])
    session = Session()
    asyncio.run(Bridge(env, session, bot=None, readers=lambda: [reader]).run_once())
    content = session.posts[0]["content"]
    assert len(content) <= 2000 and content.endswith("[huge.zip: too large to mirror]")


def test_failed_delete_is_retried_next_round(env):
    reader = Reader([msg(0), msg(1)])
    session = Session()
    bridge = Bridge(env, session, bot=None, readers=lambda: [reader])
    asyncio.run(bridge.run_once())
    del reader.msgs[1]
    session.delete = lambda url: Resp(429)
    asyncio.run(bridge.run_once())
    assert env.execute("select count(*) from mirror_map").fetchone()[0] == 1  # still mapped


def test_describe_lists_mirrors_of_this_server(env):
    from archicord import ingest
    with env:
        ingest.save_guild(env, {"id": "10", "name": "G", "owner_id": "1"})
        ingest.save_channel(env, {"id": "333", "guild_id": "10", "name": "d", "type": ingest.TEXT})
        env.execute("insert into mirrors (source_channel_id, dest_channel_id, created_at) values (444, 333, 'now')")
    bridge = Bridge(env, Session(), bot=None, readers=lambda: [])
    assert bridge.describe(10) == f"<#{SRC}> -> <#{DEST}>\n<#444> -> <#333>"  # DEST is not archived: listed
    assert bridge.describe(99) == f"<#{SRC}> -> <#{DEST}>"


def test_mirror_sub_commands(env, monkeypatch):
    monkeypatch.setenv("ARCHICORD_ADMINS", "5")
    assert run_command(env, "5", "list") == f"<#{SRC}> -> <#{DEST}>"
    assert run_command(env, "5", "remove") == "mirror removed"
    assert run_command(env, "5", "list") == "no mirrors"


def test_new_mirror_copies_from_now_without_reading(env):
    from archicord.mirror import snowflake_now

    class Bot:
        async def request(self, method, path, route=None, json=None, **kw):
            return {"id": "77", "token": "x"}

    env.execute("delete from mirrors")
    reader = Reader([msg(0)])  # older than the mirror: not copied
    session = Session()
    bridge = Bridge(env, session, Bot(), readers=lambda: [])  # set needs no reader: it may only run later
    assert "appear within a minute" in asyncio.run(bridge.add(SRC, DEST, 5))
    later = snowflake_now() + (1000 << 22)  # a second after the mirror was made
    reader.msgs.append(msg(0, "new", id=str(later)))
    bridge.readers = lambda: [reader]
    asyncio.run(bridge.run_once())
    assert [p["content"] for p in session.posts] == ["new"]
