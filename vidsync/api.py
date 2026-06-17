from __future__ import annotations

import csv
import io
import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .catalog import Catalog
from . import __version__
from .compare import build_report
from .config import DRIVE_NAMES, AppConfig, load_config, save_config_values
from .hashing import sha256_file
from .scanner import scan_drive
from .sync import CopyAction, apply_actions, build_merge_plan


class ScanRequest(BaseModel):
    drive: Literal["intern", "portabel", "both"] = "both"
    with_hash: bool = False


class PlanRequest(BaseModel):
    categories: list[str] = Field(default_factory=lambda: ["only_intern"])
    conflict_strategy: str = "skip"


class ApplyRequest(BaseModel):
    confirm: bool = False
    plan_id: str | None = None
    selected_action_ids: list[str] | None = None
    actions: list[dict[str, Any]] | None = None


class VerifyGapsRequest(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=100000)


class SettingsRequest(BaseModel):
    intern_root: str | None = None
    portabel_root: str | None = None
    exclude_dirs: list[str] | None = None
    file_extensions: list[str] | None = None


@dataclass
class TaskState:
    id: str
    kind: str
    status: str = "queued"
    message: str = ""
    progress: dict[str, object] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    result: dict[str, object] | None = None
    error: str | None = None
    cancel_requested: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def update(self, **values: object) -> None:
        with self._lock:
            for key, value in values.items():
                setattr(self, key, value)

    def add_log(self, line: str) -> None:
        with self._lock:
            self.log.append(line)
            self.log = self.log[-200:]

    def cancel(self) -> None:
        self.update(cancel_requested=True, message="Abbruch angefordert")

    def is_cancelled(self) -> bool:
        with self._lock:
            return self.cancel_requested

    def to_dict(self) -> dict[str, object]:
        with self._lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "status": self.status,
                "message": self.message,
                "progress": self.progress,
                "log": list(self.log),
                "result": self.result,
                "error": self.error,
                "cancel_requested": self.cancel_requested,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }


class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskState] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, worker: callable) -> TaskState:
        task = TaskState(id=uuid.uuid4().hex, kind=kind)
        with self._lock:
            self._tasks[task.id] = task

        thread = threading.Thread(target=self._run, args=(task, worker), daemon=True)
        thread.start()
        return task

    def get(self, task_id: str) -> TaskState | None:
        with self._lock:
            return self._tasks.get(task_id)

    def running(self) -> list[dict[str, object]]:
        with self._lock:
            tasks = list(self._tasks.values())
        return [task.to_dict() for task in tasks if task.to_dict()["status"] in {"queued", "running"}]

    def _run(self, task: TaskState, worker: callable) -> None:
        task.update(status="running", started_at=time.time(), message="Gestartet")
        try:
            result = worker(task)
        except Exception as exc:  # noqa: BLE001 - returned through the task endpoint
            task.add_log(str(exc))
            task.update(
                status="failed",
                error=str(exc),
                message="Fehlgeschlagen",
                finished_at=time.time(),
            )
            return
        if task.is_cancelled():
            task.update(
                status="cancelled",
                result=result,
                message="Abgebrochen",
                finished_at=time.time(),
            )
            return
        task.update(
            status="finished",
            result=result,
            message="Fertig",
            finished_at=time.time(),
        )


