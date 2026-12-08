"""Embeds, forwards, stickers, polls, custom emoji, bot commands and thread details."""

import asyncio
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from archicord import db, ingest
from archicord.blobs import BlobStore
from archicord.sync import Syncer
from archicord.web import create_app

GUILD, CHANNEL = "10", "20"
EMBED = {"type": "rich", "title": "Release", "url": "https://example.com", "color": 0x5865F2,
         "description": "notes", "fields": [{"name": "a", "value": "b", "inline": True}],
         "image": {"url": "https://example.com/i.png", "proxy_url": "https://images-ext-1.discordapp.net/i.png"}}


def message(mid, **kw):
    return {"id": str(mid), "channel_id": CHANNEL, "content": "", "timestamp": "2026-01-01T00:00:00Z",
            "author": {"id": "1", "username": "bot", "avatar": None}, **kw}


def setup(tmp_path):
    conn = db.connect(tmp_path)
    with conn:
        ingest.save_guild(conn, {"id": GUILD, "name": "G", "owner_id": "1"})
        ingest.save_channel(conn, {"id": CHANNEL, "guild_id": GUILD, "name": "gen", "type": ingest.TEXT})
    return conn


def save(conn, *messages):
    return ingest.save_messages(conn, list(messages), int(GUILD))


def test_everything_a_message_carries_is_kept_and_served(tmp_path):
    conn = setup(tmp_path)
    downloads = save(
        conn,
        message(100, content="hi <:wave:555> <a:dance:556>", embeds=[EMBED],
                sticker_items=[{"id": "700", "name": "cat", "format_type": 1},
                               {"id": "701", "name": "lottie", "format_type": 3}],
                interaction_metadata={"name": "ping", "user": {"id": "2", "username": "alice", "avatar": None}},
                attachments=[{"id": "900", "filename": "v.ogg", "url": "https://cdn/v.ogg", "size": 3,
                              "content_type": "audio/ogg", "description": "voice note", "duration_secs": 4.5}]),
        message(101, poll={"question": {"text": "lunch?"},
                           "answers": [{"answer_id": 1, "poll_media": {"text": "pizza"}},
                                       {"answer_id": 2, "poll_media": {"text": "sushi", "emoji": {"name": "🍣"}}}],
                           "results": {"is_finalized": True, "answer_counts": [{"id": 2, "count": 3}]}}),
        message(102, message_reference={"type": 1}, message_snapshots=[{"message": {
            "content": "original text", "timestamp": "2025-12-31T10:00:00Z", "embeds": [],
            "attachments": [{"id": "901", "filename": "f.png", "url": "https://cdn/f.png", "size": 1}]}}]),
    )
    kinds = {(d.kind, d.key) for d in downloads}
    assert ("media", "https://cdn.discordapp.com/emojis/555.png") in kinds
    assert ("media", "https://cdn.discordapp.com/emojis/556.gif") in kinds
    assert ("media", "https://media.discordapp.net/stickers/700.png") in kinds
    assert ("media", "https://example.com/i.png") in kinds  # the original: discord's proxy answers 401
    assert ("attachment", 901) in kinds  # the forwarded file is kept with the forward
    assert not any("701" in str(k) for _, k in kinds)  # lottie stickers are not images

    blobs = BlobStore(tmp_path)
    for d in downloads:
        if d.kind == "media" and "emojis/555" in d.url:
            ingest.store_download(conn, d, blobs.put_bytes(conn, b"\x89PNG\r\n\x1a\n", "image/png"))
    conn.close()

    with TestClient(create_app(tmp_path)) as client:
        msgs = {m["id"]: m for m in client.get(f"/api/channels/{CHANNEL}/messages").json()["messages"]}
        first = msgs["100"]
        assert first["embeds"][0]["title"] == "Release" and first["embeds"][0]["color"] == "#5865f2"
        assert first["embeds"][0]["imageUrl"] == "https://images-ext-1.discordapp.net/i.png"  # not stored yet
        assert [s["name"] for s in first["stickers"]] == ["cat", "lottie"]
        assert first["interaction"] == {"name": "ping", "userId": "2", "userName": "alice"}
        assert first["emojis"].keys() == {"555"}
        assert first["attachments"][0]["description"] == "voice note"
        assert first["attachments"][0]["durationSecs"] == 4.5
        poll = msgs["101"]["poll"]
        assert poll["question"] == "lunch?" and poll["total"] == 3 and poll["finalized"]
        assert [a["count"] for a in poll["answers"]] == [0, 3]
        assert msgs["102"]["forwarded"]["content"] == "original text"
        assert [a["filename"] for a in msgs["102"]["attachments"]] == ["f.png"]
        for has, expected in (("embed", "100"), ("sticker", "100"), ("poll", "101"), ("forward", "102")):
            found = client.get("/api/search", params={"q": f"has:{has}"}).json()["messages"]
            assert [m["id"] for m in found] == [expected]


