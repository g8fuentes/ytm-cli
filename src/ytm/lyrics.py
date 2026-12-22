"""Song lyrics from YouTube Music, timed per line when it has them.

YouTube Music licenses lyrics from LyricFind and Musixmatch; many come with a
start and end time for every line, which is what drives the karaoke view.
Results are cached on disk, including "this song has none", so each song is
looked up once.
"""

import json
from pathlib import Path

from ytmusicapi import YTMusic

from . import config


def cache_dir() -> Path:
    path = config.data_dir() / "lyrics"
    path.mkdir(parents=True, exist_ok=True)
    return path


def fetch(video_id: str) -> dict:
    """{"lines": [{"start": ms, "end": ms, "text": str}], "timed": bool, "source": str}

    lines is empty when the song has no lyrics; start/end are None when the
    lyrics are untimed.
    """
    path = cache_dir() / f"{video_id}.json"
    if path.exists():
        try:
            return json.loads(path.read_text())
        except ValueError:
            pass

    result = _from_youtube(video_id)
    path.write_text(json.dumps(result))
    return result


def _from_youtube(video_id: str) -> dict:
    empty = {"lines": [], "timed": False, "source": ""}
    # Anonymous on purpose. Timed lyrics come through YouTube's mobile client,
    # which rejects the browser-cookie login with HTTP 400; lyrics need no
    # account, and signed out the same request returns them timed.
    yt = YTMusic()
    browse_id = yt.get_watch_playlist(video_id, limit=1).get("lyrics")
    if not browse_id:
        return empty
    try:
        found = yt.get_lyrics(browse_id, timestamps=True)
    except Exception:
        found = yt.get_lyrics(browse_id)  # plain text still beats nothing
    if not found or not found.get("lyrics"):
        return empty

    source = str(found.get("source") or "").removeprefix("Source: ")
    raw = found["lyrics"]
    if found.get("hasTimestamps") and isinstance(raw, list):
        lines = [
            {"start": line.start_time, "end": line.end_time, "text": line.text}
            for line in raw
        ]
        return {"lines": lines, "timed": True, "source": source}

    text = raw if isinstance(raw, str) else "\n".join(getattr(l, "text", str(l)) for l in raw)
    lines = [{"start": None, "end": None, "text": t} for t in text.splitlines()]
    return {"lines": lines, "timed": False, "source": source}


def current_index(lines: list[dict], position_ms: float) -> int | None:
    """The line being sung at position_ms, or None before the first one."""
    found = None
    for index, line in enumerate(lines):
        if line["start"] is None or line["start"] > position_ms:
            break
        found = index
    return found
