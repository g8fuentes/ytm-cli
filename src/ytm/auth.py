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


def client() -> YTMusic:
    """Return an authenticated client if logged in, otherwise an anonymous one."""
    if is_logged_in():
        return YTMusic(str(config.auth_file()))
    return YTMusic()
