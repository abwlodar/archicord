import pytest

from archicord import db, search, store
from archicord.blobs import BlobStore


def _seed(tmp_path):
    conn = db.connect(tmp_path)
    blobs = BlobStore(tmp_path)
    img_sha = blobs.put_bytes(conn, b"fake-png", "image/png")
    vid_sha = blobs.put_bytes(conn, b"fake-mp4", "video/mp4")
    aud_sha = blobs.put_bytes(conn, b"fake-ogg", "audio/ogg")
    txt_sha = blobs.put_bytes(conn, b"fake-txt", "text/plain")

    with conn:
        conn.execute("insert into guilds (id, name, is_dm) values (1, 'Alpha', 0), (2, 'Beta', 0)")
        conn.execute(
            "insert into channels (id, guild_id, name, type) values "
            "(10, 1, 'general', 0), (11, 1, 'random', 0), (20, 2, 'other', 0)"
        )
        store.upsert_user(conn, {"id": 100, "username": "alice", "global_name": "Alice Wonder", "bot": 0})
        store.upsert_user(conn, {"id": 101, "username": "bob", "global_name": "Bobby", "bot": 0})
        store.upsert_user(conn, {"id": 102, "username": "helperbot", "global_name": "Helper Bot", "bot": 1})
        store.upsert_member(conn, 1, 100, "Ali Nick", "2025-01-01T00:00:00.000Z", [])
        store.upsert_member(conn, 1, 101, "Builder", "2025-01-02T00:00:00.000Z", [])

        msgs = [
            (1001, 10, 100, "Hello world from general", "2026-01-10T10:00:00.000Z", None, 1),
            (1002, 10, 101, "Hey <@100>, check https://example.com ok", "2026-01-11T12:00:00.000Z", None, 0),
            (1003, 11, 102, "Automated release v2.5 ready", "2026-01-12T15:00:00.000Z", None, 0),
            (1004, 11, 100, 'She said "hi" to <@!101>', "2026-01-13T16:00:00.000Z", None, 0),
            (1005, 10, 101, "Secret deleted message", "2026-01-14T18:00:00.000Z", None, 0),
            (1006, 10, 100, "Original draft", "2026-01-15T09:00:00.000Z", None, 0),
            (1007, 20, 100, "Hello from another server", "2026-01-16T09:00:00.000Z", None, 0),
        ]
        for mid, cid, uid, content, created, edited, pinned in msgs:
            store.upsert_message(
                conn,
                {
                    "id": mid,
                    "channel_id": cid,
                    "author_id": uid,
                    "content": content,
                    "created_at": created,
                    "edited_at": edited,
                    "pinned": pinned,
                },
            )

        # Mark 1005 deleted and edit 1006
        store.mark_deleted(conn, 1005, "2026-01-14T19:00:00.000Z")
        store.upsert_message(
            conn,
            {
                "id": 1006,
                "channel_id": 10,
                "author_id": 100,
                "content": "Edited final text",
                "created_at": "2026-01-15T09:00:00.000Z",
                "edited_at": "2026-01-15T09:05:00.000Z",
                "pinned": 0,
            },
        )

        # Attachments on 1001 (image), 1002 (video), 1003 (audio), 1004 (plain file)
        conn.execute(
            "insert into attachments (id, message_id, filename, content_type, size, sha256, status) values "
            "(1, 1001, 'pic.png', 'image/png', 8, ?, 'done'), "
            "(2, 1002, 'clip.mp4', 'video/mp4', 8, ?, 'done'), "
            "(3, 1003, 'voice.ogg', 'audio/ogg', 8, ?, 'done'), "
            "(4, 1004, 'readme.txt', 'text/plain', 8, ?, 'done')",
            (img_sha, vid_sha, aud_sha, txt_sha),
        )
    return conn


def _ids(res):
    return [m["id"] for m in res["messages"]]


def test_free_text_fts_and_short_like(tmp_path):
    conn = _seed(tmp_path)
    # >= 3 chars uses FTS5 trigram substring matching (case-insensitive)
    res = search.run(conn, 1, "WORLD", False, 0, False)
    assert res["total"] == 1
    assert _ids(res) == ["1001"]

    # Phrase with spaces and embedded double quotes
    res = search.run(conn, 1, 'said "hi"', False, 0, False)
    assert _ids(res) == ["1004"]

    # < 3 chars falls back to LIKE
    res = search.run(conn, 1, "ok", False, 0, False)
    assert _ids(res) == ["1002"]


