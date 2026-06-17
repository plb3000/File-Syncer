from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vidsync.api import _load_state, _save_last_backup
from vidsync.config import load_config


class StateTests(unittest.TestCase):
    def test_last_backup_state_is_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source"
            target = base / "target"
            source.mkdir()
            target.mkdir()
            config = base / "config.yaml"
            db_path = base / "catalog.sqlite3"
            config.write_text(
                f"""
drives:
  intern:
    root: "{source.as_posix()}"
  portabel:
    root: "{target.as_posix()}"
database:
  path: "{db_path.as_posix()}"
file_extensions: []
""",
                encoding="utf-8",
            )
            cfg = load_config(config)

            _save_last_backup(cfg, {"copied": 2, "skipped": 1, "errors": 0, "bytes": 42})
            state = _load_state(cfg)

            self.assertEqual(state["last_backup"]["copied"], 2)
            self.assertEqual(state["last_backup"]["skipped"], 1)
            self.assertEqual(state["last_backup"]["bytes"], 42)


if __name__ == "__main__":
    unittest.main()
