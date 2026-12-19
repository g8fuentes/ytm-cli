from dataclasses import dataclass

from . import auth


@dataclass
class SearchResult:
    video_id: str
    title: str
    artist: str | None
    album: str | None
    duration: str | None


def _artists(item: dict) -> str | None:
    artists = item.get("artists") or []
    names = [a.get("name") for a in artists if a.get("name")]
    return ", ".join(names) if names else None


def search(query: str, filter_: str = "songs", limit: int = 10) -> list[SearchResult]:
    yt = auth.client()
    results = yt.search(query, filter=filter_, limit=limit)[:limit]
    out = []
    for item in results:
        video_id = item.get("videoId")
        if not video_id:
            continue
        album = item.get("album")
        out.append(
            SearchResult(
                video_id=video_id,
                title=item.get("title", "?"),
                artist=_artists(item),
                album=album.get("name") if isinstance(album, dict) else album,
                duration=item.get("duration"),
            )
        )
    return out