def create_app(config_path: str | Path | None = None) -> FastAPI:
    cfg = load_config(config_path or os.environ.get("VIDSYNC_CONFIG", "config.yaml"))
    config_holder = {"cfg": cfg}
    catalog = Catalog(cfg.database_path)
    tasks = TaskManager()
    plans: dict[str, list[CopyAction]] = {}
    plans_lock = threading.Lock()

    app = FastAPI(title="VidSync", version=__version__)
    app.state.config = cfg
    app.state.config_holder = config_holder
    app.state.catalog = catalog
    app.state.tasks = tasks
    app.state.plans = plans

    web_dir = Path(__file__).parent / "web"
    app.mount("/static", StaticFiles(directory=web_dir), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(web_dir / "index.html")

    @app.get("/status")
    def status() -> dict[str, object]:
        cfg = config_holder["cfg"]
        stats = catalog.drive_stats()
        return {
            "drives": {
                name: {
                    "root": str(drive.root),
                    "exists": drive.root.exists() and drive.root.is_dir(),
                    "file_count": stats.get(name, {}).get("file_count", 0),
                    "total_size": stats.get(name, {}).get("total_size", 0),
                    "last_seen": stats.get(name, {}).get("last_seen"),
                }
                for name, drive in cfg.drives.items()
            },
            "database": str(cfg.database_path),
            "running_tasks": tasks.running(),
            "last_backup": _load_state(cfg).get("last_backup"),
            "warnings": _root_warnings(cfg),
            "storage": _storage_payload(cfg),
            "options": {
                "use_mtime_in_match": cfg.options.use_mtime_in_match,
                "allow_delete": cfg.options.allow_delete,
                "exclude_dirs": sorted(cfg.exclude_dirs),
                "file_extensions": sorted(cfg.file_extensions),
                "show_safety_warnings": cfg.options.show_safety_warnings,
                "warn_large_copy_gb": cfg.options.warn_large_copy_gb,
                "warn_many_files": cfg.options.warn_many_files,
            },
        }

    @app.get("/settings")
    def settings() -> dict[str, object]:
        cfg = config_holder["cfg"]
        return _settings_payload(cfg)

    @app.post("/settings")
    def update_settings(request: SettingsRequest) -> dict[str, object]:
        cfg = config_holder["cfg"]
        intern_root = request.intern_root.strip() if request.intern_root is not None else None
        portabel_root = request.portabel_root.strip() if request.portabel_root is not None else None
        if request.intern_root is not None and not intern_root:
            raise HTTPException(status_code=400, detail="Interne Quelle darf nicht leer sein.")
        if request.portabel_root is not None and not portabel_root:
            raise HTTPException(status_code=400, detail="Externes Backup darf nicht leer sein.")
        if intern_root is not None or portabel_root is not None:
            candidate_source = Path(intern_root or cfg.drive_root("intern")).expanduser()
            candidate_target = Path(portabel_root or cfg.drive_root("portabel")).expanduser()
            _raise_for_unsafe_roots(candidate_source, candidate_target)
        save_config_values(
            cfg.config_path,
            intern_root=intern_root,
            portabel_root=portabel_root,
            exclude_dirs=request.exclude_dirs,
            file_extensions=request.file_extensions,
        )
        new_cfg = load_config(cfg.config_path)
        config_holder["cfg"] = new_cfg
        app.state.config = new_cfg
        return _settings_payload(new_cfg)

    @app.get("/system/drives")
    def system_drives() -> dict[str, object]:
        drives = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = Path(f"{letter}:/")
            if root.exists():
                drives.append({"root": str(root), "name": f"{letter}:"})
        return {"drives": drives}

    @app.get("/browse")
    def browse(path: str | None = Query(default=None)) -> dict[str, object]:
        cfg = config_holder["cfg"]
        return _browse_payload(path, cfg)

    @app.post("/scan")
    def start_scan(request: ScanRequest) -> dict[str, object]:
        cfg = config_holder["cfg"]
        selected = list(DRIVE_NAMES) if request.drive == "both" else [request.drive]

        def worker(task: TaskState) -> dict[str, object]:
            results = []
            for drive in selected:
                if task.is_cancelled():
                    break
                previous_count = int(catalog.drive_stats().get(drive, {}).get("file_count", 0) or 0)
                task.update(message=f"Scanne {drive}")
                task.add_log(f"Scan startet: {drive}")

                def on_progress(payload: dict[str, object]) -> None:
                    phase = payload.get("phase", "scan")
                    files = payload.get("files", 0)
                    current = payload.get("current", "")
                    elapsed = float(payload.get("elapsed_seconds") or 0)
                    estimated_total = max(previous_count, int(files or 0))
                    eta = (
                        _estimate_eta(int(files), estimated_total, elapsed)
                        if estimated_total and elapsed
                        else None
                    )
                    task.update(
                        progress={
                            **payload,
                            "drive": drive,
                            "estimated_total": estimated_total or None,
                            "eta_seconds": eta,
                        },
                        message=f"{drive}: {phase} ({files} Dateien)",
                    )
                    if current:
                        task.add_log(f"{drive}: {current}")

                result = scan_drive(
                    drive,
                    cfg.drive_root(drive),
                    cfg.file_extensions,
                    catalog,
                    with_hash=request.with_hash,
                    exclude_dirs=cfg.exclude_dirs,
                    should_cancel=task.is_cancelled,
                    progress=on_progress,
                )
                results.append(result.to_dict())
                task.add_log(f"Scan fertig: {drive} ({result.files} Dateien)")
            return {"scans": results}

        task = tasks.start("scan", worker)
        return {"task_id": task.id, "status_url": f"/scan/{task.id}"}

    @app.get("/scan/{task_id}")
    def scan_status(task_id: str) -> dict[str, object]:
        return _task_or_404(tasks, task_id).to_dict()

    @app.get("/tasks/{task_id}")
    def task_status(task_id: str) -> dict[str, object]:
        return _task_or_404(tasks, task_id).to_dict()

    @app.post("/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict[str, object]:
        task = _task_or_404(tasks, task_id)
        if task.to_dict()["status"] not in {"queued", "running"}:
            return task.to_dict()
        task.cancel()
        task.add_log("Abbruch angefordert")
        return task.to_dict()

    @app.get("/report")
    def report(
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
        sort: str = Query(default="category"),
        direction: Literal["asc", "desc"] = "asc",
        limit: int | None = Query(default=None, ge=1, le=5000),
    ) -> dict[str, object]:
        cfg = config_holder["cfg"]
        data = _filtered_report_data(catalog, cfg, category, q, sort, direction, limit)
        return data

    @app.get("/report/summary")
    def report_summary() -> dict[str, object]:
        cfg = config_holder["cfg"]
        sync_report = _current_report(catalog, cfg)
        return {
            "generated_at": sync_report.generated_at,
            "summary": sync_report.summary,
            "drives": sync_report.drives,
            "copy": _copy_summary(sync_report.to_dict()["items"]),
            "last_backup": _load_state(cfg).get("last_backup"),
            "safety": _safety_payload(sync_report.to_dict(), cfg),
        }

    @app.post("/verify-gaps")
    def verify_gaps(request: VerifyGapsRequest) -> dict[str, object]:
        cfg = config_holder["cfg"]

        def worker(task: TaskState) -> dict[str, object]:
            sync_report = _current_report(catalog, cfg)
            actions = build_merge_plan(sync_report, include_categories=["only_intern"])
            if request.limit is not None:
                actions = actions[: request.limit]
            total = len(actions)
            started = time.time()
            verified = 0
            errors: list[dict[str, object]] = []
            task.add_log(f"Verifiziere Backup-Lücken: {total} Dateien")

            for index, action in enumerate(actions, start=1):
                if task.is_cancelled():
                    break
                source_path = cfg.drive_root(action.source_drive).joinpath(
                    *PurePosixPath(action.source_relpath).parts
                )
                elapsed = max(time.time() - started, 0.001)
                task.update(
                    progress={
                        "index": index,
                        "total": total,
                        "phase": "verify_gaps",
                        "current": action.source_relpath,
                        "elapsed_seconds": elapsed,
                        "eta_seconds": _estimate_eta(index - 1, total, elapsed),
                    },
                    message=f"Verifiziere {index}/{total}",
                )
                try:
                    stat = source_path.stat()
                    digest = sha256_file(source_path)
                    if catalog.update_hash(
                        action.source_drive,
                        action.source_relpath,
                        stat.st_size,
                        stat.st_mtime,
                        digest,
                    ):
                        verified += 1
                    else:
                        errors.append(
                            {
                                "path": action.source_relpath,
                                "error": "Datei hat sich seit dem Scan geändert.",
                            }
                        )
                except OSError as exc:
                    errors.append({"path": action.source_relpath, "error": str(exc)})
                    task.add_log(f"Fehler: {action.source_relpath}: {exc}")

            elapsed = max(time.time() - started, 0.001)
            return {
                "verified": verified,
                "total": total,
                "errors": errors,
                "elapsed_seconds": elapsed,
                "cancelled": task.is_cancelled(),
            }

        task = tasks.start("verify_gaps", worker)
        return {"task_id": task.id, "status_url": f"/tasks/{task.id}"}

    @app.get("/export/report.csv")
    def export_report_csv(
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
        sort: str = Query(default="category"),
        direction: Literal["asc", "desc"] = "asc",
    ) -> Response:
        cfg = config_holder["cfg"]
        data = _filtered_report_data(catalog, cfg, category, q, sort, direction, None)
        output = io.StringIO(newline="")
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "category",
                "name",
                "size",
                "intern_relpath",
                "portabel_relpath",
                "reason",
                "suggested_action",
                "verified_hash",
            ],
        )
        writer.writeheader()
        for item in data["items"]:
            writer.writerow(
                {
                    "category": item.get("category", ""),
                    "name": item.get("name", ""),
                    "size": item.get("size", 0),
                    "intern_relpath": item.get("intern_relpath") or "",
                    "portabel_relpath": item.get("portabel_relpath") or "",
                    "reason": item.get("reason") or "",
                    "suggested_action": _action_label(item),
                    "verified_hash": item.get("verified_hash", False),
                }
            )
        for duplicate in data["duplicates"]:
            writer.writerow(
                {
                    "category": "duplicate",
                    "name": duplicate.get("sha256", ""),
                    "size": duplicate.get("size", 0),
                    "intern_relpath": "\n".join(duplicate.get("paths", []))
                    if duplicate.get("drive") == "intern"
                    else "",
                    "portabel_relpath": "\n".join(duplicate.get("paths", []))
                    if duplicate.get("drive") == "portabel"
                    else "",
                    "reason": f"{duplicate.get('count', 0)} Kopien",
                    "suggested_action": "Info",
                    "verified_hash": True,
                }
            )
        return Response(
            output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="vidsync-report.csv"'},
        )

    @app.get("/export/report.json")
    def export_report_json(
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
        sort: str = Query(default="category"),
        direction: Literal["asc", "desc"] = "asc",
    ) -> Response:
        cfg = config_holder["cfg"]
        data = _filtered_report_data(catalog, cfg, category, q, sort, direction, None)
        return Response(
            json.dumps(data, ensure_ascii=False, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="vidsync-report.json"'},
        )

    @app.post("/plan")
    def plan(request: PlanRequest) -> dict[str, object]:
        cfg = config_holder["cfg"]
        if request.conflict_strategy != "skip":
            raise HTTPException(
                status_code=400,
                detail="Konfliktstrategien ausser 'skip' sind im sicheren ersten Wurf deaktiviert.",
            )
        sync_report = _current_report(catalog, cfg)
        actions = build_merge_plan(sync_report, include_categories=request.categories)
        plan_id = uuid.uuid4().hex
        with plans_lock:
            plans[plan_id] = actions
        return {
            "plan_id": plan_id,
            "dry_run": True,
            "action_count": len(actions),
            "total_bytes": sum(action.size for action in actions),
            "warnings": _plan_warnings(actions, cfg),
            "actions": [action.to_dict() for action in actions],
        }

    @app.post("/apply")
    def apply(request: ApplyRequest) -> dict[str, object]:
        cfg = config_holder["cfg"]
        if not request.confirm:
            raise HTTPException(status_code=400, detail="Ausfuehren braucht confirm=true.")

        actions = _resolve_actions(request, plans, plans_lock)
        if not actions:
            raise HTTPException(status_code=400, detail="Keine Aktionen ausgewaehlt.")

        def worker(task: TaskState) -> dict[str, object]:
            task.add_log(f"Apply startet: {len(actions)} Aktionen")

            def on_progress(payload: dict[str, object]) -> None:
                task.update(progress=payload, message=f"Aktion {payload.get('index')}/{payload.get('total')}")
                message = payload.get("message")
                if message:
                    task.add_log(str(message))

            results = apply_actions(
                actions,
                cfg.drive_roots(),
                should_cancel=task.is_cancelled,
                progress=on_progress,
            )
            summary = {
                "results": [result.to_dict() for result in results],
                "copied": sum(1 for result in results if result.status == "copied"),
                "skipped": sum(1 for result in results if result.status == "skipped"),
                "errors": sum(1 for result in results if result.status == "error"),
                "bytes": sum(result.bytes for result in results),
                "cancelled": task.is_cancelled(),
            }
            if summary["errors"] == 0 and not summary["cancelled"]:
                _save_last_backup(cfg, summary)
            return summary

        task = tasks.start("apply", worker)
        return {"task_id": task.id, "status_url": f"/apply/{task.id}"}

    @app.get("/apply/{task_id}")
    def apply_status(task_id: str) -> dict[str, object]:
        return _task_or_404(tasks, task_id).to_dict()

    return app


def _current_report(catalog: Catalog, cfg: AppConfig):
    return build_report(
        catalog.list_files("intern"),
        catalog.list_files("portabel"),
        use_mtime_in_match=cfg.options.use_mtime_in_match,
    )


def _state_path(cfg: AppConfig) -> Path:
    return cfg.database_path.with_suffix(".state.json")


def _load_state(cfg: AppConfig) -> dict[str, object]:
    path = _state_path(cfg)
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(cfg: AppConfig, data: dict[str, object]) -> None:
    path = _state_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)


