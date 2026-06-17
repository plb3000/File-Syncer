from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover - exercised by runtime setup
    raise RuntimeError(
        "PyYAML fehlt. Installiere die Abhaengigkeiten mit: pip install -r requirements.txt"
    ) from exc


DRIVE_NAMES = ("intern", "portabel")
DEFAULT_EXTENSIONS: tuple[str, ...] = ()


class ConfigError(ValueError):
    """Raised when config.yaml is missing required values."""


@dataclass(frozen=True)
class DriveConfig:
    root: Path


@dataclass(frozen=True)
class OptionsConfig:
    use_mtime_in_match: bool = True
    allow_delete: bool = False
    warn_large_copy_gb: int = 50
    warn_many_files: int = 500
    show_safety_warnings: bool = True


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass(frozen=True)
class AppConfig:
    config_path: Path
    project_root: Path
    drives: dict[str, DriveConfig]
    file_extensions: set[str]
    exclude_dirs: set[str]
    options: OptionsConfig
    server: ServerConfig
    database_path: Path

    def drive_root(self, drive: str) -> Path:
        if drive not in self.drives:
            raise ConfigError(f"Unbekanntes Laufwerk: {drive}")
        return self.drives[drive].root

    def drive_roots(self) -> dict[str, Path]:
        return {name: cfg.root for name, cfg in self.drives.items()}


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(
            f"Konfigurationsdatei nicht gefunden: {config_path}. "
            "Kopiere config.example.yaml nach config.yaml und trage die Laufwerkspfade ein."
        )

    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}

    if not isinstance(raw, dict):
        raise ConfigError("config.yaml muss ein YAML-Objekt enthalten.")

    project_root = config_path.parent
    drives = _load_drives(raw.get("drives"), project_root)
    extensions = _load_extensions(raw.get("file_extensions", raw.get("video_extensions")))
    exclude_dirs = _load_exclude_dirs(raw.get("exclude_dirs"))
    options = _load_options(raw.get("options"))
    server = _load_server(raw.get("server"))
    database_path = _load_database_path(raw.get("database"), project_root)

    return AppConfig(
        config_path=config_path,
        project_root=project_root,
        drives=drives,
        file_extensions=extensions,
        exclude_dirs=exclude_dirs,
        options=options,
        server=server,
        database_path=database_path,
    )


def save_config_values(
    path: str | Path,
    *,
    intern_root: str | None = None,
    portabel_root: str | None = None,
    exclude_dirs: list[str] | None = None,
    file_extensions: list[str] | None = None,
) -> None:
    config_path = Path(path).expanduser().resolve()
    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    if not isinstance(raw, dict):
        raw = {}

    drives = raw.setdefault("drives", {})
    if intern_root is not None:
        drives.setdefault("intern", {})["root"] = intern_root
    if portabel_root is not None:
        drives.setdefault("portabel", {})["root"] = portabel_root
    if exclude_dirs is not None:
        raw["exclude_dirs"] = _normalize_exclude_dirs(exclude_dirs)
    if file_extensions is not None:
        raw["file_extensions"] = _normalize_extensions(file_extensions)
        raw.pop("video_extensions", None)

    with config_path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(raw, handle, allow_unicode=True, sort_keys=False)


def _load_drives(value: Any, project_root: Path) -> dict[str, DriveConfig]:
    if not isinstance(value, dict):
        raise ConfigError("config.yaml braucht den Abschnitt 'drives'.")

    drives: dict[str, DriveConfig] = {}
    for name in DRIVE_NAMES:
        drive_data = value.get(name)
        if not isinstance(drive_data, dict) or not drive_data.get("root"):
            raise ConfigError(f"drives.{name}.root fehlt.")
        root = Path(str(drive_data["root"])).expanduser()
        if not root.is_absolute():
            root = project_root / root
        drives[name] = DriveConfig(root=root.resolve(strict=False))

    return drives


def _load_extensions(value: Any) -> set[str]:
    if value is None:
        extensions = DEFAULT_EXTENSIONS
    elif isinstance(value, list):
        extensions = value
    else:
        raise ConfigError("file_extensions muss eine Liste sein.")
    return set(_normalize_extensions(list(extensions)))


def _normalize_extensions(values: list[str]) -> list[str]:
    normalized = set()
    for item in values:
        ext = str(item).strip().lower()
        if not ext or ext == "*":
            continue
        if not ext.startswith("."):
            ext = f".{ext}"
        normalized.add(ext)
    return sorted(normalized)


def _load_exclude_dirs(value: Any) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list):
        raise ConfigError("exclude_dirs muss eine Liste sein.")
    return set(_normalize_exclude_dirs(value))


def _normalize_exclude_dirs(values: list[str]) -> list[str]:
    normalized = []
    seen = set()
    for item in values:
        name = str(item).strip().strip("/\\")
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(name)
    return normalized


def _load_options(value: Any) -> OptionsConfig:
    data = value if isinstance(value, dict) else {}
    return OptionsConfig(
        use_mtime_in_match=bool(data.get("use_mtime_in_match", True)),
        allow_delete=bool(data.get("allow_delete", False)),
        warn_large_copy_gb=int(data.get("warn_large_copy_gb", 50)),
        warn_many_files=int(data.get("warn_many_files", 500)),
        show_safety_warnings=bool(data.get("show_safety_warnings", True)),
    )


def _load_server(value: Any) -> ServerConfig:
    data = value if isinstance(value, dict) else {}
    host = str(data.get("host", "127.0.0.1"))
    try:
        port = int(data.get("port", 8765))
    except (TypeError, ValueError) as exc:
        raise ConfigError("server.port muss eine Zahl sein.") from exc
    if port < 1 or port > 65535:
        raise ConfigError("server.port muss zwischen 1 und 65535 liegen.")
    return ServerConfig(host=host, port=port)


def _load_database_path(value: Any, project_root: Path) -> Path:
    data = value if isinstance(value, dict) else {}
    configured = data.get("path", "vidsync.sqlite3")
    path = Path(str(configured)).expanduser()
    if not path.is_absolute():
        path = project_root / path
    return path.resolve(strict=False)
