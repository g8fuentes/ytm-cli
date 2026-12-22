"""Turn the base16 schemes into Textual themes, and remember the choice."""

import json
import os
from functools import cache
from importlib import resources

from textual.theme import Theme

from . import config

DEFAULT_THEME = "textual-dark"
PREFIX = "base16-"


@cache
def schemes() -> list[dict]:
    """The collection: the JSON shipped inside the package, unless an override
    points elsewhere -- YTM_BASE16_JSON at another built file, or YTM_BASE16_DIR
    at a folder of scheme YAML (needs pyyaml)."""
    built = os.environ.get("YTM_BASE16_JSON")
    if built and os.path.exists(built):
        with open(built) as handle:
            return json.load(handle)
    folder = os.environ.get("YTM_BASE16_DIR")
    if folder and os.path.isdir(folder):
        try:
            from .base16 import load_dir

            return load_dir(folder)
        except ImportError:
            pass
    try:
        bundled = resources.files("ytm") / "data" / "base16.json"
        return json.loads(bundled.read_text())
    except (OSError, ValueError):
        return []


def theme_name(scheme: dict) -> str:
    # prefixed, since base16 and Textual both ship a "nord", a "dracula", ...
    return PREFIX + scheme["slug"]


def to_theme(scheme: dict) -> Theme:
    """The usual base16 roles: 00-02 the backgrounds from darkest up, 05 the
    text, 08-0E red, orange, yellow, green, cyan, blue, purple."""
    p = scheme["palette"]
    return Theme(
        name=theme_name(scheme),
        primary=p["base0D"],
        secondary=p["base0E"],
        accent=p["base09"],
        warning=p["base0A"],
        error=p["base08"],
        success=p["base0B"],
        foreground=p["base05"],
        background=p["base00"],
        surface=p["base01"],
        panel=p["base02"],
        dark=scheme["variant"] != "light",
        variables={"ytm-muted": p["base03"], "ytm-track": p["base02"]},
    )


@cache
def all_themes() -> list[Theme]:
    return [to_theme(s) for s in schemes()]


def by_name() -> dict[str, dict]:
    return {theme_name(s): s for s in schemes()}


def saved() -> str:
    return config.load_settings().get("theme", DEFAULT_THEME)


def save(name: str) -> None:
    values = config.load_settings()
    values["theme"] = name
    config.save_settings(values)
