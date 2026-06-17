from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vidsync.catalog import Catalog
from vidsync.scanner import scan_drive


class ScannerTests(unittest.TestCase):
    def test_excluded_dirs_are_not_cataloged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "intern"
            root.mkdir()
            (root / "clip.mp4").write_bytes(b"video")
            (root / "model").mkdir()
            (root / "model" / "ignored.mp4").write_bytes(b"ignored")
            catalog = Catalog(base / "vidsync.sqlite3")

            result = scan_drive(
                "intern",
                root,
                {".mp4"},
                catalog,
                exclude_dirs={"model"},
            )

            self.assertEqual(result.files, 1)
            self.assertEqual([entry.relpath for entry in catalog.list_files("intern")], ["clip.mp4"])


if __name__ == "__main__":
    unittest.main()
