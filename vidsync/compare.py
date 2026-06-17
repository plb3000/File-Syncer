from __future__ import annotations

import hashlib
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from .catalog import FileEntry


MTIME_TOLERANCE_SECONDS = 1.0


@dataclass(frozen=True)
class ReportItem:
    id: str
    category: str
    name: str
    size: int
    intern_relpath: str | None = None
    portabel_relpath: str | None = None
    intern_size: int | None = None
    portabel_size: int | None = None
    intern_mtime: float | None = None
    portabel_mtime: float | None = None
    intern_sha256: str | None = None
    portabel_sha256: str | None = None
    verified_hash: bool = False
    reason: str = ""
    suggested_action: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class DuplicateItem:
    id: str
    drive: str
    sha256: str
    paths: list[str]
    size: int
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class SyncReport:
    generated_at: float
    items: list[ReportItem] = field(default_factory=list)
    duplicates: list[DuplicateItem] = field(default_factory=list)
    summary: dict[str, dict[str, int]] = field(default_factory=dict)
    drives: dict[str, dict[str, int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "generated_at": self.generated_at,
            "items": [item.to_dict() for item in self.items],
            "duplicates": [item.to_dict() for item in self.duplicates],
            "summary": self.summary,
            "drives": self.drives,
        }


def build_report(
    intern_files: list[FileEntry],
    portabel_files: list[FileEntry],
    *,
    use_mtime_in_match: bool = True,
) -> SyncReport:
    items: list[ReportItem] = []
    matched_intern: set[str] = set()
    matched_portabel: set[str] = set()

    intern_by_relpath = {entry.relpath: entry for entry in intern_files}
    portabel_by_relpath = {entry.relpath: entry for entry in portabel_files}

    for relpath in sorted(set(intern_by_relpath) & set(portabel_by_relpath)):
        left = intern_by_relpath[relpath]
        right = portabel_by_relpath[relpath]
        matched_intern.add(left.relpath)
        matched_portabel.add(right.relpath)

        if _entries_match(left, right, use_mtime_in_match=use_mtime_in_match):
            items.append(_make_pair_item("in_sync", left, right, _match_reason(left, right)))
        else:
            items.append(_make_pair_item("conflict", left, right, _conflict_reason(left, right)))

    _pair_by_hash(
        items,
        intern_files,
        portabel_files,
        matched_intern,
        matched_portabel,
    )
    _pair_by_quick_identity(
        items,
        intern_files,
        portabel_files,
        matched_intern,
        matched_portabel,
        use_mtime_in_match=use_mtime_in_match,
    )

    for entry in sorted(intern_files, key=lambda item: item.relpath.casefold()):
        if entry.relpath not in matched_intern:
            items.append(_make_only_item("only_intern", entry))

    for entry in sorted(portabel_files, key=lambda item: item.relpath.casefold()):
        if entry.relpath not in matched_portabel:
            items.append(_make_only_item("only_portabel", entry))

    duplicates = _find_duplicates(intern_files, portabel_files)
    report = SyncReport(
        generated_at=time.time(),
        items=sorted(items, key=lambda item: (item.category, item.name.casefold(), item.id)),
        duplicates=duplicates,
        drives={
            "intern": _drive_summary(intern_files),
            "portabel": _drive_summary(portabel_files),
        },
    )
    report.summary = _summarize(report.items, duplicates)
    return report


def _entries_match(left: FileEntry, right: FileEntry, *, use_mtime_in_match: bool) -> bool:
    if left.name.casefold() != right.name.casefold():
        return False
    if left.size != right.size:
        return False
    if left.sha256 and right.sha256:
        return left.sha256 == right.sha256
    if use_mtime_in_match and not _same_mtime(left.mtime, right.mtime):
        return False
    return True


def _pair_by_hash(
    items: list[ReportItem],
    intern_files: list[FileEntry],
    portabel_files: list[FileEntry],
    matched_intern: set[str],
    matched_portabel: set[str],
) -> None:
    portabel_by_hash: dict[tuple[str, int, str], list[FileEntry]] = defaultdict(list)
    for entry in portabel_files:
        if entry.relpath not in matched_portabel and entry.sha256:
            portabel_by_hash[(entry.sha256, entry.size, entry.name.casefold())].append(entry)

    for left in sorted(intern_files, key=lambda item: item.relpath.casefold()):
        if left.relpath in matched_intern or not left.sha256:
            continue
        candidates = portabel_by_hash.get((left.sha256, left.size, left.name.casefold()), [])
        right = _first_unmatched(candidates, matched_portabel)
        if not right:
            continue
        matched_intern.add(left.relpath)
        matched_portabel.add(right.relpath)
        items.append(_make_pair_item("in_sync", left, right, "Hash-Match unter unterschiedlichem Pfad"))


def _pair_by_quick_identity(
    items: list[ReportItem],
    intern_files: list[FileEntry],
    portabel_files: list[FileEntry],
    matched_intern: set[str],
    matched_portabel: set[str],
    *,
    use_mtime_in_match: bool,
) -> None:
    portabel_by_name_size: dict[tuple[str, int], list[FileEntry]] = defaultdict(list)
    for entry in portabel_files:
        if entry.relpath not in matched_portabel:
            portabel_by_name_size[(entry.name.casefold(), entry.size)].append(entry)

    for left in sorted(intern_files, key=lambda item: item.relpath.casefold()):
        if left.relpath in matched_intern:
            continue
        candidates = portabel_by_name_size.get((left.name.casefold(), left.size), [])
        right = _find_quick_candidate(left, candidates, matched_portabel, use_mtime_in_match)
        if not right:
            continue
        matched_intern.add(left.relpath)
        matched_portabel.add(right.relpath)
        items.append(_make_pair_item("in_sync", left, right, _match_reason(left, right)))


def _find_quick_candidate(
    left: FileEntry,
    candidates: list[FileEntry],
    matched_portabel: set[str],
    use_mtime_in_match: bool,
) -> FileEntry | None:
    for right in candidates:
        if right.relpath in matched_portabel:
            continue
        if left.sha256 and right.sha256 and left.sha256 != right.sha256:
            continue
        if use_mtime_in_match and not _same_mtime(left.mtime, right.mtime):
            continue
        return right
    return None


def _first_unmatched(candidates: list[FileEntry], matched: set[str]) -> FileEntry | None:
    for entry in candidates:
        if entry.relpath not in matched:
            return entry
    return None


def _make_pair_item(category: str, left: FileEntry, right: FileEntry, reason: str) -> ReportItem:
    verified = bool(left.sha256 and right.sha256 and left.sha256 == right.sha256)
    return ReportItem(
        id=_stable_id(category, left.relpath, right.relpath, left.sha256 or "", right.sha256 or ""),
        category=category,
        name=left.name if left.name.casefold() == right.name.casefold() else f"{left.name} / {right.name}",
        size=max(left.size, right.size),
        intern_relpath=left.relpath,
        portabel_relpath=right.relpath,
        intern_size=left.size,
        portabel_size=right.size,
        intern_mtime=left.mtime,
        portabel_mtime=right.mtime,
        intern_sha256=left.sha256,
        portabel_sha256=right.sha256,
        verified_hash=verified,
        reason=reason,
        suggested_action=None,
    )


def _make_only_item(category: str, entry: FileEntry) -> ReportItem:
    if category == "only_intern":
        source_drive = "intern"
        target_drive = "portabel"
        intern_relpath = entry.relpath
        portabel_relpath = None
        reason = "Fehlt auf portabel"
    else:
        source_drive = "portabel"
        target_drive = "intern"
        intern_relpath = None
        portabel_relpath = entry.relpath
        reason = "Fehlt auf intern"

    action = {
        "type": "copy",
        "source_drive": source_drive,
        "source_relpath": entry.relpath,
        "target_drive": target_drive,
        "target_relpath": entry.relpath,
        "size": entry.size,
        "sha256": entry.sha256,
    }
    return ReportItem(
        id=_stable_id(category, entry.drive, entry.relpath, entry.sha256 or str(entry.mtime)),
        category=category,
        name=entry.name,
        size=entry.size,
        intern_relpath=intern_relpath,
        portabel_relpath=portabel_relpath,
        intern_size=entry.size if category == "only_intern" else None,
        portabel_size=entry.size if category == "only_portabel" else None,
        intern_mtime=entry.mtime if category == "only_intern" else None,
        portabel_mtime=entry.mtime if category == "only_portabel" else None,
        intern_sha256=entry.sha256 if category == "only_intern" else None,
        portabel_sha256=entry.sha256 if category == "only_portabel" else None,
        reason=reason,
        suggested_action=action,
    )


def _find_duplicates(intern_files: list[FileEntry], portabel_files: list[FileEntry]) -> list[DuplicateItem]:
    duplicates: list[DuplicateItem] = []
    for drive, entries in (("intern", intern_files), ("portabel", portabel_files)):
        groups: dict[tuple[str, int], list[FileEntry]] = defaultdict(list)
        for entry in entries:
            if entry.sha256:
                groups[(entry.sha256, entry.size)].append(entry)
        for (sha256, size), group in groups.items():
            if len(group) < 2:
                continue
            paths = sorted(entry.relpath for entry in group)
            duplicates.append(
                DuplicateItem(
                    id=_stable_id("duplicate", drive, sha256, *paths),
                    drive=drive,
                    sha256=sha256,
                    paths=paths,
                    size=size,
                    count=len(paths),
                )
            )
    return sorted(duplicates, key=lambda item: (item.drive, item.paths[0].casefold()))


def _summarize(items: list[ReportItem], duplicates: list[DuplicateItem]) -> dict[str, dict[str, int]]:
    categories = ("in_sync", "only_intern", "only_portabel", "conflict", "duplicate")
    summary = {category: {"count": 0, "bytes": 0} for category in categories}
    for item in items:
        summary.setdefault(item.category, {"count": 0, "bytes": 0})
        summary[item.category]["count"] += 1
        summary[item.category]["bytes"] += item.size
    for duplicate in duplicates:
        summary["duplicate"]["count"] += 1
        summary["duplicate"]["bytes"] += duplicate.size * duplicate.count
    return summary


def _drive_summary(entries: list[FileEntry]) -> dict[str, int]:
    return {
        "file_count": len(entries),
        "total_size": sum(entry.size for entry in entries),
    }


def _match_reason(left: FileEntry, right: FileEntry) -> str:
    if left.sha256 and right.sha256 and left.sha256 == right.sha256:
        return "SHA-256 bestaetigt"
    if left.relpath != right.relpath:
        return "Name, Groesse und Zeitstempel passen unter unterschiedlichem Pfad"
    return "Name, Groesse und Zeitstempel passen"


def _conflict_reason(left: FileEntry, right: FileEntry) -> str:
    reasons: list[str] = []
    if left.name.casefold() != right.name.casefold():
        reasons.append("Name weicht ab")
    if left.size != right.size:
        reasons.append("Groesse weicht ab")
    if left.sha256 and right.sha256 and left.sha256 != right.sha256:
        reasons.append("SHA-256 weicht ab")
    elif not _same_mtime(left.mtime, right.mtime):
        reasons.append("Zeitstempel weicht ab")
    return ", ".join(reasons) or "Metadaten weichen ab"


def _same_mtime(left: float, right: float) -> bool:
    return abs(left - right) <= MTIME_TOLERANCE_SECONDS


def _stable_id(*parts: str) -> str:
    raw = "\0".join(parts).encode("utf-8", errors="replace")
    return hashlib.sha1(raw).hexdigest()[:16]
