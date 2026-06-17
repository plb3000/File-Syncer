from __future__ import annotations

import os
import shutil
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable

from .compare import ReportItem, SyncReport
from .hashing import sha256_file


ProgressCallback = Callable[[dict[str, object]], None]
CancelCallback = Callable[[], bool]


class SyncError(RuntimeError):
    """Raised when a sync action cannot be executed safely."""


@dataclass(frozen=True)
class CopyAction:
    id: str
    type: str
    source_drive: str
    source_relpath: str
    target_drive: str
    target_relpath: str
    size: int
    sha256: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    status: str
    message: str
    source: str
    target: str
    bytes: int = 0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def build_merge_plan(
    report: SyncReport,
    *,
    include_categories: Iterable[str] = ("only_intern", "only_portabel"),
) -> list[CopyAction]:
    allowed = set(include_categories)
    actions: list[CopyAction] = []
    for item in report.items:
        if item.category not in allowed or not item.suggested_action:
            continue
        action = item.suggested_action
        if action.get("type") != "copy":
            continue
        actions.append(
            CopyAction(
                id=f"copy-{item.id}",
                type="copy",
                source_drive=str(action["source_drive"]),
                source_relpath=str(action["source_relpath"]),
                target_drive=str(action["target_drive"]),
                target_relpath=str(action["target_relpath"]),
                size=int(action["size"]),
                sha256=action.get("sha256") if action.get("sha256") else None,
            )
        )
    return actions


def apply_actions(
    actions: Iterable[CopyAction | dict[str, object]],
    drive_roots: dict[str, Path],
    *,
    should_cancel: CancelCallback | None = None,
    progress: ProgressCallback | None = None,
) -> list[ActionResult]:
    action_list = [_coerce_action(action) for action in actions]
    _ensure_all_roots_available(drive_roots)

    results: list[ActionResult] = []
    total = len(action_list)
    started = time.time()
    for index, action in enumerate(action_list, start=1):
        if should_cancel and should_cancel():
            _emit(progress, index=index, total=total, status="cancelled", message="Abgebrochen")
            break
        elapsed = max(time.time() - started, 0.001)
        eta = _estimate_eta(index - 1, total, elapsed)
        _emit(
            progress,
            index=index,
            total=total,
            action_id=action.id,
            status="running",
            elapsed_seconds=elapsed,
            eta_seconds=eta,
        )
        try:
            result = copy_atomic(action, drive_roots)
        except Exception as exc:  # noqa: BLE001 - surfaced in the task log
            result = ActionResult(
                action_id=action.id,
                status="error",
                message=str(exc),
                source=f"{action.source_drive}:{action.source_relpath}",
                target=f"{action.target_drive}:{action.target_relpath}",
            )
        results.append(result)
        _emit(
            progress,
            index=index,
            total=total,
            action_id=action.id,
            status=result.status,
            message=result.message,
            elapsed_seconds=max(time.time() - started, 0.001),
            eta_seconds=_estimate_eta(index, total, max(time.time() - started, 0.001)),
        )
    return results


def copy_atomic(action: CopyAction, drive_roots: dict[str, Path]) -> ActionResult:
    if action.type != "copy":
        raise SyncError(f"Nicht unterstuetzte Aktion: {action.type}")
    if action.source_drive not in drive_roots or action.target_drive not in drive_roots:
        raise SyncError("Aktion enthaelt ein unbekanntes Laufwerk.")

    _ensure_all_roots_available(drive_roots)
    source = resolve_under(drive_roots[action.source_drive], action.source_relpath)
    target = resolve_under(drive_roots[action.target_drive], action.target_relpath)

    if not source.exists() or not source.is_file():
        raise SyncError(f"Quelldatei nicht gefunden: {source}")

    source_stat = source.stat()
    if source_stat.st_size != action.size:
        raise SyncError("Quelldatei hat nicht mehr die geplante Groesse. Bitte neu scannen.")

    if target.exists():
        if _target_already_matches(target, action):
            return ActionResult(
                action_id=action.id,
                status="skipped",
                message="Zieldatei existiert bereits identisch.",
                source=str(source),
                target=str(target),
                bytes=0,
            )
        raise SyncError(f"Zieldatei existiert bereits und weicht ab: {target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = f".{target.name}.vidsync-{uuid.uuid4().hex}.tmp"
    temp_path = target.with_name(temp_name)

    started = time.time()
    try:
        shutil.copy2(source, temp_path)
        _verify_copy(temp_path, action)
        os.replace(temp_path, target)
        _verify_copy(target, action)
    except Exception:
        try:
            if temp_path.exists():
                temp_path.unlink()
        finally:
            raise

    elapsed = max(time.time() - started, 0.001)
    return ActionResult(
        action_id=action.id,
        status="copied",
        message=f"Kopiert ({action.size} Bytes in {elapsed:.2f}s).",
        source=str(source),
        target=str(target),
        bytes=action.size,
    )


def resolve_under(root: str | Path, relpath: str) -> Path:
    root_path = Path(root).expanduser().resolve(strict=False)
    if not root_path.exists():
        raise SyncError(f"Laufwerkspfad nicht erreichbar: {root_path}")

    pure = PurePosixPath(str(relpath).replace("\\", "/"))
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise SyncError(f"Unsicherer relativer Pfad: {relpath}")
    if any(":" in part for part in pure.parts):
        raise SyncError(f"Unsicherer relativer Pfad: {relpath}")

    target = (root_path.joinpath(*pure.parts)).resolve(strict=False)
    if target != root_path and root_path not in target.parents:
        raise SyncError(f"Zielpfad verlaesst die Laufwerkswurzel: {relpath}")
    return target


def _coerce_action(action: CopyAction | dict[str, object]) -> CopyAction:
    if isinstance(action, CopyAction):
        return action
    return CopyAction(
        id=str(action["id"]),
        type=str(action.get("type", "copy")),
        source_drive=str(action["source_drive"]),
        source_relpath=str(action["source_relpath"]),
        target_drive=str(action["target_drive"]),
        target_relpath=str(action["target_relpath"]),
        size=int(action["size"]),
        sha256=action.get("sha256") if action.get("sha256") else None,
    )


def _ensure_all_roots_available(drive_roots: dict[str, Path]) -> None:
    for drive in ("intern", "portabel"):
        root = drive_roots.get(drive)
        if root is None:
            raise SyncError(f"Laufwerk fehlt in der Konfiguration: {drive}")
        root_path = Path(root).expanduser().resolve(strict=False)
        if not root_path.exists() or not root_path.is_dir():
            raise SyncError(f"Laufwerkspfad nicht erreichbar: {drive} -> {root_path}")


def _target_already_matches(target: Path, action: CopyAction) -> bool:
    if not target.is_file() or target.stat().st_size != action.size:
        return False
    if not action.sha256:
        return False
    return sha256_file(target) == action.sha256


def _verify_copy(path: Path, action: CopyAction) -> None:
    if not path.exists() or not path.is_file():
        raise SyncError(f"Kopie fehlt nach Schreibvorgang: {path}")
    if path.stat().st_size != action.size:
        raise SyncError(f"Kopie hat falsche Groesse: {path}")
    if action.sha256 and sha256_file(path) != action.sha256:
        raise SyncError(f"Kopie hat falschen SHA-256: {path}")


def _emit(progress: ProgressCallback | None, **payload: object) -> None:
    if progress:
        progress(payload)


def _estimate_eta(done: int, total: int, elapsed: float) -> float | None:
    if done <= 0 or total <= 0 or done >= total:
        return None
    rate = done / elapsed
    if rate <= 0:
        return None
    return (total - done) / rate
