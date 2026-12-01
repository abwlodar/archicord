import threading
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from archicord import db, ingest, store
from archicord.blobs import BlobStore
from archicord.web import create_app


# Large snowflakes (> 2^53) to verify string serialization in JSON
GUILD_ID = 123456789012345678
DM_GUILD_ID = 987654321098765432
CAT_ID = 223456789012345670
CHAN_ID = 223456789012345671
FORUM_ID = 223456789012345672
THREAD_ID = 223456789012345673
DM_CHAN_ID = 223456789012345674
USER1_ID = 323456789012345671
USER2_ID = 323456789012345672
ROLE_ID = 423456789012345671
MSG1_ID = 523456789012345671
MSG2_ID = 523456789012345672
MSG3_ID = 523456789012345673


def _seed_archive(data_dir: Path):
    conn = db.connect(data_dir)
    blobs = BlobStore(data_dir)

    icon_sha = blobs.put_bytes(conn, b"guild-icon", "image/png")
    av1_sha = blobs.put_bytes(conn, b"avatar-old", "image/png")
    av2_sha = blobs.put_bytes(conn, b"avatar-new", "image/webp")
    att_sha = blobs.put_bytes(conn, b"photo-bytes", "image/jpeg")

    with conn:
        ingest.save_guild(conn, {"id": str(GUILD_ID), "name": "Main Server", "owner_id": str(USER1_ID)})
        conn.execute("update guilds set icon_sha256 = ? where id = ?", (icon_sha, GUILD_ID))
        ingest.save_guild(conn, {"id": str(DM_GUILD_ID), "name": "Direct Messages", "owner_id": str(DM_GUILD_ID)}, is_dm=True)

        ingest.save_role(conn, GUILD_ID, {"id": str(ROLE_ID), "name": "Admins", "color": 0xE74C3C, "position": 10})

        ingest.save_channel(conn, {"id": str(CAT_ID), "guild_id": str(GUILD_ID), "name": "Text", "type": ingest.CATEGORY, "position": 0})
        ingest.save_channel(conn, {"id": str(CHAN_ID), "guild_id": str(GUILD_ID), "parent_id": str(CAT_ID), "name": "general", "type": ingest.TEXT, "topic": "welcome", "position": 1})
        ingest.save_channel(conn, {"id": str(FORUM_ID), "guild_id": str(GUILD_ID), "parent_id": str(CAT_ID), "name": "help-forum", "type": ingest.FORUM, "position": 2})
        ingest.save_channel(
            conn,
            {
                "id": str(THREAD_ID),
                "guild_id": str(GUILD_ID),
                "parent_id": str(FORUM_ID),
                "name": "how-to-install",
                "type": ingest.PUBLIC_THREAD,
                "thread_metadata": {"archived": True},
            },
        )
        ingest.save_channel(
            conn,
            {
                "id": str(DM_CHAN_ID),
                "type": ingest.DM,
                "recipients": [{"id": str(USER2_ID), "username": "bob", "global_name": "Bob"}],
            },
            guild_id=DM_GUILD_ID,
        )

        # Users with avatar history, profile bio & nitro, and nickname history
        store.upsert_user(conn, {"id": USER1_ID, "username": "alice", "global_name": "Alice", "avatar_hash": "h1", "created_at": "2020-01-01T00:00:00.000Z"}, av1_sha)
        store.upsert_user(conn, {"id": USER1_ID, "username": "alice", "global_name": "Alice", "avatar_hash": "h2", "created_at": "2020-01-01T00:00:00.000Z"}, av2_sha)
        ingest.save_profile(conn, USER1_ID, {"user": {"bio": "Hello bio"}, "premium_type": 2, "premium_since": "2023-05-01T00:00:00Z"})
        store.upsert_user(conn, {"id": USER2_ID, "username": "bob", "global_name": "Bob", "avatar_hash": "b1", "created_at": "2021-01-01T00:00:00.000Z"}, av1_sha)
        store.upsert_user(conn, {"id": DM_GUILD_ID, "username": "me", "global_name": "Me"})

        store.upsert_member(conn, GUILD_ID, USER1_ID, "OldNick", "2024-01-01T00:00:00.000Z", [ROLE_ID])
        store.upsert_member(conn, GUILD_ID, USER1_ID, "NewNick", "2024-01-01T00:00:00.000Z", [ROLE_ID])
        store.upsert_member(conn, GUILD_ID, USER2_ID, None, "2024-02-01T00:00:00.000Z", [])

        # Messages: normal, edited (two versions), deleted, with cached + uncached attachments
        store.upsert_message(
            conn,
            {
                "id": MSG1_ID,
                "channel_id": CHAN_ID,
                "author_id": USER1_ID,
                "content": "version 1",
                "created_at": "2026-01-01T10:00:00.000Z",
            },
        )
        store.upsert_message(
            conn,
            {
                "id": MSG1_ID,
                "channel_id": CHAN_ID,
                "author_id": USER1_ID,
                "content": "version 2",
                "created_at": "2026-01-01T10:00:00.000Z",
                "edited_at": "2026-01-01T10:01:00.000Z",
            },
        )
        store.upsert_message(
            conn,
            {
                "id": MSG1_ID,
                "channel_id": CHAN_ID,
                "author_id": USER1_ID,
                "content": "version 3",
                "created_at": "2026-01-01T10:00:00.000Z",
                "edited_at": "2026-01-01T10:02:00.000Z",
            },
        )
        store.upsert_message(
            conn,
            {
                "id": MSG2_ID,
                "channel_id": CHAN_ID,
                "author_id": USER2_ID,
                "content": "removed text",
                "created_at": "2026-01-01T10:05:00.000Z",
                "reply_to": MSG1_ID,
            },
        )
        store.mark_deleted(conn, MSG2_ID, "2026-01-01T10:06:00.000Z")
        store.upsert_message(
            conn,
            {
                "id": MSG3_ID,
                "channel_id": DM_CHAN_ID,
                "author_id": USER2_ID,
                "content": "dm hello",
                "created_at": "2026-01-02T10:00:00.000Z",
            },
        )

        # One downloaded attachment and one failed attachment with a CDN url that must NOT be leaked
        conn.execute(
            "insert into attachments (id, message_id, filename, content_type, size, url, sha256, status) values "
            "(701, ?, 'photo.jpg', 'image/jpeg', 11, 'https://cdn.discordapp.com/old1', ?, 'done'), "
            "(702, ?, 'missing.bin', 'application/octet-stream', 99, 'https://cdn.discordapp.com/old2', null, 'failed')",
            (MSG1_ID, att_sha, MSG1_ID),
        )
        conn.execute("insert into reactions (message_id, emoji, count) values (?, '👍', 3)", (MSG1_ID,))
    conn.close()
    return {"icon_sha": icon_sha, "av1_sha": av1_sha, "av2_sha": av2_sha, "att_sha": att_sha}


