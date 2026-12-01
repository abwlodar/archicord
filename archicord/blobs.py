"""Content-addressed file store.

Every file (attachment, avatar, icon) is stored once, under the sha-256 of its
bytes: blobs/ab/cd/abcd…. The database only ever holds the hash, never a path,
so the data directory can be moved, zipped or mounted anywhere.
"""

import hashlib
import os
import sqlite3
import tempfile
from collections.abc import AsyncIterable, Iterable
from pathlib import Path

from .db import now

# every column that points at a blob; gc keeps whatever any of them reference
REFERENCES = [
    ("attachments", "sha256"),
    ("users", "avatar_sha256"),
    ("avatar_history", "avatar_sha256"),
    ("guilds", "icon_sha256"),
    ("channels", "icon_sha256"),
    ("accounts", "avatar_sha256"),
    ("message_media", "sha256"),
]


class TooLarge(Exception):
    pass


class BlobStore:
    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir) / "blobs"
        self.tmp = Path(data_dir) / "tmp"

    def path(self, sha256: str) -> Path:
        return self.root / sha256[:2] / sha256[2:4] / sha256

    def exists(self, sha256: str) -> bool:
        return self.path(sha256).is_file()

    def _commit(self, conn: sqlite3.Connection, tmp_path: Path, sha256: str, size: int,
                content_type: str | None) -> str:
        final = self.path(sha256)
        if final.exists():
            tmp_path.unlink()  # same bytes already stored: this is the dedup
        else:
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, final)
        with conn:
            conn.execute("insert into blobs (sha256, size, content_type, created_at) values (?, ?, ?, ?) "
                         "on conflict (sha256) do nothing", (sha256, size, content_type, now()))
        return sha256

    def _tempfile(self):
        self.tmp.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.tmp)
        return os.fdopen(fd, "wb"), Path(name)

    def put_bytes(self, conn: sqlite3.Connection, data: bytes, content_type: str | None = None) -> str:
        return self.put_chunks(conn, [data], content_type)

    def put_chunks(self, conn: sqlite3.Connection, chunks: Iterable[bytes], content_type: str | None = None,
                   max_size: int | None = None) -> str:
        sha, size = hashlib.sha256(), 0
        f, tmp_path = self._tempfile()
        try:
            with f:
                for chunk in chunks:
                    size += len(chunk)
                    if max_size is not None and size > max_size:
                        raise TooLarge(f"larger than {max_size} bytes")
                    sha.update(chunk)
                    f.write(chunk)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return self._commit(conn, tmp_path, sha.hexdigest(), size, content_type)

    async def put_stream(self, conn: sqlite3.Connection, chunks: AsyncIterable[bytes],
                         content_type: str | None = None, max_size: int | None = None) -> str:
        sha, size = hashlib.sha256(), 0
        f, tmp_path = self._tempfile()
        try:
            with f:
                async for chunk in chunks:
                    size += len(chunk)
                    if max_size is not None and size > max_size:
                        raise TooLarge(f"larger than {max_size} bytes")
                    sha.update(chunk)
                    f.write(chunk)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return self._commit(conn, tmp_path, sha.hexdigest(), size, content_type)

    def put_file(self, conn: sqlite3.Connection, source: str | Path, content_type: str | None = None,
                 link: bool = True) -> str:
        """Import an existing file. With link=True (same filesystem) it is hardlinked,
        so importing an old archive costs no extra disk space."""
        source = Path(source)
        sha = hashlib.sha256()
        with open(source, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                sha.update(chunk)
        digest, size = sha.hexdigest(), source.stat().st_size
        final = self.path(digest)
        if not final.exists():
            final.parent.mkdir(parents=True, exist_ok=True)
            try:
                if not link:
                    raise OSError
                os.link(source, final)
            except OSError:
                f, tmp_path = self._tempfile()
                with f, open(source, "rb") as src:
                    for chunk in iter(lambda: src.read(1 << 20), b""):
                        f.write(chunk)
                os.replace(tmp_path, final)
        with conn:
            conn.execute("insert into blobs (sha256, size, content_type, created_at) values (?, ?, ?, ?) "
                         "on conflict (sha256) do nothing", (digest, size, content_type, now()))
        return digest

    def referenced(self, conn: sqlite3.Connection) -> set[str]:
        union = " union ".join(f"select {col} from {table} where {col} is not null" for table, col in REFERENCES)
        return {row[0] for row in conn.execute(union)}

    def gc(self, conn: sqlite3.Connection) -> tuple[int, int]:
        """Delete blobs nothing points at (after removing a server). Returns (files, bytes)."""
        keep = self.referenced(conn)
        files = freed = 0
        for sha, size in conn.execute("select sha256, size from blobs").fetchall():
            if sha in keep:
                continue
            self.path(sha).unlink(missing_ok=True)
            with conn:
                conn.execute("delete from blobs where sha256 = ?", (sha,))
            files += 1
            freed += size
        return files, freed
