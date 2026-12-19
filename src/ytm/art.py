"""Album art, rendered into the terminal as half-block pixels."""

from pathlib import Path

from . import config

# every YouTube video exposes a thumbnail at a predictable path, so no API call
THUMB_URL = "https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def cached_path(video_id: str) -> Path:
    return config.art_dir() / f"{video_id}.jpg"


def fetch(video_id: str) -> Path | None:
    """Download the thumbnail once and keep it on disk."""
    path = cached_path(video_id)
    if path.exists() and path.stat().st_size:
        return path
    try:
        import requests

        response = requests.get(
            THUMB_URL.format(video_id=video_id),
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if response.status_code != 200 or not response.content:
            return None
        path.write_bytes(response.content)
    except Exception:
        return None
    return path


_rendered: dict[tuple[str, int], object] = {}


def pixels(video_id: str, width: int = 14):
    """A Rich renderable of the art, or None when it cannot be produced.

    The half-cell renderer packs two image rows into one terminal row, so the
    requested height is doubled to come out square-ish.
    """
    key = (video_id, width)
    if key in _rendered:  # decoding the jpeg on every track change is wasteful
        return _rendered[key]

    path = cached_path(video_id)
    if not (path.exists() and path.stat().st_size):
        return None
    try:
        from rich_pixels import Pixels

        _rendered[key] = Pixels.from_image_path(path, resize=(width, width))
    except Exception:
        return None
    return _rendered[key]
