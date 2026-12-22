import json
import os
import shutil
from pathlib import Path


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    path = Path(base) / "ytm-cli"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    path = Path(base) / "ytm-cli"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_file() -> Path:
    return config_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(settings_file().read_text())
    except (OSError, ValueError):
        return {}


def save_settings(values: dict) -> None:
    settings_file().write_text(json.dumps(values, indent=2) + "\n")


def transparent() -> bool:
    """Whether the app leaves its background to the terminal's own."""
    return bool(load_settings().get("transparent", False))


def set_transparent(on: bool) -> None:
    values = load_settings()
    values["transparent"] = bool(on)
    save_settings(values)


def default_music_dir() -> Path:
    return data_dir() / "music"


def music_dir() -> Path:
    """Where downloads land; overridable from the settings screen."""
    custom = load_settings().get("music_dir")
    path = Path(custom).expanduser() if custom else default_music_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def set_music_dir(path: str | None) -> Path:
    """Point downloads somewhere else. Files already on disk keep working,
    because the library stores absolute paths."""
    values = load_settings()
    if path:
        values["music_dir"] = str(Path(path).expanduser())
    else:
        values.pop("music_dir", None)
    save_settings(values)
    return music_dir()


def art_dir() -> Path:
    path = data_dir() / "art"
    path.mkdir(parents=True, exist_ok=True)
    return path


def auth_file() -> Path:
    return config_dir() / "auth_headers.json"


def db_file() -> Path:
    return data_dir() / "library.db"


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/ytm-cli-{os.getuid()}"
    path = Path(base) / "ytm-cli"
    path.mkdir(parents=True, exist_ok=True)
    return path


# unix socket paths are capped near 108 bytes, so this must stay short
def mpv_socket() -> Path:
    return runtime_dir() / "mpv.sock"


def mpv_pid_file() -> Path:
    return runtime_dir() / "mpv.pid"


def clear_downloads() -> int:
    """Delete every downloaded file. Returns how many were removed."""
    folder = music_dir()
    removed = 0
    for item in folder.iterdir():
        if item.is_file():
            item.unlink(missing_ok=True)
            removed += 1
    return removed


def reset_everything() -> None:
    """Back to a fresh install: downloads, library, artwork, login, settings."""
    for folder in (music_dir(), art_dir()):
        shutil.rmtree(folder, ignore_errors=True)
    for item in (db_file(), auth_file(), config_dir() / "cookies.txt", settings_file()):
        item.unlink(missing_ok=True)
