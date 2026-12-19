"""Album art: fetched once, trimmed to the square cover, cached on disk.

The interface draws it with textual-image, which uses the terminal's own image
protocol (kitty graphics, or sixel) at full resolution and only falls back to
coloured half-blocks when the terminal has neither.
"""

from io import BytesIO
from pathlib import Path

from . import config

# every video exposes thumbnails at predictable paths; best first, and the
# biggest one does not exist for every video
THUMB_URLS = (
    "https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
    "https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    "https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
)
SIZE = 512


def cached_path(video_id: str) -> Path:
    return config.art_dir() / f"{video_id}.cover.png"


def _square_cover(raw: bytes):
    """Thumbnails are 16:9 or 4:3 frames with the cover in the middle and black
    bars around it: cut the bars, then keep the centred square."""
    from PIL import Image

    image = Image.open(BytesIO(raw)).convert("RGB")
    box = image.convert("L").point(lambda v: 255 if v > 24 else 0).getbbox()
    if box:
        image = image.crop(box)
    side = min(image.size)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    return image.resize((SIZE, SIZE))


def fetch(video_id: str) -> Path | None:
    """The cover on disk, downloading it the first time."""
    path = cached_path(video_id)
    if path.exists() and path.stat().st_size:
        return path
    try:
        import requests
    except ImportError:
        return None
    for url in THUMB_URLS:
        try:
            response = requests.get(
                url.format(video_id=video_id),
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0"},
            )
        except Exception:
            continue
        # a missing size answers 404 with a grey placeholder; skip it
        if response.status_code != 200 or len(response.content) < 2000:
            continue
        try:
            _square_cover(response.content).save(path, "PNG")
        except Exception:
            continue
        return path
    return None
