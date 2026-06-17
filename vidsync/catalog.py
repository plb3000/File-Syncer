from __future__ import annotations

import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class FileEntry:
    drive: str
    relpath: str
    name: str
    size: int
    mtime: float
    sha256: str | None = None
    last_seen: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class Catalog:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS files (
                    drive TEXT NOT NULL,
                    relpath TEXT NOT NULL,
                    name TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    sha256 TEXT NULL,
                    last_seen REAL NOT NULL,
                    PRIMARY KEY (drive, relpath)
                );

                CREATE INDEX IF NOT EXISTS idx_files_name_size
                    ON files (name, size);

                CREATE INDEX IF NOT EXISTS idx_files_drive_hash
                    ON files (drive, sha256)
                    WHERE sha256 IS NOT NULL;
                """
            )

    def upsert_file(self, entry: FileEntry) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO files (drive, relpath, name, size, mtime, sha256, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(drive, relpath) DO UPDATE SET
                    name = excluded.name,
                    size = excluded.size,
                    mtime = excluded.mtime,
                    sha256 = CASE
                        WHEN files.size = excluded.size
                         AND ABS(files.mtime - excluded.mtime) < 0.000001
                        THEN COALESCE(excluded.sha256, files.sha256)
                        ELSE excluded.sha256
                    END,
                    last_seen = excluded.last_seen
                """,
                (
                    entry.drive,
                    entry.relpath,
                    entry.name,
                    entry.size,
                    entry.mtime,
                    entry.sha256,
                    entry.last_seen or time.time(),
                ),
            )

    def upsert_many(self, entries: Iterable[FileEntry]) -> None:
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO files (drive, relpath, name, size, mtime, sha256, last_seen)
                VALUES (:drive, :relpath, :name, :size, :mtime, :sha256, :last_seen)
                ON CONFLICT(drive, relpath) DO UPDATE SET
                    name = excluded.name,
                    size = excluded.size,
                    mtime = excluded.mtime,
                    sha256 = CASE
                        WHEN files.size = excluded.size
                         AND ABS(files.mtime - excluded.mtime) < 0.000001
                        THEN COALESCE(excluded.sha256, files.sha256)
                        ELSE excluded.sha256
                    END,
                    last_seen = excluded.last_seen
                """,
                [asdict(entry) for entry in entries],
            )

    def update_hash(self, drive: str, relpath: str, size: int, mtime: float, sha256: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE files
                   SET sha256 = ?
                 WHERE drive = ?
                   AND relpath = ?
                   AND size = ?
                   AND ABS(mtime - ?) < 0.000001
                """,
                (sha256, drive, relpath, size, mtime),
            )
            return cursor.rowcount == 1

    def remove_missing(self, drive: str, scan_started: float) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM files WHERE drive = ? AND last_seen < ?",
                (drive, scan_started),
            )
            return cursor.rowcount

    def list_files(self, drive: str | None = None) -> list[FileEntry]:
        sql = "SELECT drive, relpath, name, size, mtime, sha256, last_seen FROM files"
        params: tuple[object, ...] = ()
        if drive:
            sql += " WHERE drive = ?"
            params = (drive,)
        sql += " ORDER BY drive, relpath"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_entry(row) for row in rows]

    def get_file(self, drive: str, relpath: str) -> FileEntry | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT drive, relpath, name, size, mtime, sha256, last_seen
                  FROM files
                 WHERE drive = ? AND relpath = ?
                """,
                (drive, relpath),
            ).fetchone()
        return _row_to_entry(row) if row else None

    def drive_stats(self) -> dict[str, dict[str, float | int | None]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT drive,
                       COUNT(*) AS file_count,
                       COALESCE(SUM(size), 0) AS total_size,
                       MAX(last_seen) AS last_seen
                  FROM files
                 GROUP BY drive
                """
            ).fetchall()
        return {
            row["drive"]: {
                "file_count": int(row["file_count"]),
                "total_size": int(row["total_size"]),
                "last_seen": row["last_seen"],
            }
            for row in rows
        }

    def clear(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM files")


def _row_to_entry(row: sqlite3.Row) -> FileEntry:
    return FileEntry(
        drive=str(row["drive"]),
        relpath=str(row["relpath"]),
        name=str(row["name"]),
        size=int(row["size"]),
        mtime=float(row["mtime"]),
        sha256=row["sha256"],
        last_seen=float(row["last_seen"]),
    )