def _save_last_backup(cfg: AppConfig, summary: dict[str, object]) -> None:
    state = _load_state(cfg)
    state["last_backup"] = {
        "finished_at": time.time(),
        "copied": summary.get("copied", 0),
        "skipped": summary.get("skipped", 0),
        "errors": summary.get("errors", 0),
        "bytes": summary.get("bytes", 0),
    }
    _save_state(cfg, state)


def _estimate_eta(done: int, total: int, elapsed: float) -> float | None:
    if done <= 0 or total <= 0 or done >= total or elapsed <= 0:
        return None
    rate = done / elapsed
    if rate <= 0:
        return None
    return (total - done) / rate


def _settings_payload(cfg: AppConfig) -> dict[str, object]:
    return {
        "drives": {
            "intern": {"root": str(cfg.drive_root("intern")), "label": "Quelle"},
            "portabel": {"root": str(cfg.drive_root("portabel")), "label": "Backup-Ziel"},
        },
        "exclude_dirs": sorted(cfg.exclude_dirs),
        "file_extensions": sorted(cfg.file_extensions),
        "warnings": _root_warnings(cfg),
        "backup": {
            "source_drive": "intern",
            "target_drive": "portabel",
            "default_plan_categories": ["only_intern"],
        },
    }


def _storage_payload(cfg: AppConfig) -> dict[str, object]:
    result: dict[str, object] = {}
    for drive in DRIVE_NAMES:
        root = cfg.drive_root(drive)
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            result[drive] = {"available": False}
            continue
        result[drive] = {
            "available": True,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
        }
    return result


