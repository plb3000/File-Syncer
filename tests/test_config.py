from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vidsync.config import load_config, save_config_values


class ConfigTests(unittest.TestCase):
    def test_file_extensions_empty_means_all_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            source = Path(tmp) / "source"
            backup = Path(tmp) / "backup"
            source.mkdir()
            backup.mkdir()
            path.write_text(
                """
drives:
  intern:
    root: source
  portabel:
    root: backup
file_extensions: []
exclude_dirs: ["model"]
""",
                encoding="utf-8",
            )

            cfg = load_config(path)

            self.assertEqual(cfg.file_extensions, set())
            self.assertEqual(cfg.exclude_dirs, {"model"})

    def test_save_config_updates_extensions_and_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                """
drives:
  intern:
    root: old-source
  portabel:
    root: old-backup
video_extensions: [".mp4"]
""",
                encoding="utf-8",
            )

            save_config_values(
                path,
                intern_root="C:/source",
                portabel_root="D:/backup",
                exclude_dirs=["model", "cache"],
                file_extensions=["jpg", ".pdf", ""],
            )

            text = path.read_text(encoding="utf-8")
            self.assertIn("file_extensions", text)
            self.assertNotIn("video_extensions", text)
            cfg = load_config(path)
            self.assertEqual(cfg.file_extensions, {".jpg", ".pdf"})
            self.assertEqual(cfg.exclude_dirs, {"model", "cache"})


if __name__ == "__main__":
    unittest.main()
