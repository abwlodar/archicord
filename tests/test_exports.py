"""Tests for guild snapshots, snapshot imports, and DCE JSON exports."""

import json
import zipfile
from pathlib import Path

import pytest

from archicord import db, exports, store
from archicord.blobs import BlobStore

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
JPEG_HEADER = b"\xff\xd8\xff\xe0"


@pytest.fixture
def populated_archive(tmp_path):
    """Build a multi-guild archive with threads, a DM container, shared/unshared blobs,
    edited and deleted messages, a user with 2 avatars, and secret account/mirror rows."""
    data_dir = tmp_path / "data"
    conn = db.connect(data_dir)
    blobs = BlobStore(data_dir)

    with conn:
        # Blobs: shared across guilds, guild-specific, avatars, icons, account-only
        shared_blob = blobs.put_bytes(conn, PNG_HEADER + b"shared attachment bytes", "image/png")
        guild_a_only_blob = blobs.put_bytes(conn, b"guild a text document", "text/plain")
        guild_b_only_blob = blobs.put_bytes(conn, JPEG_HEADER + b"guild b private photo", "image/jpeg")
        guild_a_icon = blobs.put_bytes(conn, PNG_HEADER + b"guild a icon", "image/png")
        guild_b_icon = blobs.put_bytes(conn, PNG_HEADER + b"guild b icon", "image/png")
        dm_only_blob = blobs.put_bytes(conn, PNG_HEADER + b"dm screenshot", "image/png")
        alice_av1 = blobs.put_bytes(conn, PNG_HEADER + b"alice old avatar", "image/png")
        alice_av2 = blobs.put_bytes(conn, PNG_HEADER + b"alice new avatar", "image/png")
        bob_av = blobs.put_bytes(conn, PNG_HEADER + b"bob avatar", "image/png")
        charlie_av = blobs.put_bytes(conn, PNG_HEADER + b"charlie dm avatar", "image/png")
        account_only_av = blobs.put_bytes(conn, PNG_HEADER + b"bot secret avatar", "image/png")

        # Secrets and instance config that must never enter a snapshot
        db.set_setting(conn, "webhook_secret", "super-secret-setting")
        conn.execute(
            "insert into accounts (id, kind, token, user_id, name, avatar_sha256) "
            "values (1, 'bot', 'BOT_TOKEN_SECRET_12345', 9000, 'archiver', ?)",
            (account_only_av,),
        )
        conn.execute(
            "insert into account_guilds (account_id, guild_id, name, messages, members) "
            "values (1, 100, 'Alpha Guild', 1, 1), (1, 200, 'Beta Guild', 1, 1)"
        )
        conn.execute(
            "insert into account_channels (account_id, channel_id, guild_id, name) "
            "values (1, 1002, 100, 'general')"
        )
        conn.execute(
            "insert into mirrors (id, source_channel_id, dest_channel_id, webhook_id, webhook_token, created_at) "
            "values (1, 1002, 2001, 777, 'WEBHOOK_TOKEN_SECRET_999', '2026-01-01T00:00:00.000Z')"
        )
        conn.execute("insert into mirror_map (mirror_id, source_message_id, dest_message_id) values (1, 5001, 6001)")

        # Guilds: Guild A (100), Guild B (200), DM container (300, is_dm=1)
        conn.execute(
            "insert into guilds (id, name, icon_sha256, owner_id, is_dm) values "
            "(100, 'Alpha / Guild', ?, 10, 0), "
            "(200, 'Beta Guild', ?, 20, 0), "
            "(300, 'Direct Messages', null, null, 1)",
            (guild_a_icon, guild_b_icon),
        )

        # Guild A channels: category, text channel, empty text channel, public thread
        conn.execute(
            "insert into channels (id, guild_id, parent_id, name, type, topic, position) values "
            "(1001, 100, null, 'Community', 4, null, 0), "
            "(1002, 100, 1001, 'general', 0, 'General chat', 1), "
            "(1003, 100, 1001, 'empty-room', 0, null, 2), "
            "(1004, 100, 1002, 'release thread', 11, null, 3)"
        )
        # Guild B channel
        conn.execute(
            "insert into channels (id, guild_id, parent_id, name, type, position) values "
            "(2001, 200, null, 'secret-b', 0, 0)"
        )
        # DM container channels: 1:1 DM (type 1) and Group DM (type 3)
        conn.execute(
            "insert into channels (id, guild_id, parent_id, name, type, recipients) values "
            "(3001, 300, null, 'Charlie', 1, ?), "
            "(3002, 300, null, 'Small Group', 3, ?)",
            (json.dumps(["30"]), json.dumps(["30", "31"])),
        )

        # Roles for Guild A and Guild B
        conn.execute(
            "insert into roles (id, guild_id, name, color, position) values "
            "(110, 100, 'Member', 0, 1), "
            "(111, 100, 'Mod', 16711680, 5), "
            "(112, 100, 'Helper', 65280, 2), "
            "(210, 200, 'BetaAdmin', 255, 10)"
        )

        # Users:
        # 10 (alice): Guild A author/member with 2 avatars in avatar_history
        # 11 (dave): Guild A member who never posted
        # 20 (bob): Guild B only
        # 30 (charlie): DM author/recipient
        # 31 (eve): DM recipient who never posted
        # 300 (self_user): DM container owner
        store.upsert_user(conn, {"id": 10, "username": "alice", "global_name": "Alice G", "avatar_hash": "h1"}, alice_av1)
        store.upsert_user(conn, {"id": 10, "username": "alice", "global_name": "Alice G", "avatar_hash": "h2"}, alice_av2)
        store.upsert_user(conn, {"id": 11, "username": "dave", "global_name": "Dave", "bot": 1})
        store.upsert_user(conn, {"id": 20, "username": "bob", "global_name": "Bob", "avatar_hash": "hb"}, bob_av)
        store.upsert_user(conn, {"id": 30, "username": "charlie", "global_name": "Charlie", "avatar_hash": "hc"}, charlie_av)
        store.upsert_user(conn, {"id": 31, "username": "eve", "global_name": "Eve"})
        store.upsert_user(conn, {"id": 300, "username": "me", "global_name": "Me"})

        # Members + nick_history
        store.upsert_member(conn, 100, 10, "AliOld", "2025-01-01T00:00:00.000Z", [110, 112, 111])
        store.upsert_member(conn, 100, 10, "AliNew", "2025-01-01T00:00:00.000Z", [110, 112, 111])
        store.upsert_member(conn, 100, 11, None, "2025-02-01T00:00:00.000Z", [110])
        store.upsert_member(conn, 200, 20, "Bobby", "2025-01-01T00:00:00.000Z", [210])

        # Guild A messages in #general (1002):
        # 5001: edited message with shared attachment + reactions + mention + inline emoji
        store.upsert_message(conn, {
            "id": 5001, "channel_id": 1002, "author_id": 10,
            "content": "first draft", "created_at": "2026-01-01T10:00:00.000Z", "pinned": 1,
        })
        store.upsert_message(conn, {
            "id": 5001, "channel_id": 1002, "author_id": 10,
            "content": "edited hello <@11> <:wave:999888> <a:party:777666>",
            "created_at": "2026-01-01T10:00:00.000Z",
            "edited_at": "2026-01-01T10:05:00.000Z",
            "pinned": 1,
        })
        # 5002: deleted reply to 5001 with guild_a_only_blob AND duplicate shared_blob
        store.upsert_message(conn, {
            "id": 5002, "channel_id": 1002, "author_id": 10,
            "content": "secret oops message",
            "created_at": "2026-01-01T10:06:00.000Z",
            "type": 19, "reply_to": 5001,
        })
        store.mark_deleted(conn, 5002, "2026-01-01T10:07:00.000Z")

        # Guild A thread (1004) message referencing shared_blob again (tests dedup across channels)
        store.upsert_message(conn, {
            "id": 5003, "channel_id": 1004, "author_id": 10,
            "content": "thread update",
            "created_at": "2026-01-01T11:00:00.000Z",
        })

        # Attachments for Guild A
        conn.execute(
            "insert into attachments (id, message_id, filename, content_type, size, sha256, status) values "
            "(7001, 5001, 'shared1.png', 'image/png', ?, ?, 'done'), "
            "(7002, 5002, 'notes.txt', 'text/plain', ?, ?, 'done'), "
            "(7003, 5003, 'shared_again.png', 'image/png', ?, ?, 'done')",
            (
                len(PNG_HEADER + b"shared attachment bytes"), shared_blob,
                len(b"guild a text document"), guild_a_only_blob,
                len(PNG_HEADER + b"shared attachment bytes"), shared_blob,
            ),
        )
        # Reactions for Guild A
        conn.execute(
            "insert into reactions (message_id, emoji, count) values "
            "(5001, '👍', 3), (5001, 'pepe:123456', 2)"
        )

        # Guild B message with shared_blob and guild_b_only_blob
        store.upsert_message(conn, {
            "id": 6001, "channel_id": 2001, "author_id": 20,
            "content": "beta confidential message",
            "created_at": "2026-01-02T10:00:00.000Z",
        })
        conn.execute(
            "insert into attachments (id, message_id, filename, content_type, size, sha256, status) values "
            "(8001, 6001, 'shared_b.png', 'image/png', ?, ?, 'done'), "
            "(8002, 6001, 'private_b.jpg', 'image/jpeg', ?, ?, 'done')",
            (
                len(PNG_HEADER + b"shared attachment bytes"), shared_blob,
                len(JPEG_HEADER + b"guild b private photo"), guild_b_only_blob,
            ),
        )

        # DM message
        store.upsert_message(conn, {
            "id": 7001, "channel_id": 3001, "author_id": 30,
            "content": "hey in dm",
            "created_at": "2026-01-03T10:00:00.000Z",
        })
        conn.execute(
            "insert into attachments (id, message_id, filename, content_type, size, sha256, status) values "
            "(9001, 7001, 'dm.png', 'image/png', ?, ?, 'done')",
            (len(PNG_HEADER + b"dm screenshot"), dm_only_blob),
        )

        # sync_state for channels across guilds
        conn.execute(
            "insert into sync_state (channel_id, oldest_id, newest_id, complete) values "
            "(1002, 5001, 5002, 1), (1004, 5003, 5003, 1), (2001, 6001, 6001, 1), (3001, 7001, 7001, 1)"
        )

    # Keep conn open to confirm snapshot works against a live WAL database.
    yield {
        "data_dir": data_dir,
        "conn": conn,
        "blobs": {
            "shared": shared_blob,
            "guild_a_only": guild_a_only_blob,
            "guild_b_only": guild_b_only_blob,
            "guild_a_icon": guild_a_icon,
            "guild_b_icon": guild_b_icon,
            "dm_only": dm_only_blob,
            "alice_av1": alice_av1,
            "alice_av2": alice_av2,
            "bob_av": bob_av,
            "charlie_av": charlie_av,
            "account_only_av": account_only_av,
        },
    }
    conn.close()