def _safety_payload(report_data: dict[str, object], cfg: AppConfig) -> dict[str, object]:
    items = report_data.get("items", [])
    duplicates = report_data.get("duplicates", [])
    copy = _copy_summary(items if isinstance(items, list) else [])
    actions_bytes = copy["intern_to_portabel"]["bytes"]
    actions_count = copy["intern_to_portabel"]["count"]
    storage = _storage_payload(cfg)
    warnings = []
    if cfg.options.show_safety_warnings:
        warnings.extend(_capacity_warnings(actions_bytes, storage))
        if actions_bytes >= cfg.options.warn_large_copy_gb * 1024**3:
            warnings.append(
                f"Großer Kopierplan: {actions_bytes / 1024**3:.1f} GB würden auf das Backup kopiert."
            )
        if actions_count >= cfg.options.warn_many_files:
            warnings.append(f"Viele Dateien im Kopierplan: {actions_count} Dateien.")
    return {
        "warnings": warnings,
        "storage": storage,
        "duplicate_groups": len(duplicates) if isinstance(duplicates, list) else 0,
        "duplicate_bytes": _duplicate_wasted_bytes(duplicates if isinstance(duplicates, list) else []),
    }


def _plan_warnings(actions: list[CopyAction], cfg: AppConfig) -> list[str]:
    if not cfg.options.show_safety_warnings:
        return []
    total_bytes = sum(action.size for action in actions)
    warnings = _capacity_warnings(total_bytes, _storage_payload(cfg))
    if total_bytes >= cfg.options.warn_large_copy_gb * 1024**3:
        warnings.append(f"Dieser Plan kopiert {total_bytes / 1024**3:.1f} GB.")
    if len(actions) >= cfg.options.warn_many_files:
        warnings.append(f"Dieser Plan kopiert {len(actions)} Dateien.")
    return warnings


