import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from archicord import db, migrate_v1
from archicord.blobs import BlobStore


# ---------------------------------------------------------------- pure helper tests

def test_to_int_and_to_iso():
    assert migrate_v1.to_int(None) is None
    assert migrate_v1.to_int("") is None
    assert migrate_v1.to_int("123456789012345678") == 123456789012345678
    assert migrate_v1.to_int(42) == 42

    dt = datetime(2026, 5, 1, 12, 30, 45, 123456, tzinfo=timezone.utc)
    assert migrate_v1.to_iso(dt) == "2026-05-01T12:30:45.123Z"
    assert migrate_v1.to_iso("2026-05-01T12:30:45.123Z") == "2026-05-01T12:30:45.123Z"
    assert migrate_v1.to_iso("-infinity") is None
    assert migrate_v1.to_iso("infinity") is None
    assert migrate_v1.to_iso(None) is None


def test_extract_avatar_hash():
    assert (
        migrate_v1.extract_avatar_hash(
            "https://cdn.discordapp.com/avatars/1296102202838093897/47443fe3aa61857742a7be7369784314.png?size=128"
        )
        == "47443fe3aa61857742a7be7369784314"
    )
    assert (
        migrate_v1.extract_avatar_hash(
            "https://cdn.discordapp.com/avatars/123/a_deadbeef.gif?size=256"
        )
        == "a_deadbeef"
    )
    assert migrate_v1.extract_avatar_hash("https://cdn.discordapp.com/embed/avatars/4.png") is None
    assert migrate_v1.extract_avatar_hash(None) is None


def test_media_cache_path_ignores_404_and_empty(tmp_path):
    url_ok = "https://cdn.discordapp.com/avatars/1/abc.png?size=128"
    url_404 = "https://cdn.discordapp.com/avatars/2/missing.png?size=128"
    url_empty = "https://cdn.discordapp.com/avatars/3/empty.png?size=128"

    for url, ext, body in [
        (url_ok, ".png", b"png-bytes"),
        (url_404, ".404", url_404.encode()),
        (url_empty, ".png", b""),
    ]:
        h = hashlib.sha256(url.encode()).hexdigest()
        p = tmp_path / "_media" / h[:2] / f"{h}{ext}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)

    found = migrate_v1.media_cache_path(tmp_path, url_ok)
    assert found is not None and found.read_bytes() == b"png-bytes"
    assert migrate_v1.media_cache_path(tmp_path, url_404) is None
    assert migrate_v1.media_cache_path(tmp_path, url_empty) is None
    assert migrate_v1.media_cache_path(tmp_path, "https://cdn.discordapp.com/avatars/4/none.png") is None


def test_attachment_source_path(tmp_path):
    assert migrate_v1.attachment_source_path(tmp_path, None) is None
    assert (
        migrate_v1.attachment_source_path(tmp_path, "/data/attachments/1/2/3/pic.png")
        == tmp_path / "1/2/3/pic.png"
    )
    assert migrate_v1.attachment_source_path(tmp_path, "1/2/3/pic.png") == tmp_path / "1/2/3/pic.png"
    assert (
        migrate_v1.attachment_source_path(tmp_path, "/custom/1/a.jpg", container_prefix="/custom")
        == tmp_path / "1/a.jpg"
    )


def test_map_emote_key():
    assert migrate_v1.map_emote_key("custom:658759823315173436:trolfejs") == "trolfejs:658759823315173436"
    assert migrate_v1.map_emote_key("👍") == "👍"
    assert migrate_v1.map_emote_key("custom:123:a:b") == "a:b:123"


def test_map_role_ids():
    assert migrate_v1.map_role_ids(["10", "20"]) == '["10", "20"]'
    assert migrate_v1.map_role_ids([10, 20]) == '["10", "20"]'
    assert migrate_v1.map_role_ids('["10", "20"]') == '["10", "20"]'
    assert migrate_v1.map_role_ids(None) == "[]"


# ---------------------------------------------------------------- row mapper tests

