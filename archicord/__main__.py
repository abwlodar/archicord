"""archicord command line.

    archicord serve [--no-sync]         web ui + admin + sync of every account
    archicord sync                      one pass of every account and mirror, then exit
    archicord export <guild> [-o x.zip] portable snapshot of one server
    archicord export-dce <guild> [-o d] DiscordChatExporter-compatible json
    archicord import <x.zip>            unpack a snapshot into an empty data dir
    archicord remove-guild <guild>      drop a server and its unshared files
    archicord gc                        delete files nothing points at

the data directory is ARCHICORD_DATA (default ./data) or --data.
"""

import argparse
import asyncio
import logging
import os
from pathlib import Path


def serve(data: Path, host: str, port: int, readonly: bool, no_sync: bool) -> None:
    import uvicorn

    from . import db
    from .runner import Runner, commands
    from .web import create_app

    if not readonly:
        db.connect(data).close()  # create / migrate before anything reads it
    app = create_app(data, readonly=readonly)

    async def main():
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))
        tasks = [asyncio.create_task(server.serve())]
        if no_sync and not readonly:
            tasks.append(asyncio.create_task(commands(data)))
        elif not readonly:
            tasks.append(asyncio.create_task(Runner(data).run()))
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            t.result()

    asyncio.run(main())


def main() -> None:
    p = argparse.ArgumentParser(prog="archicord")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("ARCHICORD_DATA", "data")))
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--readonly", action="store_true", default=os.environ.get("ARCHICORD_READONLY") == "1",
                   help="browse a mounted archive or snapshot, no syncing, no admin writes")
    s.add_argument("--no-sync", action="store_true", default=os.environ.get("ARCHICORD_NO_SYNC") == "1",
                   help="web ui and the bot's commands only; collect with `archicord sync` (e.g. a daily cron job)")
    sub.add_parser("sync")
    e = sub.add_parser("export")
    e.add_argument("guild", type=int)
    e.add_argument("-o", "--out", type=Path)
    d = sub.add_parser("export-dce")
    d.add_argument("guild", type=int)
    d.add_argument("-o", "--out", type=Path)
    i = sub.add_parser("import")
    i.add_argument("zip", type=Path)
    r = sub.add_parser("remove-guild")
    r.add_argument("guild", type=int)
    sub.add_parser("gc")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "serve":
        serve(args.data, args.host, args.port, args.readonly, args.no_sync)
    elif args.cmd == "sync":
        from .runner import Runner
        asyncio.run(Runner(args.data).once())
    elif args.cmd == "export":
        from .exports import snapshot
        print(snapshot(args.data, args.guild, args.out or Path(f"{args.guild}.zip")))
    elif args.cmd == "export-dce":
        from .exports import export_dce
        print(export_dce(args.data, args.guild, args.out or Path("dce")))
    elif args.cmd == "import":
        from .exports import import_snapshot
        print(import_snapshot(args.zip, args.data))
    elif args.cmd in ("remove-guild", "gc"):
        from . import db, store
        from .blobs import BlobStore
        conn, blobs = db.connect(args.data), BlobStore(args.data)
        files, freed = store.remove_guild(conn, blobs, args.guild) if args.cmd == "remove-guild" else blobs.gc(conn)
        print(f"removed {files} files, {freed / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
