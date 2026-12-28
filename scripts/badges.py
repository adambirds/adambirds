"""Render the README badges in assets/badges/ from badges.json and icons/.

Run it after editing badges.json: python3 scripts/badges.py
"""

import json
import re
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parent / "assets" / "badges"

NARROW = set("IJ.,'!|:; -")
WIDE = set("MW@%+#")


def text_width(text: str) -> int:
    """Approximate width of 10px bold uppercase text with letter spacing."""
    return round(sum(5.5 if c in NARROW else 11.5 if c in WIDE else 8.8 for c in text))


def is_light(colour: str) -> bool:
    red, green, blue = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return (red * 299 + green * 587 + blue * 114) / 1000 > 165


def render_badge(label: str, colour: str, icon_path: str, icon_colour: str) -> str:
    text = label.upper()
    length = text_width(text)
    width = 34 + length + 12
    ink = "#1f2328" if is_light(colour) else "#ffffff"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="28" '
        f'viewBox="0 0 {width} 28" role="img" aria-label="{escape(label)}">'
        f"<title>{escape(label)}</title>"
        f'<rect width="{width}" height="28" rx="4" fill="{colour}"/>'
        f'<path transform="translate(11 7) scale(.5833)" fill="{icon_colour}" d="{icon_path}"/>'
        f'<text x="34" y="17.6" fill="{ink}" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        f'font-size="10" font-weight="700" textLength="{length}">{escape(text)}</text>'
        "</svg>\n"
    )


def load_icon(name: str) -> str:
    match = re.search(r'<path d="([^"]+)"', (HERE / "icons" / f"{name}.svg").read_text())
    if match is None:
        raise ValueError(f"No path found in icon {name}")
    return match.group(1)


def main() -> None:
    badges = json.loads((HERE / "badges.json").read_text())
    rendered = {
        name: render_badge(b["label"], b["color"], load_icon(b["icon"]), b["icon_color"])
        for name, b in badges.items()
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for old in OUTPUT.glob("*.svg"):
        if old.stem not in rendered:
            old.unlink()
    for name, svg in rendered.items():
        (OUTPUT / f"{name}.svg").write_text(svg)
    print(f"Wrote {len(rendered)} badges")


if __name__ == "__main__":
    main()