def test_snapshot_guild_isolation_compression_and_roundtrip(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]
    b = populated_archive["blobs"]
    snap_path = tmp_path / "guild_a.zip"

    result = exports.snapshot(data_dir, 100, snap_path)
    assert result == snap_path
    assert snap_path.is_file()

    expected_a_blobs = {b["shared"], b["guild_a_only"], b["guild_a_icon"], b["alice_av1"], b["alice_av2"]}
    excluded_blobs = {b["guild_b_only"], b["guild_b_icon"], b["dm_only"], b["bob_av"], b["charlie_av"], b["account_only_av"]}

    with zipfile.ZipFile(snap_path, "r") as zf:
        infos = {i.filename: i for i in zf.infolist()}
        assert "archicord.json" in infos
        assert db.DB_NAME in infos

        # Compression policy: DEFLATED for manifest and db, STORED for blobs
        assert infos["archicord.json"].compress_type == zipfile.ZIP_DEFLATED
        assert infos[db.DB_NAME].compress_type == zipfile.ZIP_DEFLATED

        blob_entries = [i for name, i in infos.items() if name.startswith("blobs/")]
        assert len(blob_entries) == len(expected_a_blobs)
        for info in blob_entries:
            assert info.compress_type == zipfile.ZIP_STORED

        zipped_shas = {Path(i.filename).name for i in blob_entries}
        assert zipped_shas == expected_a_blobs
        assert zipped_shas.isdisjoint(excluded_blobs)

        manifest = json.loads(zf.read("archicord.json"))
        assert manifest["format"] == "archicord"
        assert manifest["version"] == 1
        assert manifest["schema_version"] == db.SCHEMA_VERSION
        assert manifest["guild"] == {"id": "100", "name": "Alpha / Guild"}
        assert manifest["exported_at"].endswith("Z")

        # Raw database file must not contain any secret tokens or settings
        raw_db = zf.read(db.DB_NAME)
        assert b"BOT_TOKEN_SECRET_12345" not in raw_db
        assert b"WEBHOOK_TOKEN_SECRET_999" not in raw_db
        assert b"super-secret-setting" not in raw_db
        assert b"beta confidential message" not in raw_db

    # Round-trip import into a fresh empty directory
    imported_dir = tmp_path / "imported_a"
    counts = exports.import_snapshot(snap_path, imported_dir)
    assert counts == manifest["counts"]

    ro = db.connect(imported_dir, readonly=True)
    try:
        assert [r[0] for r in ro.execute("select id from guilds")] == [100]
        assert sorted(r[0] for r in ro.execute("select id from channels")) == [1001, 1002, 1003, 1004]
        assert sorted(r[0] for r in ro.execute("select id from roles")) == [110, 111, 112]
        assert sorted(r[0] for r in ro.execute("select user_id from members")) == [10, 11]
        assert sorted(r[0] for r in ro.execute("select id from users")) == [10, 11]
        assert sorted(r[0] for r in ro.execute("select id from messages")) == [5001, 5002, 5003]
        assert sorted(r[0] for r in ro.execute("select channel_id from sync_state")) == [1002, 1004]
        assert {r[0] for r in ro.execute("select avatar_sha256 from avatar_history where user_id = 10")} == {
            b["alice_av1"], b["alice_av2"]
        }
        assert [r[0] for r in ro.execute("select content from message_versions where message_id = 5001")] == [
            "first draft"
        ]
        assert {r[0] for r in ro.execute("select nick from nick_history where user_id = 10")} == {"AliOld", "AliNew"}
        assert {r[0] for r in ro.execute("select sha256 from blobs")} == expected_a_blobs

        # Secrets/config tables must be empty
        for table in ("accounts", "account_guilds", "account_channels", "settings", "mirrors", "mirror_map"):
            assert ro.execute(f"select count(*) from {table}").fetchone()[0] == 0

        # Counts returned by import_snapshot must match the live readonly DB
        for table, expected_count in counts.items():
            assert ro.execute(f"select count(*) from {table}").fetchone()[0] == expected_count

        # FTS5 index works and contains only guild A messages
        assert [r[0] for r in ro.execute("select rowid from messages_fts where messages_fts match '\"edited\"'")] == [5001]
        assert ro.execute("select count(*) from messages_fts where messages_fts match '\"beta\"'").fetchone()[0] == 0

        # Every blob referenced in DB exists on disk in imported_dir
        imported_blobs = BlobStore(imported_dir)
        for sha in expected_a_blobs:
            assert imported_blobs.exists(sha)
    finally:
        ro.close()


