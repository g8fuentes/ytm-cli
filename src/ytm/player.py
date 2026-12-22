import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import config

# kept so the child can be reaped instead of lingering as a zombie
_process: subprocess.Popen | None = None


class PlayerError(Exception):
    pass


def _socket_path() -> str:
    return str(config.mpv_socket())


def is_running() -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            s.connect(_socket_path())
            return True
    except OSError:
        return False


def _ytdl_path() -> str | None:
    """The yt-dlp executable mpv's ytdl_hook should run to resolve streams.

    Installed with pipx (or into a venv that is not activated), yt-dlp sits next
    to our own interpreter but not on PATH, and mpv only searches PATH -- so
    streaming would fail even though yt-dlp is installed. Point mpv at it.
    """
    found = shutil.which("yt-dlp")
    if found:
        return found
    beside = Path(sys.executable).parent / ("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
    return str(beside) if beside.exists() else None


def ensure_started() -> None:
    if is_running():
        return
    sock = _socket_path()
    with contextlib.suppress(FileNotFoundError):
        os.remove(sock)

    # stderr goes to a file rather than a pipe nobody drains, which would block
    # mpv once the pipe filled up
    global _process
    log_path = config.runtime_dir() / "mpv.log"
    log = open(log_path, "wb")
    command = [
        "mpv",
        "--no-video",
        "--idle=yes",
        "--force-window=no",
        f"--input-ipc-server={sock}",
    ]
    ytdl = _ytdl_path()
    if ytdl:
        command.append(f"--script-opts=ytdl_hook-ytdl_path={ytdl}")
    try:
        _process = proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
            # deliberately NOT start_new_session: staying in our session means a
            # terminal hangup reaches mpv too, so no music outlives the app
        )
    except FileNotFoundError as exc:
        raise PlayerError(
            "mpv is not installed. Install it with your package manager "
            "(apt/dnf/pacman install mpv, brew install mpv)."
        ) from exc
    finally:
        log.close()
    config.mpv_pid_file().write_text(str(proc.pid))

    for _ in range(50):
        if is_running():
            return
        if proc.poll() is not None:
            details = ""
            with contextlib.suppress(OSError):
                details = log_path.read_text(errors="replace").strip()[-300:]
            raise PlayerError(f"mpv exited immediately: {details}")
        time.sleep(0.1)
    raise PlayerError(f"mpv did not start in time (socket: {sock})")


