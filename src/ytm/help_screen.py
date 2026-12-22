"""Floating key reference: ? opens it, esc (or ? again) closes it."""

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Static

KEYS = [
    ("Navigation", None),
    ("tab", "cycle the Playlists, Queue and Lyrics tabs"),
    ("← →", "move between playlists and tracks"),
    ("↑ ↓", "move within a list"),
    ("enter", "playlist: open it · track: play now · queue: jump to it"),
    ("Playback", None),
    ("ctrl+p", "play the open playlist from end to end"),
    ("space", "play / pause"),
    ("n  b", "next / previous track"),
    ("click", "the seek bar jumps there; drag along it to scrub"),
    ("+  -", "volume"),
    ("l", "play Liked Music"),
    ("a", "add the selected track to the queue"),
    ("c", "clear the queue"),
    ("Library", None),
    ("d", "download · track: just it · playlist: all of it"),
    ("x", "undownload · track: just it · playlist: all of it"),
    ("s", "sync playlists from your account"),
    ("/", "search YouTube Music"),
    ("ctrl+s", "settings · download folder, transparent background, resets"),
    ("ctrl+t", "themes · 303 from tinted-theming base16"),
    ("?", "this help"),
    ("q", "quit"),
]


class HelpScreen(ModalScreen):
    CSS = """
    HelpScreen { align: center middle; background: $background 60%; }
    #help { width: 72; height: auto; max-height: 90%; padding: 1 2;
            border: round $accent; background: $surface; }
    """

    BINDINGS = [
        ("escape", "close", "close"),
        ("question_mark", "close", "close"),
    ]

    def compose(self) -> ComposeResult:
        lines: list = []
        for key, what in KEYS:
            if what is None:
                if lines:
                    lines.append("\n")
                lines.append((key + "\n", "bold underline"))
            else:
                lines.append((f"  {key:<9}", "bold"))
                lines.append((what + "\n", ""))
        with Vertical(id="help"):
            yield Static(Content.assemble(*lines))
            yield Static(Content.assemble(("\nesc closes", "dim")))

    def action_close(self) -> None:
        self.dismiss()