def test_map_guild_regular_and_dm():
    ts = datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    regular = migrate_v1.map_guild(
        {
            "id": "512727287230234644",
            "name": "Sokowy Swiat",
            "owner_id": "421414121133703186",
            "created_at": ts,
            "last_synced_at": ts,
        },
        icon_sha256="deadbeef",
    )
    assert regular["id"] == 512727287230234644
    assert regular["is_dm"] == 0
    assert regular["icon_sha256"] == "deadbeef"
    assert regular["created_at"] == "2020-01-02T03:04:05.000Z"

    dm = migrate_v1.map_guild(
        {
            "id": "1045080584323612742",
            "name": "Direct Messages",
            "owner_id": "1045080584323612742",
            "created_at": ts,
            "last_synced_at": None,
        }
    )
    assert dm["is_dm"] == 1
    assert dm["icon_sha256"] is None


def test_map_channel_thread_and_dm():
    ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
    thread = migrate_v1.map_channel(
        {
            "id": "1577273541529833575",
            "guild_id": "512727287230234644",
            "parent_id": None,
            "thread_parent_id": "650525920892944394",
            "name": "cool-thread",
            "type": 11,
            "topic": None,
            "position": 0,
            "is_nsfw": False,
            "is_archived": True,
            "created_at": ts,
            "raw_json": None,
        }
    )
    assert thread["parent_id"] == 650525920892944394
    assert thread["archived"] == 1
    assert thread["type"] == 11

    dm = migrate_v1.map_channel(
        {
            "id": "1045376064328847370",
            "guild_id": "1045080584323612742",
            "parent_id": None,
            "name": "adam",
            "type": 1,
            "topic": None,
            "position": 0,
            "is_nsfw": False,
            "is_archived": False,
            "created_at": ts,
            "raw_json": {"recipients": ["421414121133703186"], "icon_url": "https://cdn.discordapp.com/avatars/1/a.png"},
        },
        icon_sha256="cafebabe",
    )
    assert dm["recipients"] == '["421414121133703186"]'
    assert dm["icon_sha256"] == "cafebabe"

    orphan = migrate_v1.map_orphan_thread(
        {"id": "999", "guild_id": "10", "parent_channel_id": "20", "is_archived": True}
    )
    assert orphan["id"] == 999
    assert orphan["parent_id"] == 20
    assert orphan["type"] == 11
    assert orphan["archived"] == 1


