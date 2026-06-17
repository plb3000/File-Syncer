from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from vidsync.api import _browse_payload, _capacity_warnings, _plan_warnings, _raise_for_unsafe_roots, _settings_payload
from vidsync.sync import CopyAction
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

    def test_capacity_warning_when_plan_exceeds_free_space(self) -> None:
        warnings = _capacity_warnings(
            20,
            {"portabel": {"available": True, "free": 10, "total": 100}},
        )

        self.assertTrue(warnings)

    def test_plan_warnings_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source"
            target = base / "target"
            source.mkdir()
            target.mkdir()
            config = base / "config.yaml"
            config.write_text(
                f"""
drives:
  intern:
    root: "{source.as_posix()}"
  portabel:
    root: "{target.as_posix()}"
options:
  show_safety_warnings: false
database:
  path: "{(base / 'db.sqlite3').as_posix()}"
""",
                encoding="utf-8",
            )
            cfg = load_config(config)

            warnings = _plan_warnings(
                [CopyAction("a", "copy", "intern", "a", "portabel", "a", 10**12)],
                cfg,
            )

            self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
