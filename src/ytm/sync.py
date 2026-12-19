from collections.abc import Callable

from . import auth, download, library

LIKED_NAME = "Liked Music"

# get_liked_songs is typed int (no None), so ask for more than anyone has
ALL = 5000


def sync_all(
    do_download: bool = False,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> dict:
    """Import liked songs and every library playlist in one pass.

    on_progress gets (done, total, label). The total only becomes exact once the
    playlist list has been fetched, so the first steps report against an
    estimate of two.
    """

    def note(done: int, total: int, label: str) -> None:
        if on_progress:
            on_progress(done, total, label)

    yt = auth.client()
    summary: dict = {"liked": 0, "playlists": []}

    note(0, 2, "Liked songs")
    liked = yt.get_liked_songs(limit=ALL).get("tracks", [])
    _import_tracks(LIKED_NAME, liked, remote_id=None, do_download=do_download)
    summary["liked"] = len(liked)

    note(1, 2, "Playlist list")
    playlists = yt.get_library_playlists(limit=None)
    total = 1 + len(playlists)

    for index, playlist in enumerate(playlists, start=1):
        remote_id = playlist["playlistId"]
        name = playlist.get("title", remote_id)
        note(index, total, name)
        tracks = yt.get_playlist(remote_id, limit=None).get("tracks", [])
        _import_tracks(name, tracks, remote_id=remote_id, do_download=do_download)
        summary["playlists"].append((name, len(tracks)))

    note(total, total, "Done")
    return summary


def _import_tracks(
    playlist_name: str,
    tracks: list[dict],
    remote_id: str | None,
    do_download: bool,
) -> None:
    library.create_playlist(playlist_name, remote_id=remote_id)
    for track in tracks:
        video_id = track.get("videoId")
        if not video_id:
            continue
        artists = ", ".join(a["name"] for a in (track.get("artists") or []) if a.get("name"))
        album = track.get("album")
        if do_download:
            download.download(video_id, title=track.get("title"), artist=artists or None)
        else:
            library.upsert_track(
                video_id=video_id,
                title=track.get("title", video_id),
                artist=artists or None,
                album=album.get("name") if isinstance(album, dict) else album,
                duration_s=track.get("duration_seconds"),
                filepath="",
            )
        library.add_to_playlist(playlist_name, video_id)
