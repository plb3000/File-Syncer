from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vidsync.catalog import FileEntry
from vidsync.compare import build_report
from vidsync.hashing import sha256_file
from vidsync.sync import CopyAction, SyncError, apply_actions, build_merge_plan, copy_atomic


def make_entry(drive: str, root: Path, relpath: str, *, with_hash: bool = False) -> FileEntry:
    path = root / relpath
    stat = path.stat()
    return FileEntry(
        drive=drive,
        relpath=relpath.replace("\\", "/"),
        name=path.name,
        size=stat.st_size,
        mtime=stat.st_mtime,
        sha256=sha256_file(path) if with_hash else None,
        last_seen=1.0,
    )


class SyncTests(unittest.TestCase):
    def test_plan_is_dry_run_and_apply_copies_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            (intern / "left.mp4").write_bytes(b"left-data")
            (portabel / "right.mp4").write_bytes(b"right-data")

            report = build_report(
                [make_entry("intern", intern, "left.mp4")],
                [make_entry("portabel", portabel, "right.mp4")],
            )
            plan = build_merge_plan(report)

            self.assertEqual(len(plan), 2)
            self.assertFalse((portabel / "left.mp4").exists())
            self.assertFalse((intern / "right.mp4").exists())

            results = apply_actions(plan, {"intern": intern, "portabel": portabel})

            self.assertEqual([result.status for result in results], ["copied", "copied"])
            self.assertEqual((portabel / "left.mp4").read_bytes(), b"left-data")
            self.assertEqual((intern / "right.mp4").read_bytes(), b"right-data")

    def test_atomic_copy_verifies_hash_and_skips_identical_existing_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            source = intern / "clip.mp4"
            target = portabel / "clip.mp4"
            source.write_bytes(b"video")
            target.write_bytes(b"video")
            digest = sha256_file(source)
            action = CopyAction(
                id="copy-1",
                type="copy",
                source_drive="intern",
                source_relpath="clip.mp4",
                target_drive="portabel",
                target_relpath="clip.mp4",
                size=source.stat().st_size,
                sha256=digest,
            )

            result = copy_atomic(action, {"intern": intern, "portabel": portabel})

            self.assertEqual(result.status, "skipped")

    def test_existing_target_without_hash_is_not_treated_as_identical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            (intern / "clip.mp4").write_bytes(b"aaaa")
            (portabel / "clip.mp4").write_bytes(b"bbbb")
            action = CopyAction(
                id="copy-1",
                type="copy",
                source_drive="intern",
                source_relpath="clip.mp4",
                target_drive="portabel",
                target_relpath="clip.mp4",
                size=4,
                sha256=None,
            )

            with self.assertRaises(SyncError):
                copy_atomic(action, {"intern": intern, "portabel": portabel})

    def test_path_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            (intern / "clip.mp4").write_bytes(b"video")
            action = CopyAction(
                id="copy-1",
                type="copy",
                source_drive="intern",
                source_relpath="clip.mp4",
                target_drive="portabel",
                target_relpath="../escape.mp4",
                size=5,
                sha256=None,
            )

            with self.assertRaises(SyncError):
                copy_atomic(action, {"intern": intern, "portabel": portabel})

    def test_apply_actions_can_cancel_between_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            (intern / "one.mp4").write_bytes(b"one")
            (intern / "two.mp4").write_bytes(b"two")
            actions = [
                CopyAction("copy-1", "copy", "intern", "one.mp4", "portabel", "one.mp4", 3),
                CopyAction("copy-2", "copy", "intern", "two.mp4", "portabel", "two.mp4", 3),
            ]
            calls = {"count": 0}

            def should_cancel() -> bool:
                calls["count"] += 1
                return calls["count"] > 1

            results = apply_actions(
                actions,
                {"intern": intern, "portabel": portabel},
                should_cancel=should_cancel,
            )

            self.assertEqual(len(results), 1)
            self.assertTrue((portabel / "one.mp4").exists())
            self.assertFalse((portabel / "two.mp4").exists())


if __name__ == "__main__":
    unittest.main()
