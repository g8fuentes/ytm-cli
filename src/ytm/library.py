import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    video_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    artist TEXT,
    album TEXT,
    duration_s INTEGER,
    filepath TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    remote_id TEXT
);

CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    video_id TEXT NOT NULL REFERENCES tracks(video_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    PRIMARY KEY (playlist_id, video_id)
);
"""


@dataclass
class Track:
    video_id: str
    title: str
    artist: str | None
    album: str | None
    duration_s: int | None
    filepath: str
    added_at: str


# Reads are hot: the queue view and every repaint ask for the same rows, and the
# library runs to thousands of tracks. Everything here is process-local and gets
# dropped wholesale on any write, which is cheap and impossible to get stale.
_cache: dict = {}


def invalidate() -> None:
    _cache.clear()


@contextmanager
def connect():
    conn = sqlite3.connect(config.db_file())
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def upsert_track(
    video_id: str,
    title: str,
    artist: str | None,
    album: str | None,
    duration_s: int | None,
    filepath: str,
) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO tracks (video_id, title, artist, album, duration_s, filepath)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                title=excluded.title,
                artist=excluded.artist,
                album=excluded.album,
                duration_s=excluded.duration_s,
                -- a metadata-only sync must not erase the path of a track
                -- that has already been downloaded
                filepath=CASE
                    WHEN excluded.filepath != '' THEN excluded.filepath
                    ELSE tracks.filepath
                END
            """,
            (video_id, title, artist, album, duration_s, filepath),
        )
    invalidate()


def get_track(video_id: str) -> Track | None:
    key = ("track", video_id)
    if key not in _cache:
        with connect() as conn:
            row = conn.execute("SELECT * FROM tracks WHERE video_id = ?", (video_id,)).fetchone()
            _cache[key] = Track(**dict(row)) if row else None
    return _cache[key]


def list_tracks() -> list[Track]:
    if "tracks" not in _cache:
        with connect() as conn:
            rows = conn.execute("SELECT * FROM tracks ORDER BY added_at DESC").fetchall()
            _cache["tracks"] = [Track(**dict(r)) for r in rows]
    return _cache["tracks"]


def downloaded_tracks() -> list[Track]:
    """Only tracks with audio on disk: what plays offline."""
    if "downloaded" not in _cache:
        _cache["downloaded"] = [
            t for t in list_tracks() if t.filepath and os.path.exists(t.filepath)
        ]
    return _cache["downloaded"]


def tracks_by_id() -> dict[str, Track]:
    """Lookup table for resolving mpv's queue entries back to real titles."""
    if "by_id" not in _cache:
        _cache["by_id"] = {t.video_id: t for t in list_tracks()}
    return _cache["by_id"]


def delete_track(video_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM tracks WHERE video_id = ?", (video_id,))
    invalidate()


def set_filepath(video_id: str, filepath: str) -> None:
    """Record (or, with an empty string, forget) where a track's audio lives."""
    with connect() as conn:
        conn.execute("UPDATE tracks SET filepath = ? WHERE video_id = ?", (filepath, video_id))
    invalidate()


def clear_all_filepaths() -> None:
    with connect() as conn:
        conn.execute("UPDATE tracks SET filepath = ''")
    invalidate()


def create_playlist(name: str, remote_id: str | None = None) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO playlists (name, remote_id) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET remote_id=excluded.remote_id "
            "RETURNING id",
            (name, remote_id),
        )
        created = cur.fetchone()[0]
    invalidate()
    return created


def list_playlists() -> list[sqlite3.Row]:
    if "playlists" not in _cache:
        with connect() as conn:
            _cache["playlists"] = conn.execute(
                "SELECT * FROM playlists ORDER BY name"
            ).fetchall()
    return _cache["playlists"]


def add_to_playlist(playlist_name: str, video_id: str) -> None:
    with connect() as conn:
        pid = conn.execute("SELECT id FROM playlists WHERE name = ?", (playlist_name,)).fetchone()
        if pid is None:
            pid = conn.execute(
                "INSERT INTO playlists (name) VALUES (?) RETURNING id", (playlist_name,)
            ).fetchone()
        pid = pid[0]
        pos = conn.execute(
            "SELECT COALESCE(MAX(position) + 1, 0) FROM playlist_tracks WHERE playlist_id = ?",
            (pid,),
        ).fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO playlist_tracks (playlist_id, video_id, position) VALUES (?, ?, ?)",
            (pid, video_id, pos),
        )
    invalidate()


def playlist_tracks(playlist_name: str) -> list[Track]:
    key = ("playlist", playlist_name)
    if key in _cache:
        return _cache[key]
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT t.* FROM tracks t
            JOIN playlist_tracks pt ON pt.video_id = t.video_id
            JOIN playlists p ON p.id = pt.playlist_id
            WHERE p.name = ?
            ORDER BY pt.position
            """,
            (playlist_name,),
        ).fetchall()
        _cache[key] = [Track(**dict(r)) for r in rows]
        return _cache[key]