def test_regex_and_invalid_regex(tmp_path):
    conn = _seed(tmp_path)
    res = search.run(conn, 1, r"release v\d+\.\d", True, 0, False)
    assert _ids(res) == ["1003"]
    assert res["error"] is None

    bad = search.run(conn, 1, "[unclosed", True, 0, False)
    assert bad["total"] == 0
    assert bad["messages"] == []
    assert bad["error"] is not None


def test_from_mentions_in_and_or_repeats(tmp_path):
    conn = _seed(tmp_path)
    # By nickname with quotes
    res = search.run(conn, 1, 'from:"Ali Nick"', False, 0, True)
    assert _ids(res) == ["1001", "1004", "1006"]

    # Repeating from: combines with OR
    res = search.run(conn, 1, "from:bob from:102", False, 0, True)
    assert _ids(res) == ["1002", "1003", "1005"]

    # Mentions (<@id> and <@!id>) with OR repeat
    res = search.run(conn, 1, "mentions:alice mentions:bob", False, 0, True)
    assert _ids(res) == ["1002", "1004"]

    # in: by channel name and id, repeated = OR
    res = search.run(conn, 1, "in:#random", False, 0, True)
    assert _ids(res) == ["1003", "1004"]
    res = search.run(conn, 1, "in:general in:11", False, 0, True)
    assert res["total"] == 6


def test_has_filters_and_or_repeats(tmp_path):
    conn = _seed(tmp_path)
    assert _ids(search.run(conn, 1, "has:link", False, 0, True)) == ["1002"]
    assert _ids(search.run(conn, 1, "has:embed", False, 0, True)) == []
    assert _ids(search.run(conn, 1, "has:file", False, 0, True)) == ["1001", "1002", "1003", "1004"]
    assert _ids(search.run(conn, 1, "has:image", False, 0, True)) == ["1001"]
    assert _ids(search.run(conn, 1, "has:video", False, 0, True)) == ["1002"]
    assert _ids(search.run(conn, 1, "has:sound", False, 0, True)) == ["1003"]
    # Repeated has: = OR
    assert _ids(search.run(conn, 1, "has:image has:sound", False, 0, True)) == ["1001", "1003"]


def test_dates_author_type_pinned_and_is_filters(tmp_path):
    conn = _seed(tmp_path)
    assert _ids(search.run(conn, 1, "before:2026-01-12", False, 0, True)) == ["1001", "1002"]
    assert _ids(search.run(conn, 1, "after:2026-01-13", False, 0, True)) == ["1005", "1006"]
    assert _ids(search.run(conn, 1, "during:2026-01-12", False, 0, True)) == ["1003"]
    assert _ids(search.run(conn, 1, "during:2026-01-10 during:2026-01-12", False, 0, True)) == ["1001", "1003"]

    assert _ids(search.run(conn, 1, "author_type:bot", False, 0, True)) == ["1003"]
    assert _ids(search.run(conn, 1, "author_type:user", False, 0, True)) == ["1001", "1002", "1004", "1005", "1006"]
    assert search.run(conn, 1, "author_type:user author_type:bot", False, 0, True)["total"] == 6

    assert _ids(search.run(conn, 1, "pinned:true", False, 0, True)) == ["1001"]
    assert _ids(search.run(conn, 1, "pinned:false", False, 0, True)) == ["1002", "1003", "1004", "1005", "1006"]

    assert _ids(search.run(conn, 1, "is:deleted", False, 0, True)) == ["1005"]
    assert _ids(search.run(conn, 1, "is:edited", False, 0, True)) == ["1006"]
    assert _ids(search.run(conn, 1, "is:deleted is:edited", False, 0, True)) == ["1005", "1006"]


def test_global_search_and_pagination(tmp_path):
    conn = _seed(tmp_path)
    # Global search (guild_id=None) sees message 1007 in guild 2 too
    res = search.run(conn, None, "Hello", False, 0, True)
    assert _ids(res) == ["1001", "1007"]

    # Seed 30 more messages to test 25-per-page pagination
    with conn:
        for i in range(30):
            store.upsert_message(
                conn,
                {
                    "id": 2000 + i,
                    "channel_id": 10,
                    "author_id": 100,
                    "content": f"paginated item {i:02d}",
                    "created_at": f"2026-02-01T00:{i:02d}:00.000Z",
                },
            )
    p0 = search.run(conn, 1, "paginated", False, 0, True)
    p1 = search.run(conn, 1, "paginated", False, 1, True)
    assert p0["total"] == 30
    assert len(p0["messages"]) == 25
    assert p0["hasMore"] is True
    assert len(p1["messages"]) == 5
    assert p1["hasMore"] is False
    assert p0["messages"][0]["id"] == "2000"
    assert p1["messages"][-1]["id"] == "2029"