def test_same_emoji_is_fetched_once(tmp_path):
    conn = setup(tmp_path)
    fetched = []

    async def fetch(url):
        fetched.append(url)
        yield b"GIF89a"

    class Api:
        kind = "bot"

    syncer = Syncer(conn, BlobStore(tmp_path), Api(), 1, fetch)
    asyncio.run(syncer.download(save(conn, message(100, content="<:wave:555>"), message(101, content="<:wave:555>"))))
    assert asyncio.run(syncer.download(save(conn, message(102, content="<:wave:555>")))) is None
    assert [u for u in fetched if "emojis" in u] == ["https://cdn.discordapp.com/emojis/555.png"]
    assert conn.execute("select count(*) from message_media where sha256 is not null").fetchone()[0] == 3


def test_forum_tags_and_thread_details(tmp_path):
    conn = setup(tmp_path)
    with conn:
        ingest.save_channel(conn, {"id": "30", "guild_id": GUILD, "name": "help", "type": ingest.FORUM,
                                   "available_tags": [{"id": "1", "name": "solved", "emoji_name": "✅"}]})
        ingest.save_channel(conn, {"id": "31", "guild_id": GUILD, "parent_id": "30", "name": "post",
                                   "type": ingest.PUBLIC_THREAD, "owner_id": "7", "applied_tags": ["1"],
                                   "thread_metadata": {"archived": True, "locked": True}})
    forum, post = conn.execute("select tags, owner_id, locked from channels where id in (30, 31) order by id")
    assert forum["tags"] == '[{"id": "1", "name": "solved", "emoji": "\\u2705"}]'
    assert (post["tags"], post["owner_id"], post["locked"]) == ('["1"]', 7, 1)