def _capacity_warnings(required_bytes: int, storage: dict[str, object]) -> list[str]:
    target = storage.get("portabel")
    if not isinstance(target, dict) or not target.get("available"):
        return ["Freier Speicher auf dem Backup-Ziel konnte nicht gelesen werden."]
    free = int(target.get("free") or 0)
    if required_bytes > free:
        return [
            f"Nicht genug freier Speicher auf dem Backup-Ziel: benötigt {required_bytes / 1024**3:.1f} GB, frei {free / 1024**3:.1f} GB."
        ]
    if required_bytes and free - required_bytes < 10 * 1024**3:
        return ["Nach dem Kopieren bleiben weniger als 10 GB auf dem Backup-Ziel frei."]
    return []


def _duplicate_wasted_bytes(duplicates: list[dict[str, object]]) -> int:
    total = 0
    for duplicate in duplicates:
        count = int(duplicate.get("count") or 0)
        size = int(duplicate.get("size") or 0)
        if count > 1:
            total += (count - 1) * size
    return total


def _browse_payload(path: str | None, cfg: AppConfig) -> dict[str, object]:
    if path:
        requested = Path(path).expanduser()
    else:
        requested = cfg.drive_root("intern")
    current = requested.resolve(strict=False)
    if not current.exists() or not current.is_dir():
        raise HTTPException(status_code=404, detail=f"Ordner nicht gefunden: {current}")

    directories = []
    try:
        for child in current.iterdir():
            try:
                if child.is_dir():
                    directories.append({"name": child.name, "path": str(child)})
            except OSError:
                continue
    except OSError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    roots = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:/")
        if root.exists():
            roots.append(str(root))

    parent = current.parent if current.parent != current else None
    return {
        "path": str(current),
        "parent": str(parent) if parent else None,
        "roots": roots,
        "directories": sorted(directories, key=lambda item: item["name"].casefold()),
    }


