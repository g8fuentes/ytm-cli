"""Read the tinted-theming base16 scheme collection.

Standalone on purpose: the Nix build runs it as a script to turn the 300-odd
YAML files into one JSON file, so the app never parses YAML at startup.

    python3 base16.py <dir of scheme yaml files> <output.json>
"""

import json
import sys
from pathlib import Path

KEYS = [f"base0{c}" for c in "0123456789ABCDEF"]


def _hex(value) -> str:
    value = str(value).strip().lstrip("#")
    return "#" + value.lower()


def parse(data: dict, slug: str) -> dict | None:
    """One scheme, in either the current (palette:) or the legacy flat layout."""
    if str(data.get("system", "base16")) != "base16":
        return None
    palette = data.get("palette") or {k: data[k] for k in KEYS if k in data}
    if not all(k in palette for k in KEYS):
        return None
    return {
        "slug": slug,
        "name": str(data.get("name") or data.get("scheme") or slug),
        "author": str(data.get("author", "")),
        "variant": str(data.get("variant", "dark")),
        "palette": {k: _hex(palette[k]) for k in KEYS},
    }


def load_dir(folder: str | Path) -> list[dict]:
    import yaml

    schemes = []
    for path in sorted(Path(folder).glob("*.yaml")):
        scheme = parse(yaml.safe_load(path.read_text()), path.stem)
        if scheme:
            schemes.append(scheme)
    return schemes


def main() -> None:
    source, target = sys.argv[1], sys.argv[2]
    schemes = load_dir(source)
    Path(target).write_text(json.dumps(schemes, separators=(",", ":")))
    print(f"wrote {len(schemes)} base16 schemes to {target}")


if __name__ == "__main__":
    main()
