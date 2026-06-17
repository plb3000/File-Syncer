from __future__ import annotations

import unittest

from vidsync.catalog import FileEntry
from vidsync.compare import build_report


def entry(
    drive: str,
    relpath: str,
    *,
    size: int = 10,
    mtime: float = 1000.0,
    sha256: str | None = None,
) -> FileEntry:
    return FileEntry(
        drive=drive,
        relpath=relpath,
        name=relpath.rsplit("/", 1)[-1],
        size=size,
        mtime=mtime,
        sha256=sha256,
        last_seen=1.0,
    )


class CompareTests(unittest.TestCase):
    def test_categories_for_basic_diff(self) -> None:
        report = build_report(
            [
                entry("intern", "same.mp4", size=10, mtime=100),
                entry("intern", "left.mp4", size=20, mtime=100),
                entry("intern", "conflict.mp4", size=30, mtime=100),
            ],
            [
                entry("portabel", "same.mp4", size=10, mtime=100),
                entry("portabel", "right.mp4", size=40, mtime=100),
                entry("portabel", "conflict.mp4", size=31, mtime=100),
            ],
        )

        self.assertEqual(report.summary["in_sync"]["count"], 1)
        self.assertEqual(report.summary["only_intern"]["count"], 1)
        self.assertEqual(report.summary["only_portabel"]["count"], 1)
        self.assertEqual(report.summary["conflict"]["count"], 1)

    def test_hash_conflict_wins_even_when_size_and_mtime_match(self) -> None:
        report = build_report(
            [entry("intern", "clip.mp4", size=12, mtime=100, sha256="a" * 64)],
            [entry("portabel", "clip.mp4", size=12, mtime=100, sha256="b" * 64)],
        )

        self.assertEqual(report.summary["conflict"]["count"], 1)
        self.assertIn("SHA-256", report.items[0].reason)

    def test_path_independent_match(self) -> None:
        report = build_report(
            [entry("intern", "kamera/foo.mp4", size=12, mtime=100)],
            [entry("portabel", "backup/foo.mp4", size=12, mtime=100)],
        )

        self.assertEqual(report.summary["in_sync"]["count"], 1)
        self.assertEqual(report.summary["only_intern"]["count"], 0)
        self.assertEqual(report.summary["only_portabel"]["count"], 0)


if __name__ == "__main__":
    unittest.main()
