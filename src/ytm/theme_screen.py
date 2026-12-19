"""ctrl+t: pick a theme, previewed live as you move through the list."""

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from . import themes

# a full theme switch restyles the whole app; previewing on every keystroke
# while holding an arrow down would stutter, so wait for the cursor to settle
PREVIEW_DELAY = 0.15
SWATCH_KEYS = ("base00", "base05", "base08", "base09", "base0A", "base0B", "base0C", "base0D", "base0E")


def _row(name: str, scheme: dict | None) -> Content:
    if scheme is None:
        return Content.assemble(("Textual default", "bold"), ("   built in", "dim"))
    palette = scheme["palette"]
    swatches = [("██", palette[k]) for k in SWATCH_KEYS]
    return Content.assemble(
        *swatches,
        "  ",
        scheme["name"],
        (f"   {scheme['variant']}", "dim"),
    )


class ThemeScreen(ModalScreen):
    CSS = """
    ThemeScreen { align: center middle; background: $background 50%; }
    #picker { width: 76; height: 80%; padding: 1 2; border: round $accent; background: $surface; }
    #filter { margin: 0 0 1 0; }
    #choices { height: 1fr; border: none; }
    #hint { color: $text-muted; padding: 1 0 0 0; }
    """

    BINDINGS = [
        ("escape", "cancel", "cancel"),
        ("up", "move(-1)", "up"),
        ("down", "move(1)", "down"),
        ("pageup", "move(-10)", "page up"),
        ("pagedown", "move(10)", "page down"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.schemes = themes.by_name()
        self.original = ""
        self.pending: str | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="picker"):
            yield Static(Content(f"themes  ·  {len(self.schemes)} from tinted-theming base16"))
            yield Input(placeholder="type to filter…", id="filter")
            yield OptionList(id="choices")
            yield Static(
                Content("↑↓ preview   enter keep   esc put it back"), id="hint"
            )

    def on_mount(self) -> None:
        self.original = self.app.theme
        self.fill("")
        self.query_one("#filter", Input).focus()

    def fill(self, text: str) -> None:
        text = text.lower().strip()
        names = [themes.DEFAULT_THEME, *self.schemes]
        options = [
            Option(_row(name, self.schemes.get(name)), id=name)
            for name in names
            if not text
            or text in name.lower()
            or (name in self.schemes and text in self.schemes[name]["name"].lower())
        ]
        choices = self.query_one("#choices", OptionList)
        choices.set_options(options)
        if not options:
            return
        # start on the theme in use when it is in view, else the first match
        ids = [o.id for o in options]
        choices.highlighted = ids.index(self.app.theme) if self.app.theme in ids else 0

    @on(Input.Changed, "#filter")
    def refilter(self, event: Input.Changed) -> None:
        self.fill(event.value)

    def action_move(self, step: int) -> None:
        choices = self.query_one("#choices", OptionList)
        if choices.option_count:
            current = choices.highlighted or 0
            choices.highlighted = max(0, min(choices.option_count - 1, current + step))

    @on(OptionList.OptionHighlighted, "#choices")
    def preview(self, event: OptionList.OptionHighlighted) -> None:
        self.pending = event.option.id
        self.set_timer(PREVIEW_DELAY, self.apply_pending)

    def apply_pending(self) -> None:
        if self.pending and self.pending != self.app.theme:
            self.app.theme = self.pending

    def choose(self) -> None:
        choices = self.query_one("#choices", OptionList)
        if choices.highlighted is None:
            return
        name = choices.get_option_at_index(choices.highlighted).id
        self.app.theme = name
        themes.save(name)
        self.dismiss(name)

    @on(Input.Submitted, "#filter")
    def submitted(self, _event: Input.Submitted) -> None:
        self.choose()

    @on(OptionList.OptionSelected, "#choices")
    def selected(self, _event: OptionList.OptionSelected) -> None:
        self.choose()

    def action_cancel(self) -> None:
        self.pending = None
        self.app.theme = self.original
        self.dismiss(None)