def test_snapshot_dm_container_keeps_recipients(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]
    b = populated_archive["blobs"]
    snap_path = tmp_path / "dm.zip"

    exports.snapshot(data_dir, 300, snap_path)
    imported_dir = tmp_path / "imported_dm"
    counts = exports.import_snapshot(snap_path, imported_dir)

    ro = db.connect(imported_dir, readonly=True)
    try:
        guild = ro.execute("select id, is_dm from guilds").fetchone()
        assert (guild["id"], guild["is_dm"]) == (300, 1)
        # User 30 (author+recipient), 31 (recipient who never posted), 300 (DM container owner)
        assert sorted(r[0] for r in ro.execute("select id from users")) == [30, 31, 300]
        assert sorted(r[0] for r in ro.execute("select id from messages")) == [7001]
        assert {r[0] for r in ro.execute("select sha256 from blobs")} == {b["dm_only"], b["charlie_av"]}
        assert counts["users"] == 3
        assert counts["blobs"] == 2
    finally:
        ro.close()


def test_import_snapshot_validation(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]
    snap_path = tmp_path / "guild_a.zip"
    exports.snapshot(data_dir, 100, snap_path)

    # Refuses non-empty target directory
    non_empty = tmp_path / "non_empty"
    non_empty.mkdir()
    (non_empty / "existing.txt").write_text("hi")
    with pytest.raises(ValueError, match="not empty"):
        exports.import_snapshot(snap_path, non_empty)

    # Refuses bad manifest format
    bad_fmt = tmp_path / "bad_fmt.zip"
    with zipfile.ZipFile(bad_fmt, "w") as zf:
        zf.writestr("archicord.json", json.dumps({"format": "other", "version": 1, "schema_version": 1, "counts": {}}))
        zf.writestr(db.DB_NAME, b"")
    with pytest.raises(ValueError, match="format"):
        exports.import_snapshot(bad_fmt, tmp_path / "out_fmt")

    # Refuses unsupported manifest version
    bad_ver = tmp_path / "bad_ver.zip"
    with zipfile.ZipFile(bad_ver, "w") as zf:
        zf.writestr("archicord.json", json.dumps({"format": "archicord", "version": 99, "schema_version": 1, "counts": {}}))
        zf.writestr(db.DB_NAME, b"")
    with pytest.raises(ValueError, match="version"):
        exports.import_snapshot(bad_ver, tmp_path / "out_ver")

    # Refuses path traversal entries
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("archicord.json", json.dumps({"format": "archicord", "version": 1, "schema_version": 1, "counts": {}}))
        zf.writestr(db.DB_NAME, b"")
        zf.writestr("../escape.txt", b"pwn")
    with pytest.raises(ValueError, match="unexpected entry"):
        exports.import_snapshot(evil, tmp_path / "out_evil")
    assert not (tmp_path / "escape.txt").exists()