def test_map_role_user_member_histories():
    ts = datetime(2025, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    role = migrate_v1.map_role({"id": "55", "guild_id": "10", "name": "Admin", "color": 16711680, "position": 3})
    assert role == {"id": 55, "guild_id": 10, "name": "Admin", "color": 16711680, "position": 3}

    user = migrate_v1.map_user(
        {
            "id": "100",
            "username": "alice",
            "global_name": "Alice",
            "avatar_url": "https://cdn.discordapp.com/avatars/100/abcdef1234.png?size=128",
            "is_bot": False,
            "created_at": ts,
            "last_seen_at": ts,
            "bio": "hello bio",
            "premium_type": 2,
            "premium_since": ts,
            "profile_fetched_at": ts,
        },
        avatar_sha256="sha100",
    )
    assert user["avatar_hash"] == "abcdef1234"
    assert user["avatar_sha256"] == "sha100"
    assert user["bio"] == "hello bio"
    assert user["premium_type"] == 2
    assert user["premium_since"] == "2025-02-03T04:05:06.000Z"

    ah = migrate_v1.map_avatar_history({"user_id": "100", "first_seen_at": ts}, "sha100")
    assert ah == {"user_id": 100, "avatar_sha256": "sha100", "first_seen_at": "2025-02-03T04:05:06.000Z"}

    member = migrate_v1.map_member(
        {"guild_id": "10", "user_id": "100", "nickname": "Ali", "joined_at": ts, "role_ids": ["55", "56"]}
    )
    assert member["roles"] == '["55", "56"]'
    assert member["nick"] == "Ali"

    nh = migrate_v1.map_nick_history({"guild_id": "10", "user_id": "100", "nickname": "OldAli", "first_seen_at": ts})
    assert nh == {"guild_id": 10, "user_id": 100, "nick": "OldAli", "first_seen_at": "2025-02-03T04:05:06.000Z"}


def test_map_message_attachment_reaction_sync_state():
    ts = datetime(2025, 6, 1, tzinfo=timezone.utc)
    msg = migrate_v1.map_message(
        {
            "id": "5000",
            "channel_id": "20",
            "author_id": "100",
            "content": None,
            "timestamp": ts,
            "edited_timestamp": ts,
            "type": 19,
            "is_pinned": True,
            "referenced_message_id": "4999",
            "raw_json": {"webhook_id": "777"},
        }
    )
    assert msg["content"] == ""
    assert msg["pinned"] == 1
    assert msg["reply_to"] == 4999
    assert msg["webhook_id"] == 777
    assert msg["deleted_at"] is None

    base_att = {
        "id": "9001",
        "message_id": "5000",
        "filename": "photo.png",
        "content_type": "image/png",
        "size": 1234,
        "width": 100,
        "height": 200,
        "url": "https://cdn.discordapp.com/attachments/20/9001/photo.png",
        "download_status": 2,
        "last_download_error": None,
        "skip_reason": None,
    }
    assert migrate_v1.map_attachment(base_att, sha256="abc")["status"] == "done"
    missing = migrate_v1.map_attachment(base_att, sha256=None, missing_file=True)
    assert missing["status"] == "failed" and missing["url"] == base_att["url"]
    assert migrate_v1.map_attachment({**base_att, "download_status": 0})["status"] == "pending"
    assert migrate_v1.map_attachment({**base_att, "download_status": 1})["status"] == "pending"
    failed = migrate_v1.map_attachment({**base_att, "download_status": 3, "last_download_error": "404"})
    assert failed["status"] == "failed" and failed["error"] == "404"
    skipped = migrate_v1.map_attachment({**base_att, "download_status": 4, "skip_reason": "Too big"})
    assert skipped["status"] == "skipped" and skipped["error"] == "Too big"

    rx = migrate_v1.map_reaction({"message_id": "5000", "emote_key": "custom:999:pepe", "count": 4})
    assert rx == {"message_id": 5000, "emoji": "pepe:999", "count": 4}

    st_done = migrate_v1.map_sync_state(
        {"entity_id": "20", "last_message_id": "5000", "status": 2, "error_message": None, "last_synced_at": ts},
        oldest_id=1000,
    )
    assert st_done["complete"] == 1
    assert st_done["oldest_id"] == 1000
    assert st_done["newest_id"] == 5000

    st_err = migrate_v1.map_sync_state(
        {"entity_id": "21", "last_message_id": None, "status": 3, "error_message": "50001", "last_synced_at": None},
        oldest_id=None,
    )
    assert st_err["complete"] == 0
    assert st_err["error"] == "50001"
    assert st_err["updated_at"] is None


def test_map_accounts_and_selection():
    ts = datetime(2025, 7, 1, tzinfo=timezone.utc)
    acc = migrate_v1.map_account(
        {
            "token": "tok-secret",
            "user_id": "1045080584323612742",
            "username": "erisice",
            "activity": None,
            "token_error": None,
            "account_error": None,
            "updated_at": ts,
            "added_at": ts,
        },
        avatar_sha256="avsha",
    )
    assert acc["kind"] == "user"
    assert acc["state"] == "offline"
    assert acc["user_id"] == 1045080584323612742
    assert acc["avatar_sha256"] == "avsha"

    ag = migrate_v1.map_account_guild(
        {
            "guild_id": "374618469595086848",
            "name": "ThinkPad",
            "icon_url": "https://cdn.discordapp.com/icons/1/a.png",
            "member_count": 5431,
            "enabled": True,
            "is_dm": False,
            "fetch_members": True,
        },
        account_id=7,
    )
    assert ag["account_id"] == 7
    assert ag["messages"] == 1
    assert ag["members"] == 1
    assert ag["is_dm"] == 0

    ac = migrate_v1.map_account_channel(
        {
            "channel_id": "649997769234186264",
            "guild_id": "512727287230234644",
            "name": "bot-dbm-log",
            "category_name": "LOG",
            "icon_url": None,
            "position": 4040,
            "enabled": True,
            "priority": True,
        },
        account_id=7,
    )
    assert ac["account_id"] == 7
    assert ac["category"] == "LOG"
    assert ac["enabled"] == 1
    assert ac["priority"] == 1


# ---------------------------------------------------------------- full postgres integration test

# Mirrors the real v1 schema from \d public.* in discord-mirror-db.
V1_SCHEMA_SQL = """
CREATE TABLE guilds (
    id varchar(20) PRIMARY KEY,
    name text NOT NULL,
    icon_url text,
    description text,
    owner_id varchar(20) NOT NULL,
    created_at timestamptz NOT NULL,
    last_synced_at timestamptz,
    raw_json jsonb
);

CREATE TABLE channels (
    id varchar(20) PRIMARY KEY,
    guild_id varchar(20) NOT NULL REFERENCES guilds(id),
    parent_id varchar(20),
    name text NOT NULL,
    type integer NOT NULL,
    topic text,
    position integer NOT NULL DEFAULT 0,
    is_nsfw boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    last_synced_at timestamptz,
    raw_json jsonb
);

CREATE TABLE threads (
    id varchar(20) PRIMARY KEY,
    parent_channel_id varchar(20) NOT NULL,
    owner_id varchar(20),
    message_count integer NOT NULL DEFAULT 0,
    member_count integer NOT NULL DEFAULT 0,
    is_archived boolean NOT NULL DEFAULT false,
    is_locked boolean NOT NULL DEFAULT false,
    archive_timestamp timestamptz,
    auto_archive_duration integer
);

CREATE TABLE roles (
    id varchar(20) PRIMARY KEY,
    guild_id varchar(20) NOT NULL REFERENCES guilds(id),
    name text NOT NULL,
    color integer NOT NULL DEFAULT 0,
    position integer NOT NULL DEFAULT 0,
    permissions varchar(64),
    is_hoisted boolean NOT NULL DEFAULT false,
    is_mentionable boolean NOT NULL DEFAULT false,
    is_managed boolean NOT NULL DEFAULT false,
    raw_json jsonb
);

CREATE TABLE users (
    id varchar(20) PRIMARY KEY,
    username varchar(32) NOT NULL,
    discriminator varchar(4),
    global_name varchar(32),
    avatar_url text,
    is_bot boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz,
    raw_json jsonb,
    bio text,
    premium_since timestamptz,
    premium_type integer,
    profile_fetched_at timestamptz
);

CREATE TABLE user_avatar_history (
    id serial PRIMARY KEY,
    user_id varchar(20) NOT NULL,
    avatar_url text NOT NULL,
    first_seen_at timestamptz NOT NULL
);

CREATE TABLE guild_members (
    id varchar(64) PRIMARY KEY,
    user_id varchar(20) NOT NULL REFERENCES users(id),
    guild_id varchar(20) NOT NULL REFERENCES guilds(id),
    nickname varchar(32),
    joined_at timestamptz,
    is_pending boolean NOT NULL DEFAULT false,
    role_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    last_synced_at timestamptz,
    raw_json jsonb
);

CREATE TABLE member_nickname_history (
    id serial PRIMARY KEY,
    guild_id varchar(20) NOT NULL,
    user_id varchar(20) NOT NULL,
    nickname varchar(32) NOT NULL,
    first_seen_at timestamptz NOT NULL
);

CREATE TABLE messages (
    id varchar(20) PRIMARY KEY,
    channel_id varchar(20) NOT NULL REFERENCES channels(id),
    author_id varchar(20) NOT NULL REFERENCES users(id),
    content text,
    clean_content text,
    timestamp timestamptz NOT NULL,
    edited_timestamp timestamptz,
    type integer NOT NULL DEFAULT 0,
    is_pinned boolean NOT NULL DEFAULT false,
    is_tts boolean NOT NULL DEFAULT false,
    referenced_message_id varchar(20),
    raw_json jsonb
);

CREATE TABLE attachments (
    id varchar(20) PRIMARY KEY,
    message_id varchar(20) NOT NULL REFERENCES messages(id),
    filename text NOT NULL,
    url text NOT NULL,
    proxy_url text,
    size bigint NOT NULL,
    width integer,
    height integer,
    content_type text,
    local_path text,
    is_cached boolean NOT NULL DEFAULT false,
    content_hash varchar(64),
    download_attempts integer NOT NULL DEFAULT 0,
    download_status integer NOT NULL DEFAULT 0,
    downloaded_at timestamptz,
    last_download_error text,
    skip_reason text
);

CREATE TABLE reactions (
    id varchar(64) PRIMARY KEY,
    message_id varchar(20) NOT NULL REFERENCES messages(id),
    emote_key varchar(100) NOT NULL,
    count integer NOT NULL DEFAULT 0,
    user_ids jsonb NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE sync_state (
    id serial PRIMARY KEY,
    entity_type varchar(50) NOT NULL,
    entity_id varchar(20) NOT NULL,
    last_synced_at timestamptz NOT NULL,
    last_message_id varchar(20),
    status integer NOT NULL DEFAULT 0,
    error_message text
);

CREATE TABLE selfbot_accounts (
    user_id varchar(20) PRIMARY KEY,
    username text NOT NULL,
    avatar_url text,
    state varchar(32) NOT NULL,
    activity text,
    error text,
    updated_at timestamptz NOT NULL
);

CREATE TABLE selfbot_tokens (
    id serial PRIMARY KEY,
    token text NOT NULL,
    added_at timestamptz NOT NULL,
    user_id varchar(20),
    error text
);

CREATE TABLE selfbot_guilds (
    guild_id varchar(20) NOT NULL,
    name text NOT NULL,
    icon_url text,
    member_count integer NOT NULL DEFAULT 0,
    enabled boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    account_id varchar(20) NOT NULL DEFAULT '',
    is_dm boolean NOT NULL DEFAULT false,
    fetch_members boolean NOT NULL DEFAULT false,
    PRIMARY KEY (account_id, guild_id)
);

CREATE TABLE selfbot_channels (
    channel_id varchar(20) NOT NULL,
    guild_id varchar(20) NOT NULL,
    name text NOT NULL,
    category_name text,
    position integer NOT NULL DEFAULT 0,
    enabled boolean NOT NULL DEFAULT true,
    priority boolean NOT NULL DEFAULT false,
    account_id varchar(20) NOT NULL DEFAULT '',
    icon_url text,
    PRIMARY KEY (account_id, channel_id)
);
"""


def _write_media(att_dir: Path, url: str, ext: str, data: bytes) -> Path:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()
    path = att_dir / "_media" / h[:2] / f"{h}{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _seed_v1_postgres(pg_dsn: str, att_dir: Path) -> dict[str, Path]:
    import psycopg

    guild_icon_url = "https://cdn.discordapp.com/icons/1000/gicon.png?size=1024"
    alice_av_url = "https://cdn.discordapp.com/avatars/200/alicehash.png?size=128"
    alice_old_av_url = "https://cdn.discordapp.com/avatars/200/aliceold.gif?size=128"
    missing_av_url = "https://cdn.discordapp.com/avatars/201/missing.png?size=128"
    dm_icon_url = "https://cdn.discordapp.com/avatars/201/dmicon.png?size=128"

    _write_media(att_dir, guild_icon_url, ".png", b"guild-icon-bytes")
    _write_media(att_dir, alice_av_url, ".png", b"alice-avatar-bytes")
    _write_media(att_dir, alice_old_av_url, ".gif", b"alice-old-gif-bytes")
    _write_media(att_dir, missing_av_url, ".404", missing_av_url.encode())
    _write_media(att_dir, dm_icon_url, ".png", b"dm-icon-bytes")

    # Two attachment files with identical bytes (tests content dedup) + one distinct file
    att_file_1 = att_dir / "1000" / "1001" / "5001" / "hello.png"
    att_file_1.parent.mkdir(parents=True, exist_ok=True)
    att_file_1.write_bytes(b"shared-image-payload-12345")

    att_file_2 = att_dir / "1000" / "1001" / "5002" / "dup.png"
    att_file_2.parent.mkdir(parents=True, exist_ok=True)
    att_file_2.write_bytes(b"shared-image-payload-12345")

    att_file_3 = att_dir / "1000" / "1001" / "5003" / "doc.txt"
    att_file_3.parent.mkdir(parents=True, exist_ok=True)
    att_file_3.write_bytes(b"plain text attachment")

    with psycopg.connect(pg_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            cur.execute(V1_SCHEMA_SQL)

            cur.execute(
                """
                INSERT INTO guilds (id, name, icon_url, owner_id, created_at, last_synced_at) VALUES
                    ('1000', 'Test Guild', %s, '200', '2020-01-01T00:00:00Z', '2026-12-01T01:00:00Z'),
                    ('200', 'Direct Messages', NULL, '200', '2022-01-01T00:00:00Z', '2026-12-01T01:00:00Z')
                """,
                (guild_icon_url,),
            )
            cur.execute(
                """
                INSERT INTO channels (id, guild_id, parent_id, name, type, topic, position, is_nsfw, created_at, raw_json) VALUES
                    ('1001', '1000', NULL, 'general', 0, 'main chat', 1, false, '2020-01-02T00:00:00Z', NULL),
                    ('1002', '1000', '1001', 'archived-thread', 11, NULL, 0, false, '2024-01-01T00:00:00Z', NULL),
                    ('2001', '200', NULL, 'bob', 1, NULL, 0, false, '2022-01-02T00:00:00Z', %s::jsonb)
                """,
                (json.dumps({"recipients": ["201"], "icon_url": dm_icon_url}),),
            )
            cur.execute(
                """
                INSERT INTO threads (id, parent_channel_id, owner_id, is_archived) VALUES
                    ('1002', '1001', '200', true),
                    ('1003', '1001', '200', false)
                """
            )
            cur.execute(
                """
                INSERT INTO roles (id, guild_id, name, color, position) VALUES
                    ('3001', '1000', 'Mod', 255, 2)
                """
            )
            cur.execute(
                """
                INSERT INTO users (id, username, global_name, avatar_url, is_bot, created_at, last_seen_at, bio, premium_type, premium_since, profile_fetched_at) VALUES
                    ('200', 'alice', 'Alice', %s, false, '2019-01-01T00:00:00Z', '2026-12-01T00:00:00Z', 'likes archicord', 2, '2023-05-01T00:00:00Z', '2026-11-30T00:00:00Z'),
                    ('201', 'bob', NULL, %s, true, '2019-06-01T00:00:00Z', NULL, NULL, NULL, NULL, NULL)
                """,
                (alice_av_url, missing_av_url),
            )
            cur.execute(
                """
                INSERT INTO user_avatar_history (user_id, avatar_url, first_seen_at) VALUES
                    ('200', %s, '2024-01-01T00:00:00Z'),
                    ('200', %s, '2025-01-01T00:00:00Z'),
                    ('201', %s, '2025-02-01T00:00:00Z')
                """,
                (alice_old_av_url, alice_av_url, missing_av_url),
            )
            cur.execute(
                """
                INSERT INTO guild_members (id, user_id, guild_id, nickname, joined_at, role_ids) VALUES
                    ('1000:200', '200', '1000', 'SuperAlice', '2020-01-05T00:00:00Z', '["3001"]'::jsonb)
                """
            )
            cur.execute(
                """
                INSERT INTO member_nickname_history (guild_id, user_id, nickname, first_seen_at) VALUES
                    ('1000', '200', 'OldAlice', '2021-01-01T00:00:00Z'),
                    ('1000', '200', 'SuperAlice', '2022-01-01T00:00:00Z')
                """
            )
            cur.execute(
                """
                INSERT INTO messages (id, channel_id, author_id, content, timestamp, edited_timestamp, type, is_pinned, referenced_message_id) VALUES
                    ('5001', '1001', '200', 'hello trigram search', '2025-01-01T10:00:00Z', NULL, 0, true, NULL),
                    ('5002', '1001', '201', 'replying to alice', '2025-01-01T10:05:00Z', '2025-01-01T10:06:00Z', 19, false, '5001'),
                    ('5003', '1002', '200', '', '2025-01-02T00:00:00Z', NULL, 0, false, NULL),
                    ('5004', '2001', '201', 'secret dm text', '2025-01-03T00:00:00Z', NULL, 0, false, NULL)
                """
            )
            cur.execute(
                """
                INSERT INTO attachments (id, message_id, filename, url, size, width, height, content_type, local_path, is_cached, download_status, last_download_error, skip_reason) VALUES
                    ('6001', '5001', 'hello.png', 'https://cdn.example/1', 26, 10, 10, 'image/png', '/data/attachments/1000/1001/5001/hello.png', true, 2, NULL, NULL),
                    ('6002', '5002', 'dup.png', 'https://cdn.example/2', 26, 10, 10, 'image/png', '/data/attachments/1000/1001/5002/dup.png', true, 2, NULL, NULL),
                    ('6003', '5003', 'doc.txt', 'https://cdn.example/3', 21, NULL, NULL, 'text/plain', '/data/attachments/1000/1001/5003/doc.txt', true, 2, NULL, NULL),
                    ('6004', '5003', 'gone.png', 'https://cdn.example/4', 99, NULL, NULL, 'image/png', '/data/attachments/1000/1001/5003/gone.png', true, 2, NULL, NULL),
                    ('6005', '5004', 'wait.png', 'https://cdn.example/5', 50, NULL, NULL, 'image/png', NULL, false, 0, NULL, NULL),
                    ('6006', '5004', 'err.png', 'https://cdn.example/6', 50, NULL, NULL, 'image/png', NULL, false, 3, '404 NotFound', NULL),
                    ('6007', '5004', 'huge.bin', 'https://cdn.example/7', 999999999, NULL, NULL, 'application/octet-stream', NULL, false, 4, NULL, 'Too large')
                """
            )
            cur.execute(
                """
                INSERT INTO reactions (id, message_id, emote_key, count) VALUES
                    ('r1', '5001', 'custom:658759823315173436:trolfejs', 3),
                    ('r2', '5001', '🔥', 2)
                """
            )
            cur.execute(
                """
                INSERT INTO sync_state (entity_type, entity_id, last_synced_at, last_message_id, status, error_message) VALUES
                    ('Channel', '1001', '2026-12-01T04:00:00Z', '5002', 2, NULL),
                    ('Channel', '1002', '-infinity', NULL, 3, 'Missing Access'),
                    ('Guild', '1000', '2026-12-01T04:00:00Z', NULL, 2, NULL)
                """
            )
            cur.execute(
                """
                INSERT INTO selfbot_accounts (user_id, username, avatar_url, state, updated_at) VALUES
                    ('200', 'alice', %s, 'idle', '2026-12-01T04:00:00Z'),
                    ('201', 'bob', NULL, 'offline', '2026-12-01T04:00:00Z')
                """,
                (alice_av_url,),
            )
            cur.execute(
                """
                INSERT INTO selfbot_tokens (token, added_at, user_id) VALUES
                    ('user-token-alice', '2026-01-01T00:00:00Z', '200')
                """
            )
            cur.execute(
                """
                INSERT INTO selfbot_guilds (guild_id, name, icon_url, member_count, enabled, updated_at, account_id, is_dm, fetch_members) VALUES
                    ('1000', 'Test Guild', %s, 42, true, '2026-12-01T04:00:00Z', '200', false, true),
                    ('200', 'Direct Messages', NULL, 1, true, '2026-12-01T04:00:00Z', '200', true, false)
                """,
                (guild_icon_url,),
            )
            cur.execute(
                """
                INSERT INTO selfbot_channels (channel_id, guild_id, name, category_name, position, enabled, priority, account_id) VALUES
                    ('1001', '1000', 'general', 'MAIN', 1, true, true, '200')
                """
            )
        pg.commit()

    return {"att1": att_file_1, "att2": att_file_2, "att3": att_file_3}


def test_full_migration_and_idempotency(tmp_path):
    pg_dsn = os.environ.get("ARCHICORD_TEST_PG_DSN")
    if not pg_dsn:
        pytest.skip("set ARCHICORD_TEST_PG_DSN to run postgres integration test")

    att_dir = tmp_path / "v1_attachments"
    data_dir = tmp_path / "v2_data"
    files = _seed_v1_postgres(pg_dsn, att_dir)

    logs: list[str] = []
    report = migrate_v1.migrate(pg_dsn, att_dir, data_dir, progress=logs.append, batch_size=2)

    assert report["fts_ok"] is True
    assert report["messages_count"] == 4
    assert report["fts_count"] == 4
    assert report["tables"]["guilds"] == {"v1": 2, "v2": 2}
    # 3 v1 channels + 1 orphan thread = 4
    assert report["tables"]["channels"] == {"v1": 4, "v2": 4}
    assert report["tables"]["roles"] == {"v1": 1, "v2": 1}
    assert report["tables"]["users"] == {"v1": 2, "v2": 2}
    # 3 rows in v1, 1 was .404 so 2 migrated
    assert report["tables"]["avatar_history"] == {"v1": 3, "v2": 2}
    assert report["skipped"]["avatar_history_missing_media"] == 1
    assert report["tables"]["members"] == {"v1": 1, "v2": 1}
    assert report["tables"]["nick_history"] == {"v1": 2, "v2": 2}
    assert report["tables"]["messages"] == {"v1": 4, "v2": 4}
    assert report["tables"]["attachments"] == {"v1": 7, "v2": 7}
    assert report["attachments_done"] == 3
    assert report["attachments_missing_file"] == 1
    assert report["tables"]["reactions"] == {"v1": 2, "v2": 2}
    assert report["tables"]["sync_state"] == {"v1": 2, "v2": 2}
    assert report["tables"]["accounts"] == {"v1": 1, "v2": 1}
    assert report["tables"]["account_guilds"] == {"v1": 2, "v2": 2}
    assert report["tables"]["account_channels"] == {"v1": 1, "v2": 1}
    assert report["skipped"]["selfbot_accounts_without_token"] == 1
    assert report["blobs_bytes"] > 0

    conn = db.connect(data_dir, readonly=True)
    blobs = BlobStore(data_dir)
    try:
        # DM guild flag and icon blob
        guilds = {r["id"]: dict(r) for r in conn.execute("select * from guilds").fetchall()}
        assert guilds[1000]["is_dm"] == 0 and guilds[1000]["icon_sha256"] is not None
        assert guilds[200]["is_dm"] == 1

        # Thread archived flag + orphan thread + DM recipients & icon
        chans = {r["id"]: dict(r) for r in conn.execute("select * from channels").fetchall()}
        assert chans[1002]["archived"] == 1 and chans[1002]["parent_id"] == 1001
        assert chans[1003]["parent_id"] == 1001 and chans[1003]["type"] == 11
        assert chans[2001]["recipients"] == '["201"]' and chans[2001]["icon_sha256"] is not None

        # Attachment hardlink + dedup + statuses
        atts = {r["id"]: dict(r) for r in conn.execute("select * from attachments").fetchall()}
        assert atts[6001]["status"] == "done"
        assert atts[6002]["status"] == "done"
        assert atts[6001]["sha256"] == atts[6002]["sha256"]
        assert blobs.path(atts[6001]["sha256"]).stat().st_ino == files["att1"].stat().st_ino
        assert files["att1"].exists() and files["att2"].exists()
        assert atts[6004]["status"] == "failed" and atts[6004]["url"] == "https://cdn.example/4"
        assert atts[6005]["status"] == "pending"
        assert atts[6006]["status"] == "failed" and atts[6006]["error"] == "404 NotFound"
        assert atts[6007]["status"] == "skipped" and atts[6007]["error"] == "Too large"

        # Reactions mapping
        rxs = {(r["message_id"], r["emoji"]): r["count"] for r in conn.execute("select * from reactions").fetchall()}
        assert rxs[(5001, "trolfejs:658759823315173436")] == 3
        assert rxs[(5001, "🔥")] == 2

        # Sync state oldest_id / newest_id / complete / -infinity
        states = {r["channel_id"]: dict(r) for r in conn.execute("select * from sync_state").fetchall()}
        assert states[1001]["complete"] == 1
        assert states[1001]["oldest_id"] == 5001
        assert states[1001]["newest_id"] == 5002
        assert states[1002]["complete"] == 0
        assert states[1002]["updated_at"] is None
        assert states[1002]["error"] == "Missing Access"

        # FTS5 trigram search works
        hits = [r[0] for r in conn.execute("select rowid from messages_fts where messages_fts match '\"trigram\"'").fetchall()]
        assert hits == [5001]

        # Account selection
        acc = dict(conn.execute("select * from accounts").fetchone())
        assert acc["kind"] == "user" and acc["user_id"] == 200 and acc["name"] == "alice"
        ag = {r["guild_id"]: dict(r) for r in conn.execute("select * from account_guilds").fetchall()}
        assert ag[1000]["messages"] == 1 and ag[1000]["members"] == 1
        assert ag[200]["is_dm"] == 1
        ac = dict(conn.execute("select * from account_channels").fetchone())
        assert ac["channel_id"] == 1001 and ac["enabled"] == 1 and ac["priority"] == 1
    finally:
        conn.close()

    # Re-run on the same data_dir to verify idempotency and resumability.
    report2 = migrate_v1.migrate(pg_dsn, att_dir, data_dir, progress=lambda _: None, batch_size=2)
    assert report2["tables"] == report["tables"]
    assert report2["attachments_done"] == report["attachments_done"]
    assert report2["blobs_count"] == report["blobs_count"]
    assert report2["blobs_bytes"] == report["blobs_bytes"]
    assert report2["fts_count"] == report2["messages_count"] == 4

    # Verify --limit scopes messages, attachments, and reactions cleanly.
    limited_dir = tmp_path / "v2_limited"
    report_lim = migrate_v1.migrate(pg_dsn, att_dir, limited_dir, limit=2, progress=lambda _: None, batch_size=2)
    assert report_lim["messages_count"] == 2
    assert report_lim["fts_count"] == 2
    assert report_lim["fts_ok"] is True
    assert report_lim["tables"]["attachments"]["v2"] == 2
    assert report_lim["tables"]["reactions"]["v2"] == 2
