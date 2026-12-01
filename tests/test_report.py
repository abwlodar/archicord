import asyncio
import json

from archicord import db, report, store


def test_report_off_first_then_diff(tmp_path):
    conn = db.connect(tmp_path)
    assert not report.due(conn)
    db.set_setting(conn, "report_channel_id", "42")
    sent = []

    class Bot:
        async def request(self, method, path, route=None, json=None, **kw):
            sent.append((path, json))

    assert asyncio.run(report.post_if_due(conn, Bot()))
    assert "First report" in sent[0][1]["embeds"][0]["description"]
    assert not asyncio.run(report.post_if_due(conn, Bot()))  # not due again for 24 h
    with conn:
        conn.execute("insert into guilds (id, name) values (1, 'g')")
        conn.execute("insert into channels (id, guild_id, name, type) values (2, 1, 'c', 0)")
        store.upsert_message(conn, {"id": 3, "channel_id": 2, "author_id": 4, "content": "x",
                                    "created_at": "2026-01-01T00:00:00.000Z"})
    last = json.loads(db.get_setting(conn, "report_last"))
    last["at"] = "2020-01-01T00:00:00.000Z"
    db.set_setting(conn, "report_last", json.dumps(last))
    assert asyncio.run(report.post_if_due(conn, Bot()))
    assert sent[1][0] == "/channels/42/messages"
    assert "**+1**" in sent[1][1]["embeds"][0]["fields"][0]["value"]
