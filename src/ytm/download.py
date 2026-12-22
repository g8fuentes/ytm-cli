import threading
import time
from collections.abc import Callable
from pathlib import Path

import yt_dlp

from . import auth, config, library

AUDIO_FORMAT = "opus"

# parallel workers all start at once; a burst of simultaneous lookups is exactly
# what trips YouTube's rate limiting, so space the starts out a little
MIN_START_GAP = 0.4
_start_lock = threading.Lock()
_last_start = 0.0


def _pace() -> None:
    global _last_start
    with _start_lock:
        wait = _last_start + MIN_START_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_start = time.monotonic()


# what yt-dlp says when YouTube wants a signed-in session before serving
BOT_CHECK_SIGNS = ("not a bot", "sign in to confirm", "--cookies")

# set the first time YouTube asks; from then on requests go with cookies. Also
# remembered on disk for a while, so the next run does not fail once first.
_bot_check_seen = threading.Event()
BOT_CHECK_MEMORY = 12 * 3600


class BotCheck(Exception):
    """YouTube refused to serve the audio without a signed-in session."""


def is_bot_check(message: str) -> bool:
    text = message.lower()
    return any(sign in text for sign in BOT_CHECK_SIGNS)


def _bot_check_marker() -> Path:
    return config.data_dir() / "bot-check"


def bot_check_seen() -> bool:
    if _bot_check_seen.is_set():
        return True
    try:
        if time.time() - _bot_check_marker().stat().st_mtime < BOT_CHECK_MEMORY:
            _bot_check_seen.set()
            return True
    except OSError:
        pass
    return False


def mark_bot_check() -> None:
    _bot_check_seen.set()
    try:
        _bot_check_marker().touch()
    except OSError:
        pass


def _extract(options: dict, url: str) -> dict:
    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=True)


def _backoff(attempt: int) -> float:
    return min(2.0**attempt, 30.0)


def _sanitize(name: str) -> str:
    return "".join(c for c in name if c not in '/\\:*?"<>|').strip() or "untitled"


def has_file(track) -> bool:
    """True only when the track really has audio on disk.

    Synced tracks carry filepath="" until they are fetched, and Path("")
    normalises to Path("."), which exists -- so the emptiness must be checked
    first or every track looks downloaded.
    """
    return track is not None and bool(track.filepath) and Path(track.filepath).exists()


def is_downloaded(video_id: str) -> bool:
    return has_file(library.get_track(video_id))


def remove(video_id: str) -> bool:
    """Delete one downloaded file and forget its path. True if there was one."""
    track = library.get_track(video_id)
    if not has_file(track):
        return False
    Path(track.filepath).unlink(missing_ok=True)
    library.set_filepath(video_id, "")
    return True


def remove_all() -> int:
    """Delete every download and forget all paths. Returns how many files went."""
    removed = config.clear_downloads()
    library.clear_all_filepaths()
    return removed


def download(
    video_id: str,
    title: str | None = None,
    artist: str | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> library.Track:
    """Download a video's audio by id, convert it, tag it and register it in the library.

    on_progress is called with a whole percentage. It stops at 99 when the
    transfer finishes, because ffmpeg still has to extract the audio after that.
    """
    existing = library.get_track(video_id)
    if has_file(existing):
        return existing

    out_dir = config.music_dir()
    outtmpl = str(out_dir / "%(id)s.%(ext)s")

    ydl_opts = {
        # opus at the source means the postprocessor only remuxes, no re-encode
        "format": "bestaudio[acodec=opus]/bestaudio/best",
        "outtmpl": outtmpl,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": AUDIO_FORMAT,
            },
            {"key": "FFmpegMetadata"},
        ],
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        # YouTube throttles a single long unbroken transfer down to a crawl;
        # asking in 10MB ranges keeps every request at full speed
        "http_chunk_size": 10 * 1024 * 1024,
        "concurrent_fragment_downloads": 4,
        # when it answers 429 instead, back off exponentially and try again
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "retry_sleep_functions": {
            "http": _backoff,
            "fragment": _backoff,
            "extractor": _backoff,
        },
        "socket_timeout": 20,
        # keep the deciphered player script between runs instead of refetching it
        "cachedir": str(config.data_dir() / "yt-dlp-cache"),
    }

    if on_progress:

        def hook(event: dict) -> None:
            if event.get("status") == "downloading":
                total = event.get("total_bytes") or event.get("total_bytes_estimate") or 0
                if total:
                    done = event.get("downloaded_bytes") or 0
                    on_progress(min(99, int(done * 100 / total)))
            elif event.get("status") == "finished":
                on_progress(99)

        ydl_opts["progress_hooks"] = [hook]

    url = f"https://music.youtube.com/watch?v={video_id}"
    _pace()
    jar = auth.cookie_jar() if bot_check_seen() else None
    try:
        info = _extract({**ydl_opts, "cookiefile": str(jar)} if jar else ydl_opts, url)
    except yt_dlp.utils.DownloadError as exc:
        if not is_bot_check(str(exc)):
            raise
        mark_bot_check()
        jar = jar or auth.cookie_jar()
        if jar is None:
            raise BotCheck(
                "YouTube wants to confirm this is not a bot. Run 'ytm auth login' "
                "and downloads and streams will go through your session."
            ) from exc
        try:
            info = _extract({**ydl_opts, "cookiefile": str(jar)}, url)
        except yt_dlp.utils.DownloadError as again:
            if is_bot_check(str(again)):
                raise BotCheck(
                    "YouTube is blocking this connection even with your session. "
                    "Wait a few minutes, or log in again with a fresh cookie."
                ) from again
            raise

    filepath = out_dir / f"{video_id}.{AUDIO_FORMAT}"
    final_title = title or info.get("title") or video_id
    final_artist = artist or info.get("artist") or info.get("uploader")
    duration = info.get("duration")

    library.upsert_track(
        video_id=video_id,
        title=final_title,
        artist=final_artist,
        album=info.get("album"),
        duration_s=duration,
        filepath=str(filepath),
    )
    return library.get_track(video_id)
