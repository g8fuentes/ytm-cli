"""Full-screen player: navigate with the arrow keys, act with single keys.

Track titles come from YouTube and routinely contain square brackets (for
example "Song [Metal Version]", or unbalanced ones like "Song[Slowed + Reverb[").
Textual would parse those as markup tags, so every dynamic string here is built
with Content.assemble, which styles spans without parsing markup at all.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.content import Content
from textual.widgets import Footer, Input, ListItem, ListView, Label, ProgressBar, Static

from . import art, auth, config, download, library, player, search, sync
from .settings_screen import SettingsScreen

POLL_SECONDS = 0.5
LIBRARY_ROW = "All downloads"
DOWNLOAD_WORKERS = 4
PANES = ("#playlists", "#tracks", "#queue")
# how long to let a stream resolve before assuming it will not start
STREAM_GRACE = 8.0

PLAYING, PAUSED, IDLE = "▶", "‖", "·"
LOCAL, REMOTE, GETTING = "●", "○", "↓"


def _clock(seconds: float | None) -> str:
    total = int(seconds or 0)
    return f"{total // 60}:{total % 60:02d}"


def _fit(text: str, width: int) -> str:
    if width <= 1 or len(text) <= width:
        return text
    return text[: width - 1] + "…"


class NowPlaying(Static):
    """The live player text; refreshed on a timer."""

    def render_status(self, status: dict, heading: str | None = None) -> None:
        width = max(self.size.width - 2, 20)

        position_in_queue = status.get("playlist_pos")
        nothing_current = position_in_queue is None or position_in_queue < 0
        if not status.get("running") or not status.get("playlist_count") or nothing_current:
            self.update(
                Content.assemble(
                    "\n",
                    (f"{IDLE}  Nothing playing", "dim"),
                    "\n\n",
                    ("─" * width, "dim"),
                )
            )
            return

        paused = bool(status.get("paused"))
        position, duration = status.get("position"), status.get("duration")
        times = f"{_clock(position)} / {_clock(duration)}"
        index = (status.get("playlist_pos") or 0) + 1
        count = status.get("playlist_count") or 0
        volume = int(status.get("volume") or 0)

        # "Artist — Title" when the library knows the track, else mpv's own title
        name = heading or status.get("title") or "?"
        icon = PAUSED if paused else PLAYING
        title = _fit(name, width - len(times) - 4)
        gap = max(width - len(icon) - 2 - len(title) - len(times), 1)

        # the seek bar spans everything left after the counters
        meta = f"{index}/{count}   vol {volume}"
        bar_width = max(width - len(meta) - 3, 10)
        filled = int(bar_width * min(position or 0, duration or 1) / (duration or 1))
        bar = "━" * filled + "╸" + "─" * max(bar_width - filled - 1, 0)

        self.update(
            Content.assemble(
                "\n",
                (f"{icon}  ", "bold green" if not paused else "bold yellow"),
                (title, "bold"),
                " " * gap,
                (times, "dim"),
                "\n\n",
                (bar[:filled], "green"),
                (bar[filled:], "dim"),
                ("   " + meta, "dim"),
            )
        )


class YtmApp(App):
    """Keyboard-driven YouTube Music player."""

    # ctrl+s opens settings instead, so the default palette binding is off
    ENABLE_COMMAND_PALETTE = False

    CSS = """
    Footer { dock: top; height: 3; padding: 1 2; background: $panel; }
    #now { dock: bottom; height: 20%; min-height: 6; background: $panel; padding: 0 1; }
    #art { width: 16; height: 100%; padding: 0 1 0 0; }
    #nowtext { width: 1fr; height: 100%; }
    #sync { dock: bottom; height: 1; display: none; padding: 0 1; }
    #sync.visible { display: block; }
    #synclabel { width: 32; color: $text-muted; }
    #syncbar { width: 1fr; }
    #search { dock: bottom; display: none; border: round $accent; }
    #search.visible { display: block; }
    #panes { height: 1fr; }
    #playlists { width: 26%; border: round $primary; }
    #tracks { width: 1fr; border: round $primary; }
    #queue { width: 32%; border: round $accent; }
    """

    BINDINGS = [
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
        Binding("slash", "start_search", "search"),
        Binding("left", "focus_left", "left"),
        Binding("right", "focus_right", "right"),
        Binding("escape", "cancel_search", "cancel", show=False),
        Binding("q", "quit", "quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.tracks: list[library.Track] = []
        self.rows: list[str] = []
        self.current_row: str | None = None
        self.queue_signature: tuple | None = None
        self.pane = 0
        self.progress: dict[str, int] = {}
        self.row_labels: dict[str, Label] = {}
        self.art_for: str | None = None

    def compose(self) -> ComposeResult:
        yield Footer()
        with Horizontal(id="panes"):
            yield ListView(id="playlists")
            yield ListView(id="tracks")
            yield ListView(id="queue")
        yield Input(placeholder="Search YouTube Music...", id="search")
        with Horizontal(id="sync"):
            yield Static(id="synclabel")
            yield ProgressBar(id="syncbar", total=100, show_eta=False)
        with Horizontal(id="now"):
            yield Static(id="art")
            yield NowPlaying(id="nowtext")

    def on_mount(self) -> None:
        self.title = "ytm"
        self.query_one("#playlists", ListView).border_title = Content("playlists")
        self.query_one("#queue", ListView).border_title = Content("queue")
        self.load_playlists()
        self.set_interval(POLL_SECONDS, self.poll_player)
        self.focus_pane(0)
        if not auth.is_logged_in():
            self.notify("Not logged in. Run 'ytm auth login', then press s.", timeout=6)

    # --- data ---------------------------------------------------------

    def load_playlists(self) -> None:
        names = [row["name"] for row in library.list_playlists()]
        self.rows = [LIBRARY_ROW, *names]
        listing = self.query_one("#playlists", ListView)
        keep = listing.index or 0
        listing.clear()
        for name in self.rows:
            listing.append(ListItem(Label(Content(name))))
        listing.index = min(keep, len(self.rows) - 1)
        self.show_row(self.rows[listing.index])

    def tracks_for(self, row: str) -> list[library.Track]:
        if row == LIBRARY_ROW:
            return library.list_tracks()
        return library.playlist_tracks(row)

    def show_row(self, row: str) -> None:
        self.current_row = row
        self.set_tracks(self.tracks_for(row), row)

    def row_content(self, track: library.Track) -> Content:
        """One track line: icon, title, [percent] while it downloads, artist."""
        percent = self.progress.get(track.video_id)
        local = download.has_file(track)
        if percent is not None:
            icon, tone = f"{GETTING} ", "yellow"
        elif local:
            icon, tone = f"{LOCAL} ", "green"
        else:
            icon, tone = f"{REMOTE} ", "dim"
        return Content.assemble(
            (icon, tone),
            track.title,
            (f" [{percent}%]", "yellow") if percent is not None else "",
            (f"  — {track.artist}", "dim") if track.artist else "",
        )

    def set_tracks(self, tracks: list[library.Track], label: str) -> None:
        self.tracks = tracks
        self.row_labels = {}
        listing = self.query_one("#tracks", ListView)
        listing.clear()
        listing.border_title = Content(f"{label} ({len(tracks)})")
        for track in tracks:
            row = Label(self.row_content(track))
            self.row_labels[track.video_id] = row
            listing.append(ListItem(row))

    def update_row(self, video_id: str) -> None:
        """Repaint a single line, so progress never rebuilds the whole list."""
        row = self.row_labels.get(video_id)
        track = next((t for t in self.tracks if t.video_id == video_id), None)
        if row is not None and track is not None:
            row.update(self.row_content(track))

    # --- queue view ------------------------------------------------------

    def refresh_queue(self) -> None:
        entries = player.playlist()
        listing = self.query_one("#queue", ListView)
        listing.border_title = Content(f"queue ({len(entries)})")
        # only rebuild when the queue actually changed; it is polled twice a second
        current = next((i for i, e in enumerate(entries) if e.get("current")), None)
        signature = (len(entries), current)
        if signature == self.queue_signature:
            return
        self.queue_signature = signature

        by_id = library.tracks_by_id()
        listing.clear()
        for position, entry in enumerate(entries, start=1):
            name = entry.get("title") or ""
            if not name:
                filename = entry.get("filename", "")
                stem = Path(filename).stem
                track = by_id.get(stem) or by_id.get(filename.rsplit("v=", 1)[-1])
                name = track.title if track else stem or filename
            playing = entry.get("current")
            listing.append(
                ListItem(
                    Label(
                        Content.assemble(
                            (f"{PLAYING} " if playing else f"{position}. ", "green" if playing else "dim"),
                            name,
                        )
                    )
                )
            )

    def on_unmount(self) -> None:
        player.quit()

    def current_video_id(self) -> str | None:
        """Work out what mpv is on, from either a stream URL or a local path."""
        for entry in player.playlist():
            if entry.get("current"):
                name = entry.get("filename", "")
                if "v=" in name:
                    return name.rsplit("v=", 1)[-1][:11]
                return Path(name).stem or None
        return None

    def poll_player(self) -> None:
        # the timer can outlive the widgets for one tick while the app shuts down
        found = self.query(NowPlaying)
        if not found:
            return

        video_id = self.current_video_id()
        heading = None
        if video_id:
            track = library.get_track(video_id)
            if track:
                heading = f"{track.artist} — {track.title}" if track.artist else track.title

        found.first().render_status(player.status(), heading)
        self.refresh_queue()
        if video_id != self.art_for:
            self.art_for = video_id
            self.show_art(video_id)

    def show_art(self, video_id: str | None) -> None:
        panel = self.query_one("#art", Static)
        if not video_id:
            panel.update("")
            return
        image = art.pixels(video_id, width=14)
        if image is None:
            panel.update("")
            self.cache_art(video_id)  # not on disk yet; fetch for next time
        else:
            panel.update(image)

    @work(thread=True, group="art")
    def cache_art(self, video_id: str) -> None:
        if art.fetch(video_id):
            self.call_from_thread(self.redraw_art, video_id)

    def redraw_art(self, video_id: str) -> None:
        if self.art_for == video_id:
            image = art.pixels(video_id, width=14)
            if image is not None:
                self.query_one("#art", Static).update(image)

    # --- navigation ---------------------------------------------------

    def focus_pane(self, index: int) -> None:
        # tracked explicitly: deriving it from self.focused is unreliable, an
        # empty pane does not always report itself as the focused widget
        self.pane = max(0, min(index, len(PANES) - 1))
        self.query_one(PANES[self.pane], ListView).focus()

    def action_focus_left(self) -> None:
        self.focus_pane(self.pane - 1)

    def action_focus_right(self) -> None:
        self.focus_pane(self.pane + 1)

    @on(ListView.Selected, "#playlists")
    def open_row(self, event: ListView.Selected) -> None:
        """Enter opens a playlist. Arrowing through them loads nothing."""
        index = event.list_view.index
        if index is None or index >= len(self.rows):
            return
        self.show_row(self.rows[index])
        self.focus_pane(1)

    def action_play_all(self) -> None:
        """Play the open playlist from end to end."""
        if not self.tracks:
            return
        self.stream_all(self.tracks)

    @on(ListView.Selected, "#tracks")
    def play_one_track(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and index < len(self.tracks):
            self.play_now(self.tracks[index])

    @on(ListView.Selected, "#queue")
    def jump_in_queue(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None:
            player.set_property("playlist-pos", index)

    # --- playback -------------------------------------------------------

    def target_for(self, track: library.Track) -> str:
        return track.filepath if download.has_file(track) else player.stream_url(track.video_id)

    def play_now(self, track: library.Track) -> None:
        """Start a track at once: stream it rather than waiting on a download."""
        self.queue_signature = None
        self.send_to_player(self.target_for(track), [])
        if not download.has_file(track):
            self.set_timer(STREAM_GRACE, lambda: self.warn_if_stalled(track.title))

    @work(thread=True, group="playback")
    def send_to_player(self, first: str, rest: list[str]) -> None:
        """Talk to mpv off the UI thread; starting it can take a moment."""
        if rest:
            player.load(first)
            for target in rest:
                player.playlist_append(target)
        else:
            player.play_next(first)

    def warn_if_stalled(self, title: str) -> None:
        """A stream that never starts is usually YouTube throttling yt-dlp."""
        status = player.status()
        if not status.get("running"):
            return
        started = (status.get("position") or 0) > 0
        current = (status.get("playlist_pos") or -1) >= 0
        if not started and not current:
            self.notify(
                f"Could not start {title}. YouTube may be throttling; "
                "try again, or let the playlist cache itself.",
                markup=False,
                severity="warning",
                timeout=6,
            )

    def stream_all(self, tracks: list[library.Track]) -> None:
        if not tracks:
            return
        self.queue_signature = None
        self.send_to_player(
            self.target_for(tracks[0]), [self.target_for(t) for t in tracks[1:]]
        )
        self.set_timer(STREAM_GRACE, lambda: self.warn_if_stalled(tracks[0].title))

    # these are no-ops with no player, and would otherwise block the UI while
    # mpv starts up just to receive them
    def action_play_pause(self) -> None:
        if player.is_running():
            player.play_pause()

    def action_next_track(self) -> None:
        if player.is_running():
            player.next_track()

    def action_prev_track(self) -> None:
        if player.is_running():
            player.prev_track()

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
        if player.is_running():
            player.clear_queue()
            self.queue_signature = None

    def action_play_liked(self) -> None:
        tracks = library.playlist_tracks(sync.LIKED_NAME)
        if not tracks:
            self.notify(f"No '{sync.LIKED_NAME}' yet — press s to sync.", severity="warning")
            return
        self.stream_all(tracks)

    def action_queue_selected(self) -> None:
        track = self.selected_track()
        if track is None:
            return
        self.queue_signature = None
        self.append_to_player(self.target_for(track))

    @work(thread=True, group="playback")
    def append_to_player(self, target: str) -> None:
        player.playlist_append(target)

    # --- background downloads ---------------------------------------------

    def selected_track(self) -> library.Track | None:
        index = self.query_one("#tracks", ListView).index
        if index is None or index >= len(self.tracks):
            return None
        return self.tracks[index]

    def selected_row_tracks(self) -> list[library.Track]:
        index = self.query_one("#playlists", ListView).index
        if index is None or index >= len(self.rows):
            return []
        return self.tracks_for(self.rows[index])

    def action_download_selected(self) -> None:
        """On the playlists pane: the whole playlist. On tracks: just that one."""
        if self.pane == 0:
            targets = self.selected_row_tracks()
        else:
            track = self.selected_track()
            targets = [track] if track else []

        queued = [
            t for t in targets if not download.has_file(t) and t.video_id not in self.progress
        ]
        if not queued:
            self.notify("Nothing left to download here.", timeout=2)
            return
        for track in queued:
            self.progress[track.video_id] = 0
            self.update_row(track.video_id)
        self.download_many(queued)

    def action_remove_download(self) -> None:
        """On the playlists pane: every download in it. On tracks: just that one."""
        if self.pane == 0:
            targets = self.selected_row_tracks()
        else:
            track = self.selected_track()
            targets = [track] if track else []

        removed = sum(1 for t in targets if download.remove(t.video_id))
        if removed:
            self.notify(f"Removed {removed} download(s).", timeout=3)
            self.refresh_tracks()
        else:
            self.notify("Nothing downloaded here.", timeout=2)

    def action_settings(self) -> None:
        self.push_screen(SettingsScreen(), self.after_settings)

    def after_settings(self, result: str | None) -> None:
        if result == "reset":
            self.progress.clear()
            self.art_for = None
            player.quit()
            self.load_playlists()
            self.notify("Reset. Run 'ytm auth login' to start over.", timeout=6)
        else:
            self.refresh_tracks()

    @work(thread=True, group="download")
    def download_many(self, tracks: list[library.Track]) -> None:
        """Fetch DOWNLOAD_WORKERS at a time, on request only."""
        seen: dict[str, int] = {}

        def fetch(track: library.Track) -> None:
            def on_progress(percent: int) -> None:
                # the hook fires per chunk; repaint only when the number moves
                if seen.get(track.video_id) != percent:
                    seen[track.video_id] = percent
                    self.progress[track.video_id] = percent
                    self.call_from_thread(self.update_row, track.video_id)

            try:
                download.download(track.video_id, track.title, track.artist, on_progress)
            except Exception as exc:
                self.call_from_thread(
                    self.notify, f"{track.title}: {exc}", markup=False, severity="error"
                )
            finally:
                self.progress.pop(track.video_id, None)
                self.call_from_thread(self.update_row, track.video_id)

        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
            for future in as_completed([pool.submit(fetch, t) for t in tracks]):
                future.result()  # fetch swallows its own errors; this just drains
        self.call_from_thread(self.refresh_tracks)

    def refresh_tracks(self) -> None:
        if self.current_row:
            keep = self.query_one("#tracks", ListView).index
            self.show_row(self.current_row)
            listing = self.query_one("#tracks", ListView)
            if keep is not None and keep < len(self.tracks):
                listing.index = keep

    # --- sync -----------------------------------------------------------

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
            self.call_from_thread(
                self.notify, f"Sync failed: {exc}", markup=False, severity="error"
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

    # --- search -----------------------------------------------------------

    def action_start_search(self) -> None:
        box = self.query_one("#search", Input)
        box.add_class("visible")
        box.focus()

    def action_cancel_search(self) -> None:
        box = self.query_one("#search", Input)
        box.remove_class("visible")
        box.value = ""
        self.focus_pane(1)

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
        tracks = [
            library.Track(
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
        self.call_from_thread(self.set_tracks, tracks, f"search: {query}")
        self.call_from_thread(self.focus_pane, 1)
        self.current_row = None


def run() -> None:
    # three layers so nothing is left playing: a signal handler for hangups and
    # terminations, the finally for a normal or crashed exit, and on_unmount for
    # the app closing itself
    player.install_exit_cleanup()
    try:
        YtmApp().run()
    finally:
        player.quit()
