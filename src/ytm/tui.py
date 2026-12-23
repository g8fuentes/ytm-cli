"""Full-screen player: navigate with the arrow keys, act with single keys.

Track titles come from YouTube and routinely contain square brackets (for
example "Song [Metal Version]", or unbalanced ones like "Song[Slowed + Reverb[").
Textual would parse those as markup tags, so every dynamic string here is built
with Content, which styles spans without parsing markup at all.

Performance notes, since the library runs to thousands of tracks:
- lists are OptionLists, which draw lines instead of mounting a widget per row;
- mpv is polled off the UI thread, all properties in one socket round trip;
- library reads come from an in-memory cache dropped on every write.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.widgets import (
    ContentSwitcher,
    Input,
    OptionList,
    ProgressBar,
    Static,
    Tab,
    Tabs,
)

# textual-image probes the terminal for kitty/sixel support at import time,
# which only works before the app takes the terminal over. The probe divides by
# the terminal size and can blow up on a terminal that reports none; artwork is
# not worth crashing over, so the player just goes without it then.
import logging

# an unanswered probe is handled inside textual-image but logged as a warning
# with a full traceback, which would flash on screen before the interface
logging.getLogger("textual_image").setLevel(logging.ERROR)
try:
    from textual_image.widget import Image as CoverImage
except Exception:
    CoverImage = None

from . import (
    art,
    auth,
    config,
    download,
    library,
    lyrics,
    media,
    notify,
    player,
    search,
    sync,
    themes,
)
from .help_screen import HelpScreen
from .lyrics_view import LyricsView
from .settings_screen import SettingsScreen
from .theme_screen import ThemeScreen

POLL_SECONDS = 0.5
LIBRARY_ROW = "All downloads"
DOWNLOAD_WORKERS = 8
# how long to let a stream resolve before assuming it will not start. YouTube's
# pre-roll ad window alone makes 10-15s to first audio normal, so anything
# shorter warns about streams that are about to start fine
STREAM_GRACE = 25.0
LYRICS_RETRY_SECONDS = 30

PLAYING, PAUSED, IDLE = "▶", "‖", "·"
LOCAL, REMOTE, GETTING = "●", "○", "↓"


def _clock(seconds: float | None) -> str:
    total = int(seconds or 0)
    return f"{total // 60}:{total % 60:02d}"


def _fit(text: str, width: int) -> str:
    if width <= 1 or len(text) <= width:
        return text
    return text[: width - 1] + "…"


def _video_id(entry: dict) -> str | None:
    """mpv knows a stream URL or a local path; both carry the video id."""
    name = entry.get("filename", "")
    if "v=" in name:
        return name.rsplit("v=", 1)[-1][:11]
    return Path(name).stem or None


class KeyHint(Static):
    """The "? keys" hint beside the tabs; clicking it opens the help too."""

    def on_click(self) -> None:
        self.app.action_help()


def _is_playing(status: dict) -> bool:
    position_in_queue = status.get("playlist_pos")
    return bool(
        status.get("running")
        and status.get("playlist_count")
        and position_in_queue is not None
        and position_in_queue >= 0
    )


class SeekBar(Static):
    """One solid row; click anywhere on it, or drag along it, to seek there."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.fraction: float | None = None
        self.dragging: float | None = None

    def draw(self, fraction: float | None) -> None:
        if self.dragging is not None:
            return  # the pointer owns the bar until it lets go
        self.fraction = fraction
        self._paint(fraction)

    def _paint(self, fraction: float | None) -> None:
        width = max(self.size.width, 10)
        c = self.app.palette()
        if fraction is None:
            self.update(Content.assemble(("█" * width, c["track"])))
            return
        filled = int(width * max(0.0, min(fraction, 1.0)))
        self.update(
            Content.assemble(("█" * filled, c["fill"]), ("█" * (width - filled), c["track"]))
        )

    def _at(self, x: int) -> float:
        return max(0.0, min(x / max(self.size.width, 1), 1.0))

    def on_mouse_down(self, event) -> None:
        if self.fraction is None:
            return  # nothing playing, nothing to seek
        self.capture_mouse()
        self.dragging = self._at(event.x)
        self._paint(self.dragging)

    def on_mouse_move(self, event) -> None:
        if self.dragging is not None:
            self.dragging = self._at(event.x)
            self._paint(self.dragging)

    def on_mouse_up(self, event) -> None:
        if self.dragging is None:
            return
        target = self._at(event.x)
        self.release_mouse()
        self.dragging = None
        self.fraction = target
        self._paint(target)
        self.app.seek_to(target)


