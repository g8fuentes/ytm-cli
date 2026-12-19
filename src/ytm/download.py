from collections.abc import Callable
from pathlib import Path

import yt_dlp

from . import config, library

AUDIO_FORMAT = "opus"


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
        "format": "bestaudio/best",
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
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)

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