def test_export_dce_schema_media_dedup_and_flags(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]
    b = populated_archive["blobs"]
    out_dir = tmp_path / "dce_out"

    guild_dir = exports.export_dce(data_dir, 100, out_dir)
    assert guild_dir == out_dir / "Alpha _ Guild - 100"
    assert guild_dir.is_dir()

    # Only channels/threads with messages are written (empty-room and Community category skipped)
    json_files = sorted(p.name for p in guild_dir.glob("*.json"))
    assert json_files == ["general [1002].json", "release thread [1004].json"]

    general = json.loads((guild_dir / "general [1002].json").read_text(encoding="utf-8"))
    thread = json.loads((guild_dir / "release thread [1004].json").read_text(encoding="utf-8"))

    # Top-level DCE keys
    for doc in (general, thread):
        assert set(doc.keys()) == {"guild", "channel", "dateRange", "exportedAt", "messages", "messageCount"}
        assert doc["guild"]["id"] == "100"
        assert doc["guild"]["name"] == "Alpha / Guild"
        assert doc["guild"]["iconUrl"].startswith("media/")
        assert (guild_dir / doc["guild"]["iconUrl"]).is_file()
        assert doc["dateRange"] == {"after": None, "before": None}
        assert doc["messageCount"] == len(doc["messages"])

    # Channel metadata and exact DCE ChannelKind strings
    assert general["channel"] == {
        "id": "1002",
        "type": "GuildTextChat",
        "categoryId": "1001",
        "category": "Community",
        "name": "general",
        "topic": "General chat",
    }
    assert thread["channel"] == {
        "id": "1004",
        "type": "GuildPublicThread",
        "categoryId": "1002",
        "category": "general",
        "name": "release thread",
        "topic": None,
    }

    # Message 5001: edited, not deleted, pinned, attachment, reactions, mentions, inlineEmojis, no reference
    m1, m2 = general["messages"]
    assert m1["id"] == "5001"
    assert m1["type"] == "Default"
    assert m1["timestamp"] == "2026-01-01T10:00:00.000Z"
    assert m1["timestampEdited"] == "2026-01-01T10:05:00.000Z"
    assert m1["callEndedTimestamp"] is None
    assert m1["isPinned"] is True
    assert "isDeleted" not in m1
    assert "reference" not in m1
    assert m1["embeds"] == []
    assert m1["stickers"] == []

    # Author: nickname from member, roles sorted by position desc, color from highest colored role
    author = m1["author"]
    assert author["id"] == "10"
    assert author["name"] == "alice"
    assert author["discriminator"] == "0000"
    assert author["nickname"] == "AliNew"
    assert author["color"] == "#ff0000"
    assert author["isBot"] is False
    assert author["avatarUrl"] == f"media/{b['alice_av2']}.png"
    assert (guild_dir / author["avatarUrl"]).is_file()
    assert author["roles"] == [
        {"id": "111", "name": "Mod", "color": "#ff0000", "position": 5},
        {"id": "112", "name": "Helper", "color": "#00ff00", "position": 2},
        {"id": "110", "name": "Member", "color": None, "position": 1},
    ]

    # Reactions: unicode + custom
    assert m1["reactions"] == [
        {
            "emoji": {"id": "", "name": "👍", "code": "👍", "isAnimated": False, "imageUrl": None},
            "count": 3,
            "users": [],
        },
        {
            "emoji": {"id": "123456", "name": "pepe", "code": "pepe", "isAnimated": False,
                      "imageUrl": "https://cdn.discordapp.com/emojis/123456.png"},
            "count": 2,
            "users": [],
        },
    ]

    # Mentions + inlineEmojis
    assert [u["id"] for u in m1["mentions"]] == ["11"]
    assert m1["mentions"][0]["isBot"] is True
    assert m1["inlineEmojis"] == [
        {"id": "999888", "name": "wave", "code": "wave", "isAnimated": False,
         "imageUrl": "https://cdn.discordapp.com/emojis/999888.png"},
        {"id": "777666", "name": "party", "code": "party", "isAnimated": True,
         "imageUrl": "https://cdn.discordapp.com/emojis/777666.gif"},
    ]

    # Message 5002: deleted reply with reference and attachment
    assert m2["id"] == "5002"
    assert m2["type"] == "Reply"
    assert m2["isDeleted"] is True
    assert m2["reference"] == {
        "type": "Default",
        "messageId": "5001",
        "channelId": "1002",
        "guildId": "100",
    }
    assert m2["attachments"][0]["url"] == f"media/{b['guild_a_only']}.txt"
    assert (guild_dir / m2["attachments"][0]["url"]).is_file()

    # Media deduplication across channels: shared_blob used in 5001 and 5003 is written once
    url_in_general = m1["attachments"][0]["url"]
    url_in_thread = thread["messages"][0]["attachments"][0]["url"]
    assert url_in_general == url_in_thread == f"media/{b['shared']}.png"
    media_files = sorted(p.name for p in (guild_dir / "media").iterdir())
    assert media_files == sorted([
        f"{b['shared']}.png",
        f"{b['guild_a_only']}.txt",
        f"{b['guild_a_icon']}.png",
        f"{b['alice_av2']}.png",
    ])
    # Hardlinked to original blob store on same filesystem
    src_blob = BlobStore(data_dir).path(b["shared"])
    assert (guild_dir / url_in_general).stat().st_ino == src_blob.stat().st_ino