def test_browser_endpoints_blobs_and_string_ids(tmp_path):
    shas = _seed_archive(tmp_path)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        # Bootstrap separates servers and DMs
        boot = client.get("/api/bootstrap").json()
        assert boot["readonly"] is False
        assert [g["id"] for g in boot["guilds"]] == [str(GUILD_ID)]
        assert [g["id"] for g in boot["dmGuilds"]] == [str(DM_GUILD_ID)]
        assert boot["guilds"][0]["iconUrl"] == f"/api/blob/{shas['icon_sha']}"

        # Home stats
        home = client.get("/api/home").json()
        assert home["stats"]["guilds"] == 1
        assert home["stats"]["messages"] == 3

        # Guild details include forum + archived thread under parent
        guild = client.get(f"/api/guilds/{GUILD_ID}").json()
        assert guild["id"] == str(GUILD_ID)
        by_id = {c["id"]: c for c in guild["channels"]}
        assert by_id[str(THREAD_ID)]["parentId"] == str(FORUM_ID)
        assert by_id[str(THREAD_ID)]["archived"] is True
        assert guild["roles"][0]["color"] == "#e74c3c"

        # DMs endpoint uses local recipient avatar blob, no CDN links
        dms = client.get("/api/dms").json()
        assert len(dms["groups"]) == 1
        conv = dms["groups"][0]["conversations"][0]
        assert conv["id"] == str(DM_CHAN_ID)
        assert conv["iconUrl"] == f"/api/blob/{shas['av1_sha']}"

        # Messages: versions oldest first, deletedAt, attachments (blob or null, never CDN)
        res = client.get(f"/api/channels/{CHAN_ID}/messages").json()
        assert res["total"] == 2
        m1, m2 = res["messages"]
        assert m1["id"] == str(MSG1_ID)
        assert m1["content"] == "version 3"
        assert [v["content"] for v in m1["versions"]] == ["version 1", "version 2"]
        assert m1["deletedAt"] is None
        assert m1["author"]["color"] == "#e74c3c"
        assert m1["attachments"][0]["url"] == f"/api/blob/{shas['att_sha']}"
        assert m1["attachments"][1]["url"] is None  # no CDN fallback!
        assert m1["reactions"] == [{"emote": "👍", "count": 3}]

        assert m2["id"] == str(MSG2_ID)
        assert m2["deletedAt"] == "2026-01-01T10:06:00.000Z"
        assert m2["replyTo"]["id"] == str(MSG1_ID)

        # Around / before / after paging
        around = client.get(f"/api/channels/{CHAN_ID}/messages?around={MSG1_ID}").json()
        assert [m["id"] for m in around["messages"]] == [str(MSG1_ID), str(MSG2_ID)]
        before = client.get(f"/api/channels/{CHAN_ID}/messages?before={MSG2_ID}").json()
        assert [m["id"] for m in before["messages"]] == [str(MSG1_ID)]
        after = client.get(f"/api/channels/{CHAN_ID}/messages?after={MSG1_ID}").json()
        assert [m["id"] for m in after["messages"]] == [str(MSG2_ID)]

        # Blob serving + validation
        blob_res = client.get(f"/api/blob/{shas['att_sha']}")
        assert blob_res.status_code == 200
        assert blob_res.content == b"photo-bytes"
        assert blob_res.headers["content-type"].startswith("image/jpeg")
        assert client.get("/api/blob/not-a-sha").status_code == 400
        assert client.get("/api/blob/" + "0" * 64).status_code == 404

        # Users, members, profile popout
        users = client.get("/api/users?nitro=true").json()
        assert [u["id"] for u in users["users"]] == [str(USER1_ID)]
        assert users["users"][0]["nitro"] == "Nitro"

        members = client.get(f"/api/guilds/{GUILD_ID}/members?role={ROLE_ID}").json()
        assert [m["userId"] for m in members["members"]] == [str(USER1_ID)]

        prof = client.get(f"/api/users/{USER1_ID}/profile?guildId={GUILD_ID}").json()
        assert prof["bio"] == "Hello bio"
        assert prof["nitro"] == "Nitro"
        assert prof["nitroSince"] == "2023-05-01T00:00:00.000Z"
        assert prof["bannerColor"] == "#e74c3c"
        assert len(prof["avatars"]) == 2
        assert {n["nickname"] for n in prof["nicknames"]} == {"OldNick", "NewNick"}

        # Search endpoint
        sr = client.get(f"/api/guilds/{GUILD_ID}/search?q=is:deleted").json()
        assert [m["id"] for m in sr["messages"]] == [str(MSG2_ID)]


