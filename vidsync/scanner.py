from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .catalog import Catalog, FileEntry
from .hashing import sha256_file


ProgressCallback = Callable[[dict[str, object]], None]
CancelCallback = Callable[[], bool]


@dataclass(frozen=True)
class ScanResult:
    drive: str
    root: str
    files: int
    total_size: int
    hashed: int
    errors: list[str]
    started_at: float
    finished_at: float
    removed_missing: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def scan_drive(
    drive: str,
    root: str | Path,
    extensions: set[str],
    catalog: Catalog,
    *,
    with_hash: bool = False,
    exclude_dirs: set[str] | None = None,
    should_cancel: CancelCallback | None = None,
    progress: ProgressCallback | None = None,
) -> ScanResult:
    root_path = Path(root).expanduser().resolve(strict=False)
    if not root_path.exists() or not root_path.is_dir():
        raise FileNotFoundError(f"Laufwerkspfad nicht erreichbar: {root_path}")

    started_at = time.time()
    files = 0
    total_size = 0
    hashed = 0
    errors: list[str] = []
    excluded = {name.casefold() for name in (exclude_dirs or set())}

    _emit(progress, drive=drive, phase="scan", files=0, total_size=0, hashed=0)

    for dirpath, dirnames, filenames in os.walk(root_path):
        if should_cancel and should_cancel():
            break
        if excluded:
            dirnames[:] = [name for name in dirnames if name.casefold() not in excluded]
        for filename in filenames:
            if should_cancel and should_cancel():
                break
            path = Path(dirpath) / filename
            if extensions and path.suffix.lower() not in extensions:
                continue

            try:
                stat = path.stat()
                relpath = path.relative_to(root_path).as_posix()
            except OSError as exc:
                errors.append(f"{path}: {exc}")
                continue

            entry = FileEntry(
                drive=drive,
                relpath=relpath,
                name=path.name,
                size=stat.st_size,
                mtime=stat.st_mtime,
                sha256=None,
                last_seen=started_at,
            )
            catalog.upsert_file(entry)
            files += 1
            total_size += stat.st_size

            if with_hash:
                try:
                    digest = sha256_file(path)
                    if catalog.update_hash(drive, relpath, stat.st_size, stat.st_mtime, digest):
                        hashed += 1
                except OSError as exc:
                    errors.append(f"{path}: {exc}")

            if files == 1 or files % 25 == 0:
                elapsed = max(time.time() - started_at, 0.001)
                _emit(
                    progress,
                    drive=drive,
                    phase="hash" if with_hash else "scan",
                    files=files,
                    total_size=total_size,
                    hashed=hashed,
                    elapsed_seconds=elapsed,
                    files_per_second=files / elapsed,
                    current=relpath,
                )

    removed_missing = catalog.remove_missing(drive, started_at)
    finished_at = time.time()
    _emit(
        progress,
        drive=drive,
        phase="done",
        files=files,
        total_size=total_size,
        hashed=hashed,
        removed_missing=removed_missing,
    )

    return ScanResult(
        drive=drive,
        root=str(root_path),
        files=files,
        total_size=total_size,
        hashed=hashed,
        errors=errors,
        started_at=started_at,
        finished_at=finished_at,
        removed_missing=removed_missing,
    )


def _emit(progress: ProgressCallback | None, **payload: object) -> None:
    if progress:
        progress(payload)
