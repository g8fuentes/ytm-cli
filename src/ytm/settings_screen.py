"""The settings modal, opened with ctrl+s in place of the command palette."""

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static, Switch

from . import config, download


class SettingsScreen(ModalScreen):
    """Where the downloads go, and the two destructive resets."""

    CSS = """
    SettingsScreen { align: center middle; }
    #box { width: 78; height: auto; padding: 1 2; border: round $accent; background: $surface; }
    #box Label { padding: 1 0 0 0; }
    #hint { color: $text-muted; }
    #danger { padding: 1 0 0 0; }
    #transparency { height: auto; padding: 1 0 0 0; }
    #transparency Label { padding: 1 1 0 0; }
    Button { margin: 1 1 0 0; }
    """

    BINDINGS = [("escape", "dismiss_screen", "close")]

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(Content("settings"), id="heading")
            yield Label("Download folder")
            yield Input(value=str(config.music_dir()), id="musicdir")
            yield Static(
                Content(
                    "Files already downloaded keep playing from where they are; "
                    "only new downloads go to the new folder."
                ),
                id="hint",
            )
            yield Button("Save folder", id="save", variant="primary")
            with Horizontal(id="transparency"):
                yield Switch(value=config.transparent(), id="transparent")
                yield Label("Transparent background (shows a translucent terminal through)")
            yield Static(Content(""), id="danger")
            yield Button("Clear all downloads", id="cleardl", variant="warning")
            yield Button("Reset everything", id="reset", variant="error")

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id == "transparent":
            config.set_transparent(event.value)
            self.app.apply_transparency(event.value)

    def action_dismiss_screen(self) -> None:
        self.dismiss(None)

    def say(self, message: str) -> None:
        self.query_one("#danger", Static).update(Content(message))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            folder = self.query_one("#musicdir", Input).value.strip()
            try:
                new_dir = config.set_music_dir(folder or None)
            except OSError as exc:
                self.say(f"Could not use that folder: {exc}")
                return
            self.query_one("#musicdir", Input).value = str(new_dir)
            self.say(f"Downloads now go to {new_dir}")

        elif event.button.id == "cleardl":
            # two presses: the first one explains, the second one does it
            if event.button.label != "Really clear?":
                event.button.label = "Really clear?"
                self.say("This deletes every downloaded file. Press again to confirm.")
                return
            removed = download.remove_all()
            event.button.label = "Clear all downloads"
            self.say(f"Deleted {removed} files.")

        elif event.button.id == "reset":
            if event.button.label != "Really reset?":
                event.button.label = "Really reset?"
                self.say(
                    "This wipes downloads, the library, artwork, settings and your "
                    "login. Press again to confirm."
                )
                return
            config.reset_everything()
            self.dismiss("reset")