def _send(command: list) -> dict:
    ensure_started()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(3)
        s.connect(_socket_path())
        s.sendall((json.dumps({"command": command}) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        for line in data.decode().splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "error" in obj:
                return obj
        return {"error": "no response"}


def get_property(name: str):
    res = _send(["get_property", name])
    return res.get("data")


def set_property(name: str, value) -> None:
    _send(["set_property", name, value])


def stream_url(video_id: str) -> str:
    """mpv's ytdl_hook resolves this with yt-dlp, so playback needs no download."""
    return f"https://music.youtube.com/watch?v={video_id}"


# titles come from the files' own tags (embedded at download time) or from the
# stream; setting force-media-title here would be global and relabel every entry
def load(target: str, append: bool = False) -> None:
    mode = "append-play" if append else "replace"
    _send(["loadfile", target, mode])
    if not append:
        # mpv keeps an earlier pause across a replace, so starting something
        # new would silently load but not play
        _send(["set_property", "pause", False])


def play_next(target: str) -> None:
    """Put this right after the current entry and switch to it immediately.

    insert-next-play is not enough: like append-play it only starts playback
    when nothing is playing, so the current song would carry on. Inserting and
    then forcing playlist-next cuts it off.
    """
    position = get_property("playlist-pos")
    # careful: position 0 is falsy but means the first entry is current
    if position is not None and position >= 0:
        _send(["loadfile", target, "insert-next"])
        _send(["playlist-next", "force"])
    else:
        _send(["loadfile", target, "append-play"])
    _send(["set_property", "pause", False])


def use_cookies(path: str) -> None:
    """Have mpv's ytdl_hook pass the session to yt-dlp for every stream after this."""
    _send(["set_property", "ytdl-raw-options", {"cookies": path}])


def replace_entry(old: str, new: str) -> None:
    """Swap the queue entry for `old` with `new` in place and play it.

    Used when a stream failed or is still stuck: retrying the same URL, or
    switching to the file that finished downloading meanwhile.
    """
    entries = playlist()
    index = next((i for i, e in enumerate(entries) if e.get("filename") == old), None)
    if index is None:
        play_next(new)
        return
    _send(["loadfile", new, "insert-at", index])
    _send(["playlist-remove", index + 1])
    _send(["set_property", "playlist-pos", index])
    _send(["set_property", "pause", False])


def log_since(offset: int) -> tuple[int, str]:
    """What mpv wrote to its log since `offset`; ytdl_hook reports failures there.

    The log starts over whenever mpv does, so a shrunken file reads from 0.
    """
    path = config.runtime_dir() / "mpv.log"
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0
        if size == offset:
            return offset, ""
        with open(path, "rb") as handle:
            handle.seek(offset)
            data = handle.read(size - offset)
        return size, data.decode(errors="replace")
    except OSError:
        return 0, ""


def playlist() -> list[dict]:
    """The queue as mpv sees it: filename, title and which entry is current."""
    if not is_running():
        return []
    return get_property("playlist") or []


def playlist_append(target: str) -> None:
    load(target, append=True)


def play_pause(pause: bool | None = None) -> None:
    if pause is None:
        pause = not bool(get_property("pause"))
    set_property("pause", pause)


def stop() -> None:
    _send(["stop"])


def next_track() -> None:
    _send(["playlist-next", "weak"])


def prev_track() -> None:
    _send(["playlist-prev", "weak"])


def set_volume(level: float) -> None:
    set_property("volume", level)


def clear_queue() -> None:
    _send(["playlist-clear"])


def _pid() -> int | None:
    try:
        return int(config.mpv_pid_file().read_text().strip())
    except (OSError, ValueError):
        return None


def _alive(pid: int) -> bool:
    """Whether the process is still playing anything.

    kill(pid, 0) also succeeds for a zombie that has exited but not been reaped,
    so the process state is checked too.
    """
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text()
        return stat.rsplit(") ", 1)[-1].split(" ", 1)[0] != "Z"
    except OSError:
        return True


def _wait_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return not _alive(pid)


def quit() -> None:
    """Shut mpv down for good: ask, then insist, then stop asking.

    Nothing of ours should outlive the interface, so this escalates instead of
    trusting the IPC request to land. Bounded at roughly a second and a half.
    """
    pid = _pid()
    if is_running():
        with contextlib.suppress(Exception):
            _send(["quit"])

    if pid is not None and not _wait_gone(pid, 0.5):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
        if not _wait_gone(pid, 0.5):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
            _wait_gone(pid, 0.5)

    global _process
    if _process is not None:
        with contextlib.suppress(Exception):
            _process.wait(timeout=1)  # reap it, so no zombie is left behind
        _process = None

    for path in (config.mpv_socket(), config.mpv_pid_file()):
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)


def install_exit_cleanup() -> None:
    """Take mpv down with us when the terminal hangs up or we are terminated."""

    def handler(signal_number, _frame):
        quit()
        signal.signal(signal_number, signal.SIG_DFL)
        os.kill(os.getpid(), signal_number)

    for signal_number in (signal.SIGHUP, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(signal_number, handler)


SNAPSHOT = (
    "media-title",
    "pause",
    "time-pos",
    "duration",
    "volume",
    "playlist-pos",
    "playlist-count",
    "playlist",
    "audio-codec-name",
    "audio-bitrate",
    "audio-params/samplerate",
    "metadata/by-key/album",
)


def snapshot() -> dict:
    """Everything the interface shows, in one socket round trip.

    Asking property by property costs a connection each, and the interface
    polls twice a second, so all requests go down one connection tagged with a
    request_id and the replies are matched back up.
    """
    if not is_running():
        return {"running": False}
    values: dict = {}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(_socket_path())
            payload = "".join(
                json.dumps({"command": ["get_property", name], "request_id": index}) + "\n"
                for index, name in enumerate(SNAPSHOT)
            )
            s.sendall(payload.encode())
            buffer = b""
            while len(values) < len(SNAPSHOT):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                *lines, buffer = buffer.split(b"\n")
                for line in lines:
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        continue
                    index = reply.get("request_id")
                    if isinstance(index, int) and 0 <= index < len(SNAPSHOT):
                        values[SNAPSHOT[index]] = reply.get("data")
    except OSError:
        return {"running": False}
    return {
        "running": True,
        "title": values.get("media-title"),
        "paused": values.get("pause"),
        "position": values.get("time-pos"),
        "duration": values.get("duration"),
        "volume": values.get("volume"),
        "playlist_pos": values.get("playlist-pos"),
        "playlist_count": values.get("playlist-count"),
        "playlist": values.get("playlist") or [],
        "codec": values.get("audio-codec-name"),
        "bitrate": values.get("audio-bitrate"),
        "samplerate": values.get("audio-params/samplerate"),
        "album": values.get("metadata/by-key/album"),
    }


def seek_seconds(seconds: float) -> None:
    """Jump to an absolute time in the current song."""
    _send(["seek", max(0.0, seconds), "absolute", "exact"])


def seek_fraction(fraction: float) -> None:
    """Jump to a point in the current song, 0.0 the start and 1.0 the end."""
    percent = max(0.0, min(fraction, 0.999)) * 100
    _send(["seek", percent, "absolute-percent", "exact"])


def status() -> dict:
    if not is_running():
        return {"running": False}
    return {
        "running": True,
        "title": get_property("media-title"),
        "paused": get_property("pause"),
        "position": get_property("time-pos"),
        "duration": get_property("duration"),
        "volume": get_property("volume"),
        "playlist_pos": get_property("playlist-pos"),
        "playlist_count": get_property("playlist-count"),
    }
