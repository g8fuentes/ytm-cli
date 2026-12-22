import shutil
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from . import auth

app = typer.Typer(
    help="YouTube Music in the terminal. Run 'ytm' to open the player.",
    invoke_without_command=True,
)
auth_app = typer.Typer(help="Log in or out of your YouTube Music account.")
app.add_typer(auth_app, name="auth")

console = Console()


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    """Open the player. Everything is a keystroke once it is running."""
    if ctx.invoked_subcommand is not None:
        return
    # the Nix package puts these on PATH itself; a pip install cannot, so say
    # what is missing up front instead of failing on the first song
    if not shutil.which("mpv"):
        console.print(
            "[red]ytm needs mpv to play music, and it is not on your PATH.[/]\n"
            "Install it: apt install mpv · dnf install mpv · pacman -S mpv · brew install mpv"
        )
        raise typer.Exit(1)
    if not shutil.which("ffmpeg"):
        console.print(
            "[yellow]ffmpeg is not on your PATH:[/] streaming works, but downloads "
            "need it to convert the audio. Install it the same way as mpv."
        )
    from . import tui

    tui.run()


@auth_app.command("login")
def auth_login(
    cookie_file: Path = typer.Option(None, help="Read the cookie from a file instead of pasting."),
    authuser: str = typer.Option("0", help="Google account index, if several are signed in."),
) -> None:
    """Authenticate with the Cookie header from a signed-in YouTube Music tab."""
    if cookie_file is not None:
        if not cookie_file.exists():
            console.print(f"[red]No such file:[/] {cookie_file}")
            raise typer.Exit(1)
        cookie = cookie_file.read_text()
    elif not sys.stdin.isatty():
        cookie = sys.stdin.read()
    else:
        console.print(
            "Open music.youtube.com signed in, press F12 -> Network, click a POST to\n"
            "/youtubei/v1/browse, and copy its Cookie request header.\n"
        )
        cookie = typer.prompt("Cookie")

    try:
        auth.login_cookie(cookie, authuser=authuser)
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        raise typer.Exit(1) from exc

    try:
        who = auth.verify()
    except auth.AuthError as exc:
        auth.logout()
        console.print(
            "[red]That cookie did not authenticate.[/] Copy it from a tab that is "
            "signed in, from a POST to /youtubei/v1/browse.\n"
            f"[dim]{escape(str(exc))}[/]"
        )
        raise typer.Exit(1) from exc
    console.print(f"[green]Logged in as[/] {escape(who)}")


@auth_app.command("logout")
def auth_logout() -> None:
    """Forget the stored credentials."""
    auth.logout()
    console.print("[green]Logged out.[/]")


if __name__ == "__main__":
    app()