def test_export_dce_zip_and_dm(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]

    # Zip export for guild A
    zip_path = exports.export_dce(data_dir, 100, tmp_path / "dce_zip", zip=True)
    assert zip_path.suffix == ".zip"
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = {i.filename: i for i in zf.infolist()}
        json_entries = [i for name, i in infos.items() if name.endswith(".json")]
        media_entries = [i for name, i in infos.items() if "/media/" in name]
        assert len(json_entries) == 2
        assert len(media_entries) == 4
        assert all(i.compress_type == zipfile.ZIP_DEFLATED for i in json_entries)
        assert all(i.compress_type == zipfile.ZIP_STORED for i in media_entries)
        # Verify relative media URLs inside JSON resolve to zip members
        prefix = zip_path.stem
        doc = json.loads(zf.read(f"{prefix}/general [1002].json"))
        att_url = doc["messages"][0]["attachments"][0]["url"]
        assert f"{prefix}/{att_url}" in infos

    # DM container DCE export
    dm_dir = exports.export_dce(data_dir, 300, tmp_path / "dce_dm")
    dm_doc = json.loads((dm_dir / "Charlie [3001].json").read_text(encoding="utf-8"))
    assert dm_doc["channel"]["type"] == "DirectTextChat"
    assert dm_doc["messageCount"] == 1
    assert (dm_dir / dm_doc["messages"][0]["attachments"][0]["url"]).is_file()


