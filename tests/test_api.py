from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from vidsync.api import _browse_payload, _raise_for_unsafe_roots, _settings_payload
from vidsync.config import load_config


class ApiTests(unittest.TestCase):
    def test_browse_lists_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source"
            backup = base / "backup"
            child = source / "child"
            source.mkdir()
            backup.mkdir()
            child.mkdir()
            config = base / "config.yaml"
            config.write_text(
                f"""
drives:
  intern:
    root: "{source.as_posix()}"
  portabel:
    root: "{backup.as_posix()}"
file_extensions: []
database:
  path: "{(base / 'db.sqlite3').as_posix()}"
""",
                encoding="utf-8",
            )
            cfg = load_config(config)
            data = _browse_payload(str(source), cfg)

            self.assertEqual(Path(data["path"]), source.resolve())
            self.assertIn({"name": "child", "path": str(child)}, data["directories"])

    def test_settings_exposes_file_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source"
            backup = base / "backup"
            source.mkdir()
            backup.mkdir()
            config = base / "config.yaml"
            config.write_text(
                f"""
drives:
  intern:
    root: "{source.as_posix()}"
  portabel:
    root: "{backup.as_posix()}"
file_extensions: [".txt"]
database:
  path: "{(base / 'db.sqlite3').as_posix()}"
""",
                encoding="utf-8",
            )
            cfg = load_config(config)
            data = _settings_payload(cfg)

            self.assertEqual(data["file_extensions"], [".txt"])

    def test_nested_roots_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source"
            target = source / "backup"
            target.mkdir(parents=True)

            with self.assertRaises(HTTPException):
                _raise_for_unsafe_roots(source, target)

    def test_identical_roots_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            with self.assertRaises(HTTPException):
                _raise_for_unsafe_roots(root, root)


if __name__ == "__main__":
    unittest.main()