def _root_warnings(cfg: AppConfig) -> list[str]:
    source = cfg.drive_root("intern")
    target = cfg.drive_root("portabel")
    try:
        _raise_for_unsafe_roots(source, target)
    except HTTPException as exc:
        return [str(exc.detail)]
    return []


def _raise_for_unsafe_roots(source: Path, target: Path) -> None:
    source_resolved = source.resolve(strict=False)
    target_resolved = target.resolve(strict=False)
    if source_resolved == target_resolved:
        raise HTTPException(status_code=400, detail="Quelle und Backup-Ziel dürfen nicht identisch sein.")
    if source_resolved in target_resolved.parents:
        raise HTTPException(
            status_code=400,
            detail="Backup-Ziel darf nicht innerhalb der Quelle liegen.",
        )
    if target_resolved in source_resolved.parents:
        raise HTTPException(
            status_code=400,
            detail="Quelle darf nicht innerhalb des Backup-Ziels liegen.",
        )


def _filtered_report_data(
    catalog: Catalog,
    cfg: AppConfig,
    category: str | None,
    q: str | None,
    sort: str,
    direction: str,
    limit: int | None,
) -> dict[str, object]:
    sync_report = _current_report(catalog, cfg)
    data = sync_report.to_dict()
    query = (q or "").casefold().strip()

    if category:
        if category == "duplicate":
            data["items"] = []
        else:
            data["items"] = [item for item in data["items"] if item["category"] == category]
            data["duplicates"] = []

    if query:
        data["items"] = [item for item in data["items"] if _item_matches_query(item, query)]
        data["duplicates"] = [
            item for item in data["duplicates"] if _duplicate_matches_query(item, query)
        ]

    data["items"] = _sort_items(data["items"], sort, direction)
    data["duplicates"] = _sort_duplicates(data["duplicates"], sort, direction)
    data["filtered"] = {
        "items": len(data["items"]),
        "duplicates": len(data["duplicates"]),
    }

    if limit is not None:
        data["items"] = data["items"][:limit]
        data["duplicates"] = data["duplicates"][:limit]

    data["copy"] = _copy_summary(data["items"])
    return data


