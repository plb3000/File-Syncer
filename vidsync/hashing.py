from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable


ProgressCallback = Callable[[int], None]


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024 * 4, progress: ProgressCallback | None = None) -> str:
    digest = hashlib.sha256()
    total = 0
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
            total += len(chunk)
            if progress:
                progress(total)
    return digest.hexdigest()