def test_missing_guild_raises(populated_archive, tmp_path):
    data_dir = populated_archive["data_dir"]
    with pytest.raises(ValueError, match="not found"):
        exports.snapshot(data_dir, 999999, tmp_path / "missing.zip")
    with pytest.raises(ValueError, match="not found"):
        exports.export_dce(data_dir, 999999, tmp_path / "missing_dce")


def test_snapshot_drops_other_guilds_search_index(populated_archive, tmp_path):
    """fts5 keeps deleted rows' tokens around; the snapshot must not carry them."""
    data_dir = populated_archive["data_dir"]
    conn = db.connect(data_dir)
    with conn:
        for i in range(3000):
            store.upsert_message(conn, {
                "id": 900000 + i, "channel_id": 2001, "author_id": 10,
                "content": f"guild b chatter {i} " + "lorem ipsum dolor sit amet " * 20,
                "created_at": "2026-01-01T00:00:00.000Z", "edited_at": None, "type": 0, "pinned": 0,
                "reply_to": None, "webhook_id": None,
            })
    conn.close()
    snap_path = exports.snapshot(data_dir, 100, tmp_path / "a.zip")
    with zipfile.ZipFile(snap_path) as zf:
        assert zf.getinfo(db.DB_NAME).file_size < 400_000