def _sort_items(items: list[dict[str, object]], sort: str, direction: str) -> list[dict[str, object]]:
    reverse = direction == "desc"
    return sorted(items, key=lambda item: _item_sort_key(item, sort), reverse=reverse)


def _sort_duplicates(
    duplicates: list[dict[str, object]], sort: str, direction: str
) -> list[dict[str, object]]:
    reverse = direction == "desc"
    return sorted(
        duplicates,
        key=lambda item: (
            int(item.get("size") or 0) if sort == "size" else str(item.get("drive") or ""),
            str((item.get("paths") or [""])[0]).casefold(),
        ),
        reverse=reverse,
    )


def _item_sort_key(item: dict[str, object], sort: str) -> tuple[object, ...]:
    category_order = {
        "conflict": 0,
        "only_intern": 1,
        "only_portabel": 2,
        "in_sync": 3,
    }
    if sort == "name":
        return (str(item.get("name") or "").casefold(),)
    if sort == "size":
        return (int(item.get("size") or 0), str(item.get("name") or "").casefold())
    if sort == "intern":
        return (str(item.get("intern_relpath") or "").casefold(),)
    if sort == "portabel":
        return (str(item.get("portabel_relpath") or "").casefold(),)
    if sort == "action":
        return (_action_label(item).casefold(), str(item.get("name") or "").casefold())
    return (
        category_order.get(str(item.get("category")), 99),
        str(item.get("name") or "").casefold(),
        int(item.get("size") or 0),
    )


def _copy_summary(items: list[dict[str, object]]) -> dict[str, dict[str, int]]:
    summary = {
        "intern_to_portabel": {"count": 0, "bytes": 0},
        "portabel_to_intern": {"count": 0, "bytes": 0},
    }
    for item in items:
        action = item.get("suggested_action")
        if not isinstance(action, dict) or action.get("type") != "copy":
            continue
        if action.get("source_drive") == "intern" and action.get("target_drive") == "portabel":
            bucket = summary["intern_to_portabel"]
        elif action.get("source_drive") == "portabel" and action.get("target_drive") == "intern":
            bucket = summary["portabel_to_intern"]
        else:
            continue
        bucket["count"] += 1
        bucket["bytes"] += int(action.get("size") or 0)
    return summary


def _action_label(item: dict[str, object]) -> str:
    action = item.get("suggested_action")
    if not isinstance(action, dict):
        return "Keine Auto-Aktion"
    if action.get("type") != "copy":
        return str(action.get("type") or "Aktion")
    return f"{action.get('source_drive')} -> {action.get('target_drive')}"


def _resolve_actions(
    request: ApplyRequest,
    plans: dict[str, list[CopyAction]],
    plans_lock: threading.Lock,
) -> list[CopyAction | dict[str, object]]:
    if request.actions is not None:
        actions: list[CopyAction | dict[str, object]] = request.actions
    elif request.plan_id:
        with plans_lock:
            actions = list(plans.get(request.plan_id, []))
        if not actions:
            raise HTTPException(status_code=404, detail="Plan nicht gefunden.")
    else:
        raise HTTPException(status_code=400, detail="plan_id oder actions erforderlich.")

    if request.selected_action_ids:
        selected = set(request.selected_action_ids)
        filtered = []
        for action in actions:
            action_id = action.id if isinstance(action, CopyAction) else str(action.get("id"))
            if action_id in selected:
                filtered.append(action)
        actions = filtered

    return actions


def _task_or_404(tasks: TaskManager, task_id: str) -> TaskState:
    task = tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task nicht gefunden.")
    return task


def _item_matches_query(item: dict[str, object], query: str) -> bool:
    fields = [
        item.get("name"),
        item.get("category"),
        item.get("intern_relpath"),
        item.get("portabel_relpath"),
        item.get("reason"),
    ]
    return any(query in str(field or "").casefold() for field in fields)


def _duplicate_matches_query(item: dict[str, object], query: str) -> bool:
    fields = [item.get("drive"), item.get("sha256"), *(item.get("paths") or [])]
    return any(query in str(field or "").casefold() for field in fields)
