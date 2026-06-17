from __future__ import annotations

import shutil
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from vidsync.api import create_app
from vidsync.config import ConfigError, load_config


PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.yaml"


def main() -> int:
    if not CONFIG_PATH.exists() and EXAMPLE_CONFIG_PATH.exists():
        shutil.copy2(EXAMPLE_CONFIG_PATH, CONFIG_PATH)
        print(f"config.yaml wurde aus der Vorlage erstellt: {CONFIG_PATH}")
        print("Bitte pruefe die Laufwerkspfade, bevor du echte Sync-Aktionen ausfuehrst.")

    try:
        cfg = load_config(CONFIG_PATH)
    except ConfigError as exc:
        print(exc)
        return 1

    app = create_app(CONFIG_PATH)
    url = f"http://{cfg.server.host}:{cfg.server.port}"
    threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    print(f"VidSync startet auf {url}")
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, log_level="info")
    return 0


def _open_browser(url: str) -> None:
    time.sleep(1.0)
    webbrowser.open(url)


if __name__ == "__main__":
    raise SystemExit(main())