class NowPlaying(Vertical):
    """Title, then the seek bar, then everything else about the song."""

    def compose(self) -> ComposeResult:
        yield Static(id="nowtitle")
        yield SeekBar(id="seekbar")
        yield Static(id="nowdetails")

    def render_status(
        self, status: dict, heading: str | None = None, track: "library.Track | None" = None
    ) -> None:
        title = self.query_one("#nowtitle", Static)
        bar = self.query_one("#seekbar", SeekBar)
        details = self.query_one("#nowdetails", Static)
        c = self.app.palette()

        if not _is_playing(status):
            title.update(Content.assemble("\n", (f"{IDLE}  Nothing playing", "dim")))
            bar.draw(None)
            details.update("")
            return

        paused = bool(status.get("paused"))
        width = max(title.size.width, 20)
        title.update(
            Content.assemble(
                "\n",
                (f"{PAUSED if paused else PLAYING}  ", f"bold {c['warn'] if paused else c['ok']}"),
                (_fit(heading or status.get("title") or "?", width - 4), "bold"),
            )
        )

        position, duration = status.get("position"), status.get("duration")
        bar.draw((position or 0) / duration if duration else 0.0)

        index = (status.get("playlist_pos") or 0) + 1
        count = status.get("playlist_count") or 0
        remaining = max((duration or 0) - (position or 0), 0)
        line_one = [
            (f"{_clock(position)} / {_clock(duration)}", "bold"),
            (f"  -{_clock(remaining)}", "dim"),
            ("   ·   ", "dim"),
            ("paused" if paused else "playing", c["warn"] if paused else c["ok"]),
            ("   ·   ", "dim"),
            f"track {index} of {count}",
            ("   ·   ", "dim"),
            f"volume {int(status.get('volume') or 0)}%",
        ]

        album = (track.album if track else None) or status.get("album")
        current = next((e for e in status.get("playlist", []) if e.get("current")), {})
        streaming = "://" in current.get("filename", "")
        source = ["streaming" if streaming else "on disk"]
        if status.get("codec"):
            source.append(str(status["codec"]))
        if status.get("bitrate"):
            source.append(f"{int(status['bitrate']) // 1000} kbps")
        if status.get("samplerate"):
            source.append(f"{int(status['samplerate']) / 1000:g} kHz")
        line_two = []
        if album:
            line_two += [("album ", "dim"), album, ("   ·   ", "dim")]
        line_two.append((" · ".join(source), "dim"))

        details.update(Content.assemble(*line_one, "\n", *line_two))


