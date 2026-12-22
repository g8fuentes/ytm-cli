import json
import os
import time
from pathlib import Path

from ytmusicapi import YTMusic
from ytmusicapi.constants import YTM_DOMAIN
from ytmusicapi.helpers import get_authorization, sapisid_from_cookie
from ytmusicapi.setup import setup

from . import config

# the cookie value the SAPISIDHASH authorization header is derived from
SAPISID_KEY = "__Secure-3PAPISID"


def login_cookie(cookie: str, authuser: str = "0") -> None:
    """Store credentials built from a pasted Cookie header.

    ytmusicapi only recognises browser auth when the stored headers carry an
    authorization header containing SAPISIDHASH, so derive one from the cookie;
    its timestamp is refreshed on every request anyway. The origin header is
    added by ytmusicapi's own setup().
    """
    cookie = cookie.strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    if not cookie:
        raise ValueError("no cookie given")
    if SAPISID_KEY not in cookie:
        raise ValueError(f"cookie has no {SAPISID_KEY}, so it is not a signed-in session")

    try:
        sapisid = sapisid_from_cookie(cookie)
    except Exception as exc:
        raise ValueError(f"could not read {SAPISID_KEY} out of the cookie: {exc}") from exc

    authorization = get_authorization(f"{sapisid} {YTM_DOMAIN}")
    setup(
        filepath=str(config.auth_file()),
        headers_raw=(
            f"Cookie: {cookie}\nX-Goog-AuthUser: {authuser}\nAuthorization: {authorization}\n"
        ),
    )


class AuthError(Exception):
    """Stored credentials did not authenticate."""


def verify() -> str:
    """Confirm the stored credentials really authenticate; return the account name.

    A signed-out cookie still reaches the API, it just comes back without an
    account, so the parse blows up deep in ytmusicapi. Keep the detail short.
    """
    try:
        info = YTMusic(str(config.auth_file())).get_account_info()
        name = info.get("accountName")
    except Exception as exc:
        raise AuthError(f"{type(exc).__name__}: {str(exc)[:120]}") from exc
    if not name:
        raise AuthError("the response carried no account")
    return name


def is_logged_in() -> bool:
    return config.auth_file().exists()


def logout() -> None:
    config.auth_file().unlink(missing_ok=True)
    cookie_jar_path().unlink(missing_ok=True)


def cookie_jar_path() -> Path:
    return config.config_dir() / "cookies.txt"


def cookie_jar() -> Path | None:
    """The stored login as a Netscape cookies.txt, the format yt-dlp reads.

    Only used once YouTube asks yt-dlp to prove it is not a bot: a signed-in
    session is what gets past that check. Rewritten from the stored header each
    time, readable by the owner only. None when not logged in.
    """
    try:
        headers = json.loads(config.auth_file().read_text())
    except (OSError, ValueError):
        return None
    cookie = headers.get("cookie") or headers.get("Cookie")
    if not cookie:
        return None
    expires = str(int(time.time()) + 30 * 86400)
    lines = ["# Netscape HTTP Cookie File"]
    for part in cookie.split(";"):
        name, _, value = part.strip().partition("=")
        if name:
            lines.append("\t".join([".youtube.com", "TRUE", "/", "TRUE", expires, name, value]))
    path = cookie_jar_path()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def client() -> YTMusic:
    """Return an authenticated client if logged in, otherwise an anonymous one."""
    if is_logged_in():
        return YTMusic(str(config.auth_file()))
    return YTMusic()