def test_schema_1_archive_upgrades_and_still_opens_read_only(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    raw = sqlite3.connect(old / db.DB_NAME)
    raw.executescript(db.MIGRATIONS[0])
    raw.execute("pragma user_version = 1")
    raw.execute("insert into guilds (id, name) values (10, 'G')")
    raw.execute("insert into channels (id, guild_id, name, type) values (20, 10, 'gen', 0)")
    raw.execute("insert into messages (id, channel_id, author_id, content, created_at) values (1, 20, 1, 'x', 'now')")
    raw.commit()
    raw.close()

    with TestClient(create_app(old, readonly=True)) as client:  # read-only: stays schema 1
        msg = client.get("/api/channels/20/messages").json()["messages"][0]
        assert msg["content"] == "x" and msg["embeds"] == [] and msg["poll"] is None

    conn = db.connect(old)  # writable: migrated to the current schema
    assert conn.execute("pragma user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("select embeds from messages").fetchone()[0] is None
    conn.close()
    assert Path(old / db.DB_NAME).is_file()


def test_dce_export_carries_embeds_stickers_forwards_interactions(tmp_path):
    import json
    from archicord import exports
    conn = setup(tmp_path)
    tweet = {"type": "rich", "url": "https://x.com/p/1", "description": "two pics <:wave:555>", "color": 0x1DA1F2,
             "author": {"name": "someone", "icon_url": "https://pbs/a.png"},
             "image": {"url": "https://pbs/1.jpg", "width": 10, "height": 10}}
    downloads = save(
        conn,
        message(100, embeds=[tweet, {"url": "https://x.com/p/1", "image": {"url": "https://pbs/2.jpg"}}],
                author={"id": "1", "username": "bot", "discriminator": "1234", "avatar": None},
                sticker_items=[{"id": "700", "name": "cat", "format_type": 1}],
                interaction_metadata={"id": "42", "name": "ping", "user": {"id": "2", "username": "alice"}},
                call={"ended_timestamp": "2026-01-01T01:00:00Z"},
                poll={"question": {"text": "q?"}, "answers": [{"answer_id": 1, "poll_media": {"text": "a"}}]}),
        message(101, message_reference={"type": 1, "message_id": "50"}, attachments=[
                    {"id": "900", "filename": "own.txt", "url": "https://cdn/own.txt", "size": 1}],
                message_snapshots=[{"message": {"content": "fwd", "timestamp": "2025-12-31T10:00:00Z",
                                                "attachments": [{"id": "901", "filename": "f.png",
                                                                 "url": "https://cdn/f.png", "size": 1}]}}]),
    )
    sticker = next(d for d in downloads if "stickers" in d.url)
    ingest.store_download(conn, sticker, BlobStore(tmp_path).put_bytes(conn, b"\x89PNG\r\n\x1a\n", "image/png"))
    conn.close()

    out = exports.export_dce(tmp_path, int(GUILD), tmp_path / "out")
    doc = json.loads(next(Path(out).glob("gen*.json")).read_text(encoding="utf-8"))
    m1, m2 = doc["messages"]
    assert m1["author"]["discriminator"] == "1234"
    assert m1["callEndedTimestamp"] == "2026-01-01T01:00:00.000Z"
    (embed,) = m1["embeds"]  # the twitter gallery folded into one embed
    assert embed["color"] == "#1da1f2" and embed["author"]["iconCanonicalUrl"] == "https://pbs/a.png"
    assert [i["canonicalUrl"] for i in embed["images"]] == ["https://pbs/1.jpg", "https://pbs/2.jpg"]
    assert embed["inlineEmojis"][0]["imageUrl"] == "https://cdn.discordapp.com/emojis/555.png"
    (st,) = m1["stickers"]
    assert st["format"] == "Png" and st["sourceUrl"].startswith("media/")
    assert m1["interaction"]["id"] == "42" and m1["interaction"]["user"]["name"] == "alice"
    assert m1["poll"]["question"] == "q?"
    assert m2["reference"]["type"] == "Forward"
    assert [a["fileName"] for a in m2["attachments"]] == ["own.txt"]
    assert m2["forwardedMessage"]["content"] == "fwd"
    assert [a["fileName"] for a in m2["forwardedMessage"]["attachments"]] == ["f.png"]


def test_untyped_old_images_and_mention_names(tmp_path):
    conn = setup(tmp_path)
    with conn:
        conn.execute("insert into roles (id, guild_id, name, color) values (5, 10, 'mods', 16711680)")
    save(conn, message(100, content="hi <@2> <@&5> <#20>",
                       mentions=[{"id": "2", "username": "alice", "global_name": "Alice"}],
                       attachments=[{"id": "900", "filename": "FB_IMG_1588883894804.jpg", "url": "https://cdn/a.jpg",
                                     "size": 3}]))  # 2020: discord sent no content_type
    conn.close()
    with TestClient(create_app(tmp_path)) as client:
        (m,) = client.get(f"/api/channels/{CHANNEL}/messages").json()["messages"]
    assert m["attachments"][0]["isImage"] is True
    assert m["mentions"] == {"users": {"2": "Alice"}, "roles": {"5": {"name": "mods", "color": "#ff0000"}},
                             "channels": {"20": "gen"}}


def test_reply_preview_has_mention_names(tmp_path):
    conn = setup(tmp_path)
    save(conn, message(100, content="a zrób to <@2>", mentions=[{"id": "2", "username": "phil"}]),
         message(101, content="ok", message_reference={"message_id": "100"}))
    with conn:
        conn.execute("insert into members (guild_id, user_id, nick) values (?, 2, 'Phil')", (int(GUILD),))
    conn.close()
    with TestClient(create_app(tmp_path)) as client:
        msgs = client.get(f"/api/channels/{CHANNEL}/messages").json()["messages"]
    reply = next(m for m in msgs if m["id"] == "101")
    assert reply["replyTo"]["content"] == "a zrób to <@2>" and reply["mentions"]["users"] == {"2": "Phil"}  # the server nickname