def wait_job(client, job_id, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/admin/jobs").json()["jobs"] if j["id"] == job_id)
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_admin_accounts_guilds_settings_mirrors_and_exports(tmp_path):
    shas = _seed_archive(tmp_path)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        # Accounts CRUD + secret never leaked
        created = client.post("/api/admin/accounts", json={"kind": "bot", "token": "super-secret-token"})
        assert created.status_code == 200
        acc = created.json()
        assert "token" not in acc
        assert acc["kind"] == "bot"
        assert acc["defaultIntervalMin"] == 5
        aid = acc["id"]

        # Duplicate token rejected
        assert client.post("/api/admin/accounts", json={"kind": "bot", "token": "super-secret-token"}).status_code == 409

        # List accounts never leaks token
        listed = client.get("/api/admin/accounts").json()["accounts"]
        assert len(listed) == 1
        assert "token" not in listed[0]

        # Set sync_interval_min and reset back to null
        patched = client.patch(f"/api/admin/accounts/{aid}", json={"syncIntervalMin": 12}).json()
        assert patched["syncIntervalMin"] == 12
        patched_null = client.patch(f"/api/admin/accounts/{aid}", json={"syncIntervalMin": None}).json()
        assert patched_null["syncIntervalMin"] is None

        # Seed account_guilds, account_channels, sync_state, last_sync_at, mirrors
        with app.state.conn:
            app.state.conn.execute("update accounts set last_sync_at = '2026-01-01T00:00:00.000Z' where id = ?", (int(aid),))
            app.state.conn.execute(
                "insert into account_guilds (account_id, guild_id, name, member_count, is_dm, messages, members) "
                "values (?, ?, 'Main Server', 42, 0, 0, 0)",
                (int(aid), GUILD_ID),
            )
            app.state.conn.execute(
                "insert into account_channels (account_id, channel_id, guild_id, name, category, enabled, priority) "
                "values (?, ?, ?, 'general', 'Text', 1, 0)",
                (int(aid), CHAN_ID, GUILD_ID),
            )
            app.state.conn.execute(
                "insert into sync_state (channel_id, oldest_id, newest_id, complete, error, updated_at) "
                "values (?, ?, ?, 1, null, '2026-01-01T12:00:00.000Z')",
                (CHAN_ID, MSG1_ID, MSG2_ID),
            )
            app.state.conn.execute(
                "insert into mirrors (source_channel_id, dest_channel_id, webhook_id, webhook_token, created_at) "
                "values (?, ?, 999, 'secret-webhook', '2026-01-01T00:00:00.000Z')",
                (CHAN_ID, THREAD_ID),
            )

        # Sync now clears last_sync_at
        assert client.post(f"/api/admin/accounts/{aid}/sync").status_code == 200
        assert client.get("/api/admin/accounts").json()["accounts"][0]["lastSyncAt"] is None

        # Toggle account_guilds and account_channels
        assert client.patch(f"/api/admin/accounts/{aid}/guilds/{GUILD_ID}", json={"messages": True, "members": True}).status_code == 200
        assert client.patch(f"/api/admin/accounts/{aid}/channels/{CHAN_ID}", json={"enabled": False, "priority": True}).status_code == 200
        detail = client.get(f"/api/admin/accounts/{aid}").json()
        ag = detail["guilds"][0]
        assert ag["messages"] is True and ag["members"] is True
        ac = ag["channels"][0]
        assert ac["enabled"] is False and ac["priority"] is True
        assert ac["messageCount"] == 2
        assert ac["sync"]["complete"] is True
        assert ac["sync"]["oldestId"] == str(MSG1_ID)

        # Bulk channel toggle
        assert client.patch(f"/api/admin/accounts/{aid}/guilds/{GUILD_ID}/channels", json={"enabled": True}).status_code == 200
        assert client.get(f"/api/admin/accounts/{aid}").json()["guilds"][0]["channels"][0]["enabled"] is True

        # Settings defaults + update
        s0 = client.get("/api/admin/settings").json()["settings"]
        assert s0 == {"max_file_size": 104857600, "recheck_pages": 1, "mirror_interval_s": 60, "profile_delay_s": 3, "request_delay_s": 0,
                      "report_channel_id": "", "report_interval_h": 24, "admin_user_ids": ""}
        s1 = client.patch("/api/admin/settings", json={"recheck_pages": 3, "mirror_interval_s": 30}).json()["settings"]
        assert s1["recheck_pages"] == 3 and s1["mirror_interval_s"] == 30
        assert client.patch("/api/admin/settings", json={"unknown_key": 1}).status_code == 400
        s2 = client.patch("/api/admin/settings", json={"admin_user_ids": " 111, 222 "}).json()["settings"]
        assert s2["admin_user_ids"] == "111,222"
        assert client.patch("/api/admin/settings", json={"admin_user_ids": "abc"}).status_code == 400

        # Mirrors list (no webhook_token) + delete
        mirrors = client.get("/api/admin/mirrors").json()["mirrors"]
        assert len(mirrors) == 1
        assert mirrors[0]["sourceChannelName"] == "general"
        assert mirrors[0]["destChannelName"] == "how-to-install"
        assert "webhook_token" not in mirrors[0] and "webhookToken" not in mirrors[0]
        assert client.delete(f"/api/admin/mirrors/{mirrors[0]['id']}").status_code == 200
        assert client.get("/api/admin/mirrors").json()["mirrors"] == []

        # Exports (real archicord.exports.snapshot and export_dce)
        res = client.post("/api/admin/exports/snapshot", json={"guildId": str(GUILD_ID)})
        assert res.status_code == 202 and res.json()["job"]["state"] == "running"
        snap = wait_job(client, res.json()["job"]["id"])
        assert snap["state"] == "done" and snap["filename"].endswith(".zip") and snap["size"] > 0

        res = client.post("/api/admin/exports/dce", json={"guildId": str(GUILD_ID)})
        dce = wait_job(client, res.json()["job"]["id"])
        assert dce["state"] == "done" and dce["filename"].endswith(".zip") and dce["size"] > 0

        exp_list = client.get("/api/admin/exports").json()["files"]
        assert {f["filename"] for f in exp_list} == {snap["filename"], dce["filename"]}

        dl = client.get(f"/api/admin/exports/{snap['filename']}")
        assert dl.status_code == 200 and dl.content.startswith(b"PK")

        with zipfile.ZipFile(tmp_path / "exports" / snap["filename"]) as zf:
            names = set(zf.namelist())
            assert "archicord.json" in names and "archicord.db" in names

        with zipfile.ZipFile(tmp_path / "exports" / dce["filename"]) as zf:
            assert any(n.endswith(".json") for n in zf.namelist())

        # Delete export + delete account
        assert client.delete(f"/api/admin/exports/{snap['filename']}").status_code == 200
        assert client.delete(f"/api/admin/accounts/{aid}").status_code == 200

        # Admin guilds list & remove_guild with blob GC
        aguilds = {g["id"]: g for g in client.get("/api/admin/guilds").json()["guilds"]}
        assert aguilds[str(GUILD_ID)]["messageCount"] == 2
        assert aguilds[str(GUILD_ID)]["attachmentCount"] == 2
        assert aguilds[str(GUILD_ID)]["blobBytes"] == len(b"guild-icon") + len(b"photo-bytes")

        rm = client.delete(f"/api/admin/guilds/{GUILD_ID}").json()
        assert rm["ok"] is True and rm["gcFiles"] >= 2
        assert not BlobStore(tmp_path).exists(shas["att_sha"])
        assert not BlobStore(tmp_path).exists(shas["icon_sha"])


def test_readonly_mode_and_spa_static_serving(tmp_path, monkeypatch):
    _seed_archive(tmp_path)
    ui_dir = tmp_path / "dist"
    (ui_dir / "assets").mkdir(parents=True)
    (ui_dir / "index.html").write_text("<html>archicord-spa</html>")
    (ui_dir / "assets" / "app.js").write_text("console.log('ok');")
    monkeypatch.setenv("ARCHICORD_UI_DIR", str(ui_dir))

    app = create_app(tmp_path, readonly=True)
    with TestClient(app) as client:
        assert client.get("/api/bootstrap").json()["readonly"] is True
        assert client.get(f"/api/guilds/{GUILD_ID}").status_code == 200

        # Admin writes are all 403 in readonly mode
        assert client.post("/api/admin/accounts", json={"kind": "bot", "token": "t"}).status_code == 403
        assert client.patch("/api/admin/accounts/1", json={"syncIntervalMin": 5}).status_code == 403
        assert client.delete("/api/admin/accounts/1").status_code == 403
        assert client.post("/api/admin/accounts/1/sync").status_code == 403
        assert client.patch(f"/api/admin/accounts/1/guilds/{GUILD_ID}", json={"messages": True}).status_code == 403
        assert client.patch(f"/api/admin/accounts/1/channels/{CHAN_ID}", json={"enabled": True}).status_code == 403
        assert client.delete(f"/api/admin/guilds/{GUILD_ID}").status_code == 403
        assert client.patch("/api/admin/settings", json={"recheck_pages": 2}).status_code == 403
        assert client.delete("/api/admin/mirrors/1").status_code == 403
        assert client.post("/api/admin/exports/snapshot", json={"guildId": str(GUILD_ID)}).status_code == 403
        assert client.post("/api/admin/exports/dce", json={"guildId": str(GUILD_ID)}).status_code == 403

        # Static assets and SPA fallback
        assert client.get("/assets/app.js").text == "console.log('ok');"
        assert "archicord-spa" in client.get("/guild/123").text
        assert "archicord-spa" in client.get("/admin").text
        assert client.get("/api/nonexistent").status_code == 404


def test_remove_guild_waits_for_running_snapshot(tmp_path, monkeypatch):
    from archicord import exports

    data = tmp_path
    conn = db.connect(data)
    with conn:
        conn.execute("insert into guilds (id, name, created_at) values (?, 'g', 'now')", (GUILD_ID,))
    release = threading.Event()

    def slow_snapshot(data_dir, gid, out):
        release.wait(10)
        raise RuntimeError("guild vanished")

    monkeypatch.setattr(exports, "snapshot", slow_snapshot)
    with TestClient(create_app(data)) as client:
        job = client.post("/api/admin/exports/snapshot", json={"guildId": str(GUILD_ID)}).json()["job"]
        assert client.post("/api/admin/exports/snapshot", json={"guildId": str(GUILD_ID)}).status_code == 409
        res = client.delete(f"/api/admin/guilds/{GUILD_ID}")
        assert res.status_code == 409 and "still being made" in res.json()["detail"]
        assert client.delete(f"/api/admin/guilds/{GUILD_ID}?force=true").status_code == 200
        release.set()
        failed = wait_job(client, job["id"])
        assert failed["state"] == "failed" and "vanished" in failed["error"]
        assert client.get("/api/admin/exports").json()["files"] == []


def test_blob_headers_never_render_script(tmp_path):
    conn = db.connect(tmp_path)
    blobs = BlobStore(tmp_path)
    png = blobs.put_bytes(conn, b"\x89PNG\r\n\x1a\n", "image/png")
    svg = blobs.put_bytes(conn, b"<svg onload=alert(1)/>", "image/svg+xml")
    html = blobs.put_bytes(conn, b"<script>alert(1)</script>", "text/html; charset=utf-8")
    icon = blobs.put_bytes(conn, b"GIF89a....", None)  # old server icons have no content type
    conn.close()
    with TestClient(create_app(tmp_path)) as client:
        r = client.get(f"/api/blob/{png}")
        assert r.headers["content-type"] == "image/png" and "content-disposition" not in r.headers
        assert client.get(f"/api/blob/{icon}").headers["content-type"] == "image/gif"
        for sha in (svg, html):
            r = client.get(f"/api/blob/{sha}")
            assert r.headers["content-type"] == "application/octet-stream"
            assert r.headers["content-disposition"] == "attachment"
            assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"


def test_odd_ids_are_rejected_not_500(tmp_path):
    db.connect(tmp_path).close()
    huge = "9" * 30
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/guilds/²").status_code == 404
        assert client.get(f"/api/guilds/{huge}").status_code == 404
        assert client.get("/api/users", params={"q": "²"}).status_code == 200
        assert client.get("/api/users", params={"q": huge}).status_code == 200
        assert client.get("/api/search", params={"q": f"from:² from:{huge}"}).status_code == 200
        assert client.patch("/api/admin/settings", json={"admin_user_ids": "²"}).status_code == 400
        assert client.patch("/api/admin/settings", json={"max_file_size": int(huge)}).status_code == 400
        assert client.get("/favicon.ico").status_code == 404


def test_slow_search_does_not_hold_up_other_requests(tmp_path, monkeypatch):
    from archicord import search
    db.connect(tmp_path).close()
    release = threading.Event()

    def slow_run(conn, *a, **kw):
        conn.execute("select count(*) from messages").fetchone()
        release.wait(10)  # a search over millions of messages
        return {"total": 0, "hasMore": False, "page": 0, "channelNames": {}, "messages": [], "error": None}

    monkeypatch.setattr(search, "run", slow_run)
    with TestClient(create_app(tmp_path)) as client:
        t = threading.Thread(target=client.get, args=("/api/search?q=x",))
        t.start()
        time.sleep(0.3)
        start = time.monotonic()
        assert client.get("/api/bootstrap").status_code == 200
        assert time.monotonic() - start < 2
        release.set()
        t.join()


def test_attachments_switches_in_admin(tmp_path):
    conn = db.connect(tmp_path)
    with conn:
        conn.execute("insert into accounts (id, kind, token) values (1, 'bot', 't')")
        conn.execute("insert into account_guilds (account_id, guild_id, name) values (1, 10, 'G')")
        conn.execute("insert into account_channels (account_id, channel_id, guild_id, name) values (1, 20, 10, 'c')")
    conn.close()
    with TestClient(create_app(tmp_path)) as client:
        g = client.get("/api/admin/accounts/1").json()["guilds"][0]
        assert g["attachments"] is True and g["channels"][0]["attachments"] is True
        assert client.patch("/api/admin/accounts/1/guilds/10", json={"attachments": False}).status_code == 200
        assert client.patch("/api/admin/accounts/1/channels/20", json={"attachments": False}).status_code == 200
        g = client.get("/api/admin/accounts/1").json()["guilds"][0]
        assert g["attachments"] is False and g["channels"][0]["attachments"] is False
