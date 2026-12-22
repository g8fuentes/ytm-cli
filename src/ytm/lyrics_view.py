"""Karaoke-style lyrics: the line being sung lit up and kept centred."""

from textual.containers import VerticalScroll
from textual.content import Content
from textual.widgets import Static

from . import lyrics


class LyricLine(Static):
    """One line; clicking a timed line seeks the song to it."""

    def __init__(self, text: str, start_ms: int | None) -> None:
        # Content, not markup: lyrics have brackets like any other text here
        super().__init__(Content(text or " "), classes="lyric")
        self.start_ms = start_ms

    def on_click(self) -> None:
        if self.start_ms is not None:
            self.app.seek_seconds(self.start_ms / 1000)


class LyricsView(VerticalScroll):
    DEFAULT_CSS = """
    LyricsView { padding: 1 4; border: round $panel-lighten-2; background: $surface; }
    LyricsView:focus { border: round $accent; }
    LyricsView > .lyric { width: 100%; text-align: center; color: $text; }
    LyricsView > .lyric.past { color: $text-muted; }
    LyricsView > .lyric.current { color: $accent; text-style: bold; background: $boost; }
    LyricsView > .lyric:hover { background: $boost; }
    LyricsView > .message { width: 100%; text-align: center; color: $text-muted; padding: 2 0; }
    LyricsView > .credit { width: 100%; text-align: center; color: $text-muted; padding: 1 0 0 0; }
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.lines: list[dict] = []
        self.timed = False
        self.current: int | None = None
        self.video_id: str | None = None

    def show_message(self, text: str, video_id: str | None = None) -> None:
        self.video_id = video_id
        self.lines, self.timed, self.current = [], False, None
        self.remove_children()
        self.mount(Static(Content(text), classes="message"))

    def show(self, video_id: str, found: dict) -> None:
        if not found["lines"]:
            self.show_message("No lyrics for this song.", video_id)
            return
        self.video_id = video_id
        self.lines = found["lines"]
        self.timed = found["timed"]
        self.current = None
        self.remove_children()
        widgets = [LyricLine(line["text"], line["start"]) for line in self.lines]
        note = found["source"] + ("" if self.timed else " · not synced")
        if note.strip():
            widgets.append(Static(Content(f"lyrics: {note}"), classes="credit"))
        self.mount_all(widgets)
        self.scroll_home(animate=False)

    def follow(self, position_ms: float) -> None:
        """Light up the line at position_ms and scroll it to the middle."""
        if not self.timed or not self.lines:
            return
        index = lyrics.current_index(self.lines, position_ms)
        if index == self.current:
            return
        self.current = index
        rows = list(self.query(LyricLine))
        for i, row in enumerate(rows):
            row.set_class(index is not None and i < index, "past")
            row.set_class(i == index, "current")
        if index is not None and index < len(rows):
            self.scroll_to_center(rows[index], animate=True, duration=0.3)
