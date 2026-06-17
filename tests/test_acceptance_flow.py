from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from vidsync.catalog import Catalog
from vidsync.compare import build_report
from vidsync.scanner import scan_drive
from vidsync.sync import apply_actions, build_merge_plan


class AcceptanceFlowTests(unittest.TestCase):
    def test_scan_plan_apply_rescan_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            intern = base / "intern"
            portabel = base / "portabel"
            intern.mkdir()
            portabel.mkdir()
            db_path = base / "vidsync.sqlite3"
            catalog = Catalog(db_path)
            extensions = {".mp4"}

            self._write_pair(intern, portabel, "same.mp4", b"same", b"same")
            (intern / "only-left.mp4").write_bytes(b"left")
            (portabel / "only-right.mp4").write_bytes(b"right")
            self._write_pair(intern, portabel, "conflict.mp4", b"left-conflict", b"right-conflict")

            scan_drive("intern", intern, extensions, catalog)
            scan_drive("portabel", portabel, extensions, catalog)
            report = build_report(catalog.list_files("intern"), catalog.list_files("portabel"))

            self.assertEqual(report.summary["in_sync"]["count"], 1)
            self.assertEqual(report.summary["only_intern"]["count"], 1)
            self.assertEqual(report.summary["only_portabel"]["count"], 1)
            self.assertEqual(report.summary["conflict"]["count"], 1)

            plan = build_merge_plan(report)
            self.assertEqual(len(plan), 2)
            self.assertFalse((portabel / "only-left.mp4").exists())
            self.assertFalse((intern / "only-right.mp4").exists())

            results = apply_actions(plan, {"intern": intern, "portabel": portabel})
            self.assertEqual(sum(result.status == "copied" for result in results), 2)

            scan_drive("intern", intern, extensions, catalog)
            scan_drive("portabel", portabel, extensions, catalog)
            after = build_report(catalog.list_files("intern"), catalog.list_files("portabel"))

            self.assertEqual(after.summary["in_sync"]["count"], 3)
            self.assertEqual(after.summary["only_intern"]["count"], 0)
            self.assertEqual(after.summary["only_portabel"]["count"], 0)
            self.assertEqual(after.summary["conflict"]["count"], 1)

    @staticmethod
    def _write_pair(left_root: Path, right_root: Path, relpath: str, left: bytes, right: bytes) -> None:
        left_path = left_root / relpath
        right_path = right_root / relpath
        left_path.parent.mkdir(parents=True, exist_ok=True)
        right_path.parent.mkdir(parents=True, exist_ok=True)
        left_path.write_bytes(left)
        right_path.write_bytes(right)
        fixed = 1_700_000_000
        os.utime(left_path, (fixed, fixed))
        os.utime(right_path, (fixed, fixed))


if __name__ == "__main__":
    unittest.main()
