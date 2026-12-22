"""Desktop notifications when the song changes."""

import shutil
import subprocess
import sys

# one notification slot for the app: each new song replaces the last one
# instead of stacking up a pile of them. dunst reads the stack tag, GNOME and
# others the canonical synchronous hint; daemons ignore what they don't know.
_REPLACE_HINTS = [
    "--hint=string:x-dunst-stack-tag:ytm-cli",
    "--hint=string:x-canonical-private-synchronous:ytm-cli",
]


def song(title: str, body: str, icon: str | None = None) -> None:
    """Fire and forget; a missing notifier must never break playback."""
    try:
        if sys.platform == "darwin":
            _macos(title, body)
        else:
            _freedesktop(title, body, icon)
    except Exception:
        pass


def _freedesktop(title: str, body: str, icon: str | None) -> None:
    binary = shutil.which("notify-send")
    if not binary:
        return
    command = [binary, "--app-name=ytm", "--urgency=low", *_REPLACE_HINTS]
    if icon:
        command.append(f"--icon={icon}")
    command += ["--", title, body]
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _macos(title: str, body: str) -> None:
    def quote(text: str) -> str:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    script = f"display notification {quote(body)} with title {quote(title)}"
    subprocess.Popen(
        ["osascript", "-e", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