class YtmApp(App):
    """Keyboard-driven YouTube Music player."""

    # ctrl+s opens settings and ctrl+p plays a playlist, so the palette is off
    ENABLE_COMMAND_PALETTE = False

    CSS = """
    #topbar { height: 2; }
    #tabbar { width: 1fr; }
    #keyhint { width: auto; height: 2; padding: 0 2; content-align: right middle; color: $text-muted; }
    #keyhint:hover { color: $accent; }
    #switcher { height: 1fr; }
    #library { height: 1fr; }
    OptionList { height: 1fr; border: round $panel-lighten-2; background: $surface; }
    OptionList:focus { border: round $accent; }
    #playlists { width: 30%; }
    #tracks { width: 1fr; }
    #queue { width: 1fr; }
    #now { dock: bottom; height: 22%; min-height: 9; padding: 0 1; background: $surface; }
    #art { width: auto; min-width: 18; height: 100%; margin: 0 2 0 0; }
    #nowtext { width: 1fr; height: 100%; }
    #nowtitle { height: 3; }
    #seekbar { height: 1; margin: 0 0 1 0; }
    #nowdetails { height: auto; }
    #sync { dock: bottom; height: 1; display: none; padding: 0 1; }
    #sync.visible { display: block; }
    #synclabel { width: 32; color: $text-muted; }
    #syncbar { width: 1fr; }
    #search { dock: bottom; display: none; border: round $accent; }
    #search.visible { display: block; }

    /* transparent background: these paint the terminal's default colour, so a
       translucent terminal (kitty background_opacity, a compositor) shows
       through; text, borders, highlights and the seek bar keep the theme */
    App.-transparent Screen,
    App.-transparent #topbar, App.-transparent Tabs, App.-transparent Tab,
    App.-transparent #switcher, App.-transparent #library,
    App.-transparent OptionList, App.-transparent LyricsView,
    App.-transparent #now, App.-transparent #nowtext, App.-transparent #art,
    App.-transparent #sync, App.-transparent #search, App.-transparent #keyhint {
        background: ansi_default;
    }
    """

    BINDINGS = [
        Binding("tab", "switch_tab", "tabs", priority=True),
        Binding("question_mark", "help", "keys"),
        Binding("space", "play_pause", "play/pause"),
        Binding("n", "next_track", "next"),
        Binding("b", "prev_track", "prev"),
        Binding("plus_sign,equals_sign", "volume_up", "vol+"),
        Binding("minus", "volume_down", "vol-"),
        Binding("ctrl+p", "play_all", "play all"),
        Binding("l", "play_liked", "liked"),
        Binding("a", "queue_selected", "queue"),
        Binding("d", "download_selected", "download"),
        Binding("x", "remove_download", "undownload"),
        Binding("c", "clear_queue", "clear"),
        Binding("s", "sync", "sync"),
        Binding("ctrl+s", "settings", "settings"),
        Binding("ctrl+t", "themes", "themes"),
        Binding("slash", "start_search", "search"),
        Binding("left", "focus_playlists", "playlists", show=False),
        Binding("right", "focus_tracks", "tracks", show=False),
        Binding("escape", "cancel_search", "cancel", show=False),
        Binding("q", "quit", "quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[str] = []
        self.tracks: list[library.Track] = []
        self.track_index: dict[str, int] = {}
        self.current_row: str | None = None
        self.pane = "playlists"
        self.progress: dict[str, int] = {}
        self.queue_signature: tuple | None = None
        self.art_for: str | None = None
        self.polling = False
        self.refresh_pending = False
        self.last_snapshot: tuple = ({"running": False}, None, None)
        self.announced_for: str | None = None
        self.lyrics_for: str | None = None
        self.lyrics_retry_at: dict[str, float] = {}
        # (position in seconds, when it was read, stopped?) from the last poll
        self.song_clock: tuple = (0.0, time.monotonic(), True)
        # search results are not in the library, but still need titles
        self.search_tracks: dict[str, library.Track] = {}
        self._palette: dict = {}
        self._palette_for: str | None = None
        # the stream Enter asked for last, retried with cookies on a bot check
        self.last_stream: tuple[str, str] | None = None  # (title, url)
        self.last_stream_at = 0.0
        self.retried_streams: set[str] = set()
        # one pool for the whole app, so the cap holds however many requests pile up
        self.pool = ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS)
        # Bluetooth buttons and media keys
        self.media = media.MediaControls(self.media_command)

    def compose(self) -> ComposeResult:
        # Tabs + ContentSwitcher rather than TabbedContent, which has no room for
        # anything else on the tab row; the "? keys" hint sits at its right end
        with Horizontal(id="topbar"):
            yield Tabs(
                Tab("Playlists", id="tab-library"),
                Tab("Queue", id="tab-queue"),
                Tab("Lyrics", id="tab-lyrics"),
                id="tabbar",
            )
            yield KeyHint(Content.assemble(("?", "bold"), " keys"), id="keyhint")
        with ContentSwitcher(initial="library", id="switcher"):
            with Horizontal(id="library"):
                yield OptionList(id="playlists")
                yield OptionList(id="tracks")
            yield OptionList(id="queue")
            yield LyricsView(id="lyrics")
        yield Input(placeholder="Search YouTube Music...", id="search")
        with Horizontal(id="sync"):
            yield Static(id="synclabel")
            yield ProgressBar(id="syncbar", total=100, show_eta=False)
        with Horizontal(id="now"):
            yield CoverImage(id="art") if CoverImage else Static(id="art")
            yield NowPlaying(id="nowtext")

    def on_mount(self) -> None:
        self.title = "ytm"
        for theme in themes.all_themes():
            self.register_theme(theme)
        if themes.saved() in self.available_themes:
            self.theme = themes.saved()
        self.theme_changed_signal.subscribe(self, self.on_theme_change)
        self.apply_transparency(config.transparent())
        self.query_one("#playlists", OptionList).border_title = Content("playlists")
        self.query_one("#queue", OptionList).border_title = Content("queue")
        self.load_playlists()
        self.set_interval(POLL_SECONDS, self.poll_player)
        self.run_worker(self.media.start(), group="media", exit_on_error=False)
        self.set_interval(0.1, self.follow_lyrics)
        self.query_one("#lyrics", LyricsView).show_message("Nothing playing.")
        self.query_one("#playlists", OptionList).focus()
        if not auth.is_logged_in():
            self.notify("Not logged in. Run 'ytm auth login', then press s.", timeout=6)

    def apply_transparency(self, on: bool) -> None:
        """Leave the background to the terminal, or paint the theme's.

        Textual normally converts the terminal's "default colour" into a solid
        RGB from its own palette, which is what hides a translucent terminal;
        ansi_color=True turns that conversion off. The theme's colours are RGB
        already, so they come out unchanged.
        """
        self.set_class(on, "-transparent")
        self.ansi_color = True if on else None
        # a class on the App does not restyle screens underneath a modal (the
        # switch lives in the settings modal), so reapply the stylesheet to all
        self.refresh_css(animate=False)

    def on_unmount(self) -> None:
        self.media.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        player.quit()

    # --- theme ---------------------------------------------------------------

    def palette(self) -> dict:
        """Colours for the hand-drawn parts, resolved from the active theme.

        CSS takes care of borders and backgrounds; the rows and the seek bar are
        built as Content, so they need concrete colours, cached per theme.
        """
        if self._palette_for != self.theme:
            v = self.get_css_variables()
            self._palette = {
                "ok": v.get("success", "green"),
                "warn": v.get("warning", "yellow"),
                "fill": v.get("primary", "green"),
                # base16 themes carry base02 for this; others fall back to panel
                "track": v.get("ytm-track") or v.get("panel", "#303030"),
            }
            self._palette_for = self.theme
        return self._palette

    def on_theme_change(self, _theme) -> None:
        """Repaint everything drawn with concrete colours."""
        self._palette_for = None
        self.queue_signature = None
        self.refresh_tracks()
        snap, heading, track = self.last_snapshot
        if self.query(NowPlaying):
            self.query_one(NowPlaying).render_status(snap, heading, track)
            self.refresh_queue(snap.get("playlist", []))

    def action_themes(self) -> None:
        self.push_screen(ThemeScreen())

    def on_descendant_focus(self, event) -> None:
        if event.widget.id in ("playlists", "tracks", "queue"):
            self.pane = event.widget.id

    # --- library ---------------------------------------------------------

    def load_playlists(self) -> None:
        self.rows = [LIBRARY_ROW, *(row["name"] for row in library.list_playlists())]
        listing = self.query_one("#playlists", OptionList)
        keep = listing.highlighted or 0
        listing.set_options([Content(name) for name in self.rows])
        listing.highlighted = min(keep, len(self.rows) - 1)
        if self.current_row not in self.rows:
            self.show_row(self.rows[0])

    def tracks_for(self, row: str) -> list[library.Track]:
        if row == LIBRARY_ROW:
            return library.downloaded_tracks()
        return library.playlist_tracks(row)

    def show_row(self, row: str) -> None:
        self.current_row = row
        self.set_tracks(self.tracks_for(row), row)

    def row_content(self, track: library.Track) -> Content:
        """One track line: icon, title, [percent] while it downloads, artist."""
        percent = self.progress.get(track.video_id)
        c = self.palette()
        if percent is not None:
            icon, tone = GETTING, c["warn"]
        elif track.filepath:  # cheap check; the cached library keeps it honest
            icon, tone = LOCAL, c["ok"]
        else:
            icon, tone = REMOTE, "dim"
        return Content.assemble(
            (f"{icon} ", tone),
            track.title,
            (f" [{percent}%]", c["warn"]) if percent is not None else "",
            (f"  — {track.artist}", "dim") if track.artist else "",
        )

    def set_tracks(self, tracks: list[library.Track], label: str) -> None:
        self.tracks = tracks
        self.track_index = {t.video_id: i for i, t in enumerate(tracks)}
        listing = self.query_one("#tracks", OptionList)
        keep = listing.highlighted
        listing.set_options([self.row_content(t) for t in tracks])
        listing.border_title = Content(f"{label} ({len(tracks)})")
        if keep is not None and tracks:
            listing.highlighted = min(keep, len(tracks) - 1)

    def update_row(self, video_id: str) -> None:
        """Repaint one line in place; progress never rebuilds the list."""
        index = self.track_index.get(video_id)
        if index is None or index >= len(self.tracks):
            return
        track = library.get_track(video_id) or self.tracks[index]
        self.tracks[index] = track
        self.query_one("#tracks", OptionList).replace_option_prompt_at_index(
            index, self.row_content(track)
        )

    def refresh_tracks(self) -> None:
        if self.current_row:
            self.show_row(self.current_row)

    def schedule_refresh(self) -> None:
        """Coalesce the burst of refreshes a parallel download batch produces."""
        if not self.refresh_pending:
            self.refresh_pending = True
            self.set_timer(0.6, self._do_refresh)

    def _do_refresh(self) -> None:
        self.refresh_pending = False
        self.refresh_tracks()

    # --- player view -----------------------------------------------------

    def poll_player(self) -> None:
        if not self.polling:  # never stack polls up behind a slow one
            self.polling = True
            self.poll_worker()

    def known_track(self, video_id: str | None) -> library.Track | None:
        if not video_id:
            return None
        return library.tracks_by_id().get(video_id) or self.search_tracks.get(video_id)

    @work(thread=True, group="poll")
    def poll_worker(self) -> None:
        try:
            snap = player.snapshot()
            self.watch_stream(snap)
            current = next((e for e in snap.get("playlist", []) if e.get("current")), None)
            video_id = _video_id(current) if current else None
            track = self.known_track(video_id)
            heading = None
            if track:
                heading = f"{track.artist} — {track.title}" if track.artist else track.title
            self.call_from_thread(self.apply_snapshot, snap, video_id, heading, track)
        except Exception:
            pass  # the app may be shutting down underneath us
        finally:
            self.polling = False

    def apply_snapshot(
        self,
        snap: dict,
        video_id: str | None,
        heading: str | None,
        track: library.Track | None = None,
    ) -> None:
        # before the early return: the buttons work with a dialog open too
        self.update_media(snap, video_id, track)
        found = self.query(NowPlaying)
        if not found:
            return
        self.last_snapshot = (snap, heading, track)
        found.first().render_status(snap, heading, track)
        self.refresh_queue(snap.get("playlist", []))
        if video_id != self.art_for:
            self.art_for = video_id
            self.show_art(video_id)
        # the lyrics clock: remember where mpv said it was and when, so the
        # karaoke view can step between polls without asking mpv again
        self.song_clock = (
            (snap.get("position") or 0.0),
            time.monotonic(),
            bool(snap.get("paused")) or not _is_playing(snap),
        )
        retry_ok = time.monotonic() >= self.lyrics_retry_at.get(video_id, 0.0)
        if video_id != self.lyrics_for and retry_ok:
            self.lyrics_for = video_id
            self.load_lyrics(video_id)
        if video_id and video_id != self.announced_for and _is_playing(snap):
            self.maybe_announce(video_id, snap, track)

    def update_media(self, snap: dict, video_id: str | None, track: library.Track | None) -> None:
        """Tell headsets, desktops and status bars what is playing."""
        song = None
        if video_id and _is_playing(snap):
            cover = art.cached_path(video_id)
            song = media.Song(
                video_id=video_id,
                title=(track.title if track else snap.get("title")) or "ytm",
                artist=track.artist if track else None,
                album=(track.album if track else None) or snap.get("album"),
                duration=(track.duration_s if track else None) or int(snap.get("duration") or 0),
                art_url=cover.as_uri() if cover.exists() else None,
            )
        self.media.update(
            song,
            bool(snap.get("paused")),
            snap.get("position") or 0.0,
            (snap.get("volume") or 0) / 100,
        )

    def maybe_announce(self, video_id: str, snap: dict, track: library.Track | None) -> None:
        """System notification for a new song, once there is a real title.

        Right after a stream is queued mpv may still report its URL as the
        title; then wait for a later poll rather than announce a URL.
        """
        if track:
            title = track.title
            body = " — ".join(x for x in (track.artist, track.album) if x)
        else:
            title = snap.get("title") or ""
            if not title or "://" in title or "watch?v=" in title:
                return
            body = snap.get("album") or ""
        self.announced_for = video_id
        self.announce(video_id, title, body)

    @work(thread=True, group="announce")
    def announce(self, video_id: str, title: str, body: str) -> None:
        # the cover doubles as the notification icon, so fetch it first
        cover = art.fetch(video_id)
        notify.song(title, body or "ytm", str(cover) if cover else None)

    def refresh_queue(self, entries: list[dict]) -> None:
        signature = tuple((e.get("id"), bool(e.get("current"))) for e in entries)
        if signature == self.queue_signature:
            return
        self.queue_signature = signature

        by_id = library.tracks_by_id()
        c = self.palette()
        options = []
        for position, entry in enumerate(entries, start=1):
            track = by_id.get(_video_id(entry) or "")
            name = (
                f"{track.artist} — {track.title}"
                if track and track.artist
                else (track.title if track else entry.get("title") or entry.get("filename", "?"))
            )
            playing = entry.get("current")
            options.append(
                Content.assemble(
                    (f"{PLAYING} " if playing else f"{position:>3}. ", c["ok"] if playing else "dim"),
                    (name, "bold") if playing else name,
                )
            )
        listing = self.query_one("#queue", OptionList)
        listing.set_options(options)
        listing.border_title = Content(f"queue ({len(entries)})")
        self.query_one("#tab-queue", Tab).label = f"Queue ({len(entries)})"

    def show_art(self, video_id: str | None) -> None:
        if CoverImage is None:
            return
        cover = self.query_one("#art", CoverImage)
        path = art.cached(video_id) if video_id else None
        if path:
            cover.image = str(path)
        else:
            cover.image = None
            if video_id:
                self.fetch_art(video_id)

    @work(thread=True, group="art")
    def fetch_art(self, video_id: str) -> None:
        path = art.fetch(video_id)
        if path:
            self.call_from_thread(self._art_ready, video_id, str(path))

    def _art_ready(self, video_id: str, path: str) -> None:
        if CoverImage is not None and self.art_for == video_id:
            self.query_one("#art", CoverImage).image = path

    # --- navigation -------------------------------------------------------

    def action_switch_tab(self) -> None:
        tabs = self.query_one("#tabbar", Tabs)
        order = ["tab-library", "tab-queue", "tab-lyrics"]
        current = order.index(tabs.active) if tabs.active in order else 0
        tabs.active = order[(current + 1) % len(order)]

    @on(Tabs.TabActivated, "#tabbar")
    def tab_changed(self, event: Tabs.TabActivated) -> None:
        """Keyboard or mouse, switching a tab shows its pane and focuses its list."""
        if event.tab.id == "tab-queue":
            self.query_one("#switcher", ContentSwitcher).current = "queue"
            self.query_one("#queue", OptionList).focus()
        elif event.tab.id == "tab-lyrics":
            self.query_one("#switcher", ContentSwitcher).current = "lyrics"
            view = self.query_one("#lyrics", LyricsView)
            view.focus()
            view.current = None  # re-centre on the current line when shown
            self.follow_lyrics()
        else:
            self.query_one("#switcher", ContentSwitcher).current = "library"
            self.query_one("#tracks", OptionList).focus()

    def show_library_tab(self) -> None:
        self.query_one("#tabbar", Tabs).active = "tab-library"
        self.query_one("#switcher", ContentSwitcher).current = "library"

    def seek_to(self, fraction: float) -> None:
        if player.is_running():
            self.send_seek(fraction)

    @work(thread=True, group="playback")
    def send_seek(self, fraction: float) -> None:
        player.seek_fraction(fraction)

    # --- lyrics -----------------------------------------------------------------

    def seek_seconds(self, seconds: float) -> None:
        """Clicking a lyric line jumps the song there."""
        if player.is_running():
            self.song_clock = (seconds, time.monotonic(), self.song_clock[2])
            self.send_seek_seconds(seconds)
            self.follow_lyrics()

    @work(thread=True, group="playback")
    def send_seek_seconds(self, seconds: float) -> None:
        player.seek_seconds(seconds)

    def load_lyrics(self, video_id: str | None) -> None:
        view = self.query_one("#lyrics", LyricsView)
        if not video_id:
            view.show_message("Nothing playing.")
            return
        view.show_message("Looking for lyrics…", video_id)
        self.fetch_lyrics(video_id)

    @work(thread=True, group="lyrics")
    def fetch_lyrics(self, video_id: str) -> None:
        try:
            found = lyrics.fetch(video_id)
        except Exception:
            found = None
        self._from_thread(self._lyrics_ready, video_id, found)

    def _lyrics_ready(self, video_id: str, found: dict | None) -> None:
        if self.lyrics_for != video_id:
            return  # the song moved on while this was loading
        view = self.query_one("#lyrics", LyricsView)
        if found is None:
            # retrying on every poll would ask YouTube twice a second, the kind
            # of burst that gets a client throttled; wait before the next try
            self.lyrics_retry_at[video_id] = time.monotonic() + LYRICS_RETRY_SECONDS
            view.show_message(
                f"Could not load lyrics right now; trying again in {LYRICS_RETRY_SECONDS}s.",
                video_id,
            )
            self.lyrics_for = None
            return
        view.show(video_id, found)
        self.follow_lyrics()

    def follow_lyrics(self) -> None:
        """Ten times a second while the Lyrics tab is open: estimate where the
        song is from the last poll and move the highlight."""
        switcher = self.query("#switcher")
        if not switcher or switcher.first(ContentSwitcher).current != "lyrics":
            return  # another tab, or the app is closing and the widgets are gone
        position, at, stopped = self.song_clock
        if not stopped:
            position += time.monotonic() - at
        self.query_one("#lyrics", LyricsView).follow(position * 1000)

    def action_focus_playlists(self) -> None:
        self.show_library_tab()
        self.query_one("#playlists", OptionList).focus()

    def action_focus_tracks(self) -> None:
        self.show_library_tab()
        self.query_one("#tracks", OptionList).focus()

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    @on(OptionList.OptionSelected, "#playlists")
    def open_row(self, event: OptionList.OptionSelected) -> None:
        """Enter opens a playlist. Arrowing through them loads nothing."""
        if event.option_index < len(self.rows):
            self.show_row(self.rows[event.option_index])
            self.query_one("#tracks", OptionList).highlighted = 0 if self.tracks else None
            self.query_one("#tracks", OptionList).focus()

    @on(OptionList.OptionSelected, "#tracks")
    def play_one_track(self, event: OptionList.OptionSelected) -> None:
        if event.option_index < len(self.tracks):
            self.play_now(self.tracks[event.option_index])

    @on(OptionList.OptionSelected, "#queue")
    def jump_in_queue(self, event: OptionList.OptionSelected) -> None:
        self.jump_to(event.option_index)

    @work(thread=True, group="playback")
    def jump_to(self, index: int) -> None:
        self.last_stream = None
        player.set_property("playlist-pos", index)
        player.set_property("pause", False)

    # --- playback -----------------------------------------------------------

    def target_for(self, track: library.Track) -> str:
        return track.filepath if download.has_file(track) else player.stream_url(track.video_id)

    def play_now(self, track: library.Track) -> None:
        """Cut the current song off and play this one: from disk if it was
        downloaded, otherwise streamed. Nothing is downloaded here; that is `d`."""
        self.queue_signature = None
        target = self.target_for(track)
        self.send_to_player(target, [])
        if not download.has_file(track):
            self.last_stream = (track.title, target)
            self.last_stream_at = time.monotonic()
            self.set_timer(STREAM_GRACE, lambda: self.warn_if_stalled(track))

    # --- YouTube's "confirm you're not a bot" -------------------------------

    def watch_stream(self, snap: dict) -> None:
        """Poll thread: notice when the stream Enter asked for failed to load.

        mpv says nothing on its own when yt-dlp cannot resolve a URL; the entry
        just stops being current without ever having played. These days that is
        almost always YouTube's "Sign in to confirm you're not a bot", which a
        signed-in session gets past, so the first failure turns the session on
        for streams and retries once.
        """
        if not self.last_stream or not snap.get("running"):
            return
        title, url = self.last_stream
        entries = snap.get("playlist") or []
        current = next((e for e in entries if e.get("current")), None)
        if current is not None and current.get("filename") == url:
            if (snap.get("position") or 0) > 0:
                self.last_stream = None  # it plays; nothing left to watch
            return
        if time.monotonic() - self.last_stream_at < 1.5:
            return  # the command may not have reached mpv yet
        if not any(e.get("filename") == url for e in entries):
            self.last_stream = None  # removed from the queue meanwhile
            return

        # still queued, no longer current, never played: loading failed
        download.mark_bot_check()
        if url in self.retried_streams or self.stream_cookies_on():
            self.last_stream = None
            self._from_thread(
                self.notify,
                f"YouTube refused to stream {title}. Wait a few minutes, or log in "
                "again with a fresh cookie.",
                markup=False,
                severity="error",
                timeout=8,
            )
            return
        if self.enable_stream_cookies():
            self.retried_streams.add(url)
            self.last_stream_at = time.monotonic()
            player.replace_entry(url, url)
            self._from_thread(
                self.notify,
                f"YouTube asked for a bot check; retrying {title} with your session.",
                markup=False,
                timeout=4,
            )
        else:
            self.last_stream = None

    def stream_cookies_on(self) -> bool:
        options = player.get_property("ytdl-raw-options") or {}
        return "cookies" in options

    def enable_stream_cookies(self) -> bool:
        """From now on every stream goes through the session. False if there is none."""
        if self.stream_cookies_on():
            return True
        jar = auth.cookie_jar()
        if jar is None:
            self._from_thread(
                self.notify,
                "YouTube wants to confirm this is not a bot. Run 'ytm auth login' "
                "and streams will go through your session.",
                markup=False,
                severity="error",
                timeout=8,
            )
            return False
        player.use_cookies(str(jar))
        return True

    def play_download_if_stuck(self, track: library.Track) -> None:
        """Pool thread, after a download: if the stream for it never got going,
        play the file instead of waiting on YouTube any longer."""
        url = player.stream_url(track.video_id)
        if not self.last_stream or self.last_stream[1] != url:
            return  # the user has moved on to something else
        if time.monotonic() - self.last_stream_at > 90:
            return  # too long ago to cut in now
        fresh = library.get_track(track.video_id)
        if not download.has_file(fresh):
            return
        snap = player.snapshot()
        current = next((e for e in snap.get("playlist", []) if e.get("current")), None)
        playing = (
            current is not None
            and current.get("filename") == url
            and (snap.get("position") or 0) > 0
        )
        if not playing:
            player.replace_entry(url, fresh.filepath)
            self.last_stream = None

    @work(thread=True, group="playback")
    def send_to_player(self, first: str, rest: list[str]) -> None:
        """Talk to mpv off the UI thread; starting it can take a moment."""
        if download.bot_check_seen() and auth.is_logged_in():
            self.enable_stream_cookies()  # YouTube asked recently; skip the failed try
        if rest:
            player.load(first)
            for target in rest:
                player.playlist_append(target)
        else:
            # insert-next-play jumps straight to it: the current song stops now
            player.play_next(first)

    def warn_if_stalled(self, track: library.Track) -> None:
        """Say so when a stream is taking far longer than YouTube's usual wait."""
        if not self.last_stream or self.last_stream[1] != player.stream_url(track.video_id):
            return  # it started, failed with its own message, or was replaced
        status = player.snapshot()
        if not status.get("running"):
            return
        if (status.get("position") or 0) > 0 or download.has_file(
            library.get_track(track.video_id)
        ):
            return
        if track.video_id in self.progress:
            message = (
                f"{track.title} is slow to start; it plays as soon as either the "
                "stream or the download gets through."
            )
        else:
            message = f"Could not start {track.title}. Try again in a moment."
        self.notify(message, markup=False, severity="warning", timeout=6)

    def stream_all(self, tracks: list[library.Track]) -> None:
        if not tracks:
            return
        self.queue_signature = None
        first = self.target_for(tracks[0])
        self.last_stream = None if download.has_file(tracks[0]) else (tracks[0].title, first)
        self.last_stream_at = time.monotonic()
        self.send_to_player(first, [self.target_for(t) for t in tracks[1:]])
        self.set_timer(STREAM_GRACE, lambda: self.warn_if_stalled(tracks[0]))

    def action_play_all(self) -> None:
        """Play the open playlist from end to end."""
        self.stream_all(self.tracks)

    def action_play_liked(self) -> None:
        tracks = library.playlist_tracks(sync.LIKED_NAME)
        if not tracks:
            self.notify(f"No '{sync.LIKED_NAME}' yet — press s to sync.", severity="warning")
            return
        self.stream_all(tracks)

    # these are no-ops with no player, and would otherwise block the UI while
    # mpv starts up just to receive them
    def action_play_pause(self) -> None:
        if player.is_running():
            player.play_pause()

    def action_next_track(self) -> None:
        self.last_stream = None  # skipping on purpose is not a failed stream
        if player.is_running():
            player.next_track()

    def action_prev_track(self) -> None:
        self.last_stream = None
        if player.is_running():
            player.prev_track()

    def media_command(self, command: str) -> None:
        """A Bluetooth button or a media key, same as the keystroke for it."""
        if command == "next":
            self.action_next_track()
        elif command == "previous":
            self.action_prev_track()
        elif command == "play_pause":
            self.action_play_pause()
        elif player.is_running():
            player.play_pause(command == "pause")
        # a headset picks play or pause for its next press from the state it was
        # last told, so report the new one now rather than at the next poll
        self.poll_player()

    def action_volume_up(self) -> None:
        self.nudge_volume(+5)

    def action_volume_down(self) -> None:
        self.nudge_volume(-5)

    def nudge_volume(self, delta: int) -> None:
        if not player.is_running():
            return
        current = player.get_property("volume") or 0
        player.set_volume(max(0, min(130, int(current) + delta)))

    def action_clear_queue(self) -> None:
        self.last_stream = None
        if player.is_running():
            player.clear_queue()
            self.queue_signature = None

    def action_queue_selected(self) -> None:
        track = self.selected_track()
        if track is None:
            return
        self.queue_signature = None
        self.append_to_player(self.target_for(track))

    @work(thread=True, group="playback")
    def append_to_player(self, target: str) -> None:
        player.playlist_append(target)

    # --- downloads ------------------------------------------------------------

    def selected_track(self) -> library.Track | None:
        index = self.query_one("#tracks", OptionList).highlighted
        if index is None or index >= len(self.tracks):
            return None
        return self.tracks[index]

    def selected_row_tracks(self) -> list[library.Track]:
        index = self.query_one("#playlists", OptionList).highlighted
        if index is None or index >= len(self.rows):
            return []
        return self.tracks_for(self.rows[index])

    def targets(self) -> list[library.Track]:
        """d and x act on the whole playlist from the left list, else one track."""
        if self.pane == "playlists":
            return self.selected_row_tracks()
        track = self.selected_track()
        return [track] if track else []

    def action_download_selected(self) -> None:
        queued = self.start_downloads(self.targets())
        if not queued:
            self.notify("Nothing left to download here.", timeout=2)
        elif queued > 1:
            self.notify(f"Downloading {queued} tracks, {DOWNLOAD_WORKERS} at a time.", timeout=3)

    def start_downloads(self, tracks: list[library.Track]) -> int:
        fresh = [
            t for t in tracks if not download.has_file(t) and t.video_id not in self.progress
        ]
        for track in fresh:
            self.progress[track.video_id] = 0
            self.update_row(track.video_id)
            self.pool.submit(self._fetch, track)
        return len(fresh)

    def _fetch(self, track: library.Track) -> None:
        """Runs on the shared pool, DOWNLOAD_WORKERS at a time."""
        last = -1

        def on_progress(percent: int) -> None:
            nonlocal last
            if percent != last:  # the hook fires per chunk; repaint on change only
                last = percent
                self.progress[track.video_id] = percent
                self._from_thread(self.update_row, track.video_id)

        try:
            download.download(track.video_id, track.title, track.artist, on_progress)
            if download.bot_check_seen():
                self.enable_stream_cookies()
            self.play_download_if_stuck(track)
        except download.BotCheck as exc:
            self._from_thread(self.notify, str(exc), markup=False, severity="error", timeout=8)
        except Exception as exc:
            self._from_thread(
                self.notify, f"{track.title}: {exc}", markup=False, severity="error"
            )
        finally:
            self.progress.pop(track.video_id, None)
            self._from_thread(self.update_row, track.video_id)
            if self.current_row == LIBRARY_ROW:
                self._from_thread(self.schedule_refresh)

    def _from_thread(self, callback, *args, **kwargs) -> None:
        try:
            self.call_from_thread(callback, *args, **kwargs)
        except Exception:
            pass  # the app closed while a download was finishing

    def action_remove_download(self) -> None:
        removed = sum(1 for t in self.targets() if download.remove(t.video_id))
        if removed:
            self.notify(f"Removed {removed} download(s).", timeout=3)
            self.refresh_tracks()
        else:
            self.notify("Nothing downloaded here.", timeout=2)

    # --- settings ---------------------------------------------------------------

    def action_settings(self) -> None:
        self.push_screen(SettingsScreen(), self.after_settings)

    def after_settings(self, result: str | None) -> None:
        library.invalidate()
        if result == "reset":
            self.progress.clear()
            self.art_for = None
            player.quit()
            self.current_row = None
            self.load_playlists()
            self.notify("Reset. Run 'ytm auth login' to start over.", timeout=6)
        else:
            self.refresh_tracks()

    # --- sync ---------------------------------------------------------------------

    def action_sync(self) -> None:
        if not auth.is_logged_in():
            self.notify("Run 'ytm auth login' first.", severity="error")
            return
        self.sync_everything()

    def show_sync_progress(self, percent: int, label: str) -> None:
        self.query_one("#sync", Horizontal).add_class("visible")
        self.query_one("#synclabel", Static).update(Content(_fit(label, 31)))
        self.query_one("#syncbar", ProgressBar).update(total=100, progress=percent)

    def hide_sync_progress(self) -> None:
        self.query_one("#sync", Horizontal).remove_class("visible")

    @work(thread=True, exclusive=True, group="sync")
    def sync_everything(self) -> None:
        def progress(done: int, total: int, label: str) -> None:
            percent = int(done * 100 / total) if total else 0
            self.call_from_thread(self.show_sync_progress, percent, f"syncing {label}")

        try:
            summary = sync.sync_all(on_progress=progress)
        except Exception as exc:
            self.call_from_thread(self.hide_sync_progress)
            # an expired cookie shows up as anything from a 401 to a parse error
            # on the signed-out page, so ask the account directly instead
            try:
                auth.verify()
                message = f"Sync failed: {exc}"
            except auth.AuthError:
                message = "Your session has expired. Run 'ytm auth login' with a fresh cookie."
            self.call_from_thread(
                self.notify, message, markup=False, severity="error", timeout=10
            )
            return
        self.call_from_thread(self.show_sync_progress, 100, "done")
        self.call_from_thread(self.load_playlists)
        self.call_from_thread(
            self.notify,
            f"Synced {summary['liked']} liked and {len(summary['playlists'])} playlists.",
        )
        # set_timer touches the app, so it has to be scheduled from the UI thread
        self.call_from_thread(self.set_timer, 1.5, self.hide_sync_progress)

    # --- search ---------------------------------------------------------------------

    def action_start_search(self) -> None:
        box = self.query_one("#search", Input)
        box.add_class("visible")
        box.focus()

    def action_cancel_search(self) -> None:
        box = self.query_one("#search", Input)
        if not box.has_class("visible"):
            return
        box.remove_class("visible")
        box.value = ""
        self.action_focus_tracks()

    @on(Input.Submitted, "#search")
    def run_search(self, event: Input.Submitted) -> None:
        query = event.value.strip()
        self.action_cancel_search()
        if query:
            self.search_remote(query)

    @work(thread=True, exclusive=True, group="search")
    def search_remote(self, query: str) -> None:
        try:
            results = search.search(query, limit=25)
        except Exception as exc:
            self.call_from_thread(
                self.notify, f"Search failed: {exc}", markup=False, severity="error"
            )
            return
        known = library.tracks_by_id()
        tracks = [
            known.get(hit.video_id)
            or library.Track(
                video_id=hit.video_id,
                title=hit.title,
                artist=hit.artist,
                album=hit.album,
                duration_s=None,
                filepath="",
                added_at="",
            )
            for hit in results
        ]
        self.search_tracks.update({t.video_id: t for t in tracks})
        self.current_row = None
        self.call_from_thread(self.set_tracks, tracks, f"search: {query}")
        self.call_from_thread(self.action_focus_tracks)


def run() -> None:
    # three layers so nothing is left playing: a signal handler for hangups and
    # terminations, the finally for a normal or crashed exit, and on_unmount for
    # the app closing itself
    player.install_exit_cleanup()
    try:
        YtmApp().run()
    finally:
        player.quit()
