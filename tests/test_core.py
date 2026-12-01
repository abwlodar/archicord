import pytest

from archicord import db, store
from archicord.blobs import BlobStore, TooLarge


@pytest.fixture
def env(tmp_path):
    conn = db.connect(tmp_path)
    return conn, BlobStore(tmp_path)


def seed_channel(conn, guild_id=1, channel_id=10):
    with conn:
        conn.execute("insert into guilds (id, name) values (?, 'g')", (guild_id,))
        conn.execute("insert into channels (id, guild_id, name, type) values (?, ?, 'general', 0)",
                     (channel_id, guild_id))


def msg(id, content, channel_id=10, **kw):
    return {"id": id, "channel_id": channel_id, "author_id": 5, "content": content,
            "created_at": "2026-01-01T00:00:00.000Z", **kw}


def test_schema_version_and_reopen(tmp_path):
    conn = db.connect(tmp_path)
    assert conn.execute("pragma user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()
    assert db.connect(tmp_path).execute("pragma user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_blob_dedup(env, tmp_path):
    conn, blobs = env
    a = blobs.put_bytes(conn, b"same image", "image/png")
    b = blobs.put_bytes(conn, b"same image", "image/png")
    assert a == b
    assert blobs.path(a).read_bytes() == b"same image"
    assert conn.execute("select count(*) from blobs").fetchone()[0] == 1
    assert not any((tmp_path / "tmp").iterdir())


def test_blob_size_limit(env, tmp_path):
    conn, blobs = env
    with pytest.raises(TooLarge):
        blobs.put_chunks(conn, [b"x" * 10, b"y" * 10], max_size=15)
    assert conn.execute("select count(*) from blobs").fetchone()[0] == 0
    assert not any((tmp_path / "tmp").iterdir())


def test_put_file_hardlinks(env, tmp_path):
    conn, blobs = env
    src = tmp_path / "old.png"
    src.write_bytes(b"old archive file")
    sha = blobs.put_file(conn, src)
    assert blobs.path(sha).stat().st_ino == src.stat().st_ino


def test_edit_keeps_versions_and_search_follows(env):
    conn, _ = env
    seed_channel(conn)
    with conn:
        store.upsert_message(conn, msg(100, "hello world"))
        store.upsert_message(conn, msg(100, "hello there", edited_at="2026-01-02T00:00:00.000Z"))
        store.upsert_message(conn, msg(100, "hello there"))  # same text again: no new version
    versions = conn.execute("select content from message_versions where message_id = 100").fetchall()
    assert [v[0] for v in versions] == ["hello world"]
    hits = conn.execute("select rowid from messages_fts where messages_fts match ?", ('"THERE"',)).fetchall()
    assert [h[0] for h in hits] == [100]
    assert conn.execute("select count(*) from messages_fts where messages_fts match '\"world\"'").fetchone()[0] == 0


def test_delete_only_marks(env):
    conn, _ = env
    seed_channel(conn)
    with conn:
        store.upsert_message(conn, msg(101, "keep me"))
        assert store.mark_deleted(conn, 101)
        assert not store.mark_deleted(conn, 101)
    row = conn.execute("select content, deleted_at from messages where id = 101").fetchone()
    assert row["content"] == "keep me" and row["deleted_at"]


def test_regexp(env):
    conn, _ = env
    seed_channel(conn)
    with conn:
        store.upsert_message(conn, msg(102, "Release v1.4 tonight"))
    assert conn.execute("select id from messages where content regexp ?", (r"release v\d+\.\d",)).fetchone()[0] == 102


def test_avatar_and_nick_history(env):
    conn, blobs = env
    seed_channel(conn)
    with conn:
        a1 = blobs.put_bytes(conn, b"avatar one")
        store.upsert_user(conn, {"id": 5, "username": "mira", "avatar_hash": "h1"}, a1)
        assert not store.avatar_changed(conn, 5, "h1")
        assert store.avatar_changed(conn, 5, "h2")
        a2 = blobs.put_bytes(conn, b"avatar two")
        store.upsert_user(conn, {"id": 5, "username": "mira", "avatar_hash": "h2"}, a2)
        store.upsert_user(conn, {"id": 5, "username": "mira2", "avatar_hash": "h2"})  # no new file
        store.upsert_member(conn, 1, 5, "m", None, [1])
        store.upsert_member(conn, 1, 5, "mm", None, [1])
    assert conn.execute("select count(*) from avatar_history where user_id = 5").fetchone()[0] == 2
    assert conn.execute("select avatar_sha256 from users where id = 5").fetchone()[0] == a2
    assert [r[0] for r in conn.execute("select nick from nick_history order by nick")] == ["m", "mm"]


def test_remove_guild_gcs_only_unshared_blobs(env):
    conn, blobs = env
    seed_channel(conn, 1, 10)
    seed_channel(conn, 2, 20)
    with conn:
        shared = blobs.put_bytes(conn, b"posted in both servers")
        only1 = blobs.put_bytes(conn, b"only in server 1")
        store.upsert_message(conn, msg(1, "a", channel_id=10))
        store.upsert_message(conn, msg(2, "b", channel_id=20))
        conn.execute("insert into attachments (id, message_id, filename, sha256, status) values "
                     "(1, 1, 'x.png', ?, 'done'), (2, 1, 'y.png', ?, 'done'), (3, 2, 'x.png', ?, 'done')",
                     (shared, only1, shared))
    files, freed = store.remove_guild(conn, blobs, 1)
    assert (files, freed) == (1, len(b"only in server 1"))
    assert blobs.exists(shared) and not blobs.exists(only1)
    assert conn.execute("select count(*) from messages").fetchone()[0] == 1
    assert conn.execute("select count(*) from messages_fts where messages_fts match '\"a\"'").fetchone()[0] == 0


def test_animated_avatar_icon_and_reaction_types(env):
    from archicord import exports, ingest
    conn, _ = env
    with conn:
        icon = ingest.save_guild(conn, {"id": "10", "name": "G", "icon": "a_1", "owner_id": "1"})
        gif = ingest.save_user(conn, {"id": "1", "username": "u1", "avatar": "a_abcd"})
        png = ingest.save_user(conn, {"id": "2", "username": "u2", "avatar": "ef01"})
        ingest.save_channel(conn, {"id": "20", "guild_id": "10", "name": "gen", "type": ingest.TEXT})
        ingest.save_message(conn, {"id": "100", "channel_id": "20", "content": "x", "timestamp": "2026-01-01T00:00:00Z",
                                   "author": {"id": "2", "username": "u2", "avatar": "ef01"},
                                   "reactions": [{"emoji": {"id": "9", "name": "dance", "animated": True}, "count": 2},
                                                 {"emoji": {"id": "8", "name": "wave"}, "count": 1}]})
    assert [icon[0].content_type, gif[0].content_type, png[0].content_type] == ["image/gif", "image/gif", "image/png"]
    keys = [r[0] for r in conn.execute("select emoji from reactions order by count desc")]
    assert keys == ["a:dance:9", "wave:8"]
    assert exports._parse_reaction_emoji(keys[0])["isAnimated"] is True
