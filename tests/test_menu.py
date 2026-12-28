"""Menu contract for the Business apps."""

import json
from pathlib import Path

from skeleton.common.icons import CONCEPT_ICONS
from skeleton.common.stroke_icons import stroke_icon_markup

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = [
    (path.parent, entry)
    for path in sorted(ROOT.glob("med_*/manifest.json"))
    for entry in json.loads(path.read_text(encoding="utf-8"))["runtime"].get("navigation", [])
]


def test_menu_icons():
    owners = {}
    for app, entry in ENTRIES:
        if "icon_svg" in entry:
            markup = stroke_icon_markup((app / entry["icon_svg"]).read_bytes())
            assert owners.setdefault(markup, app) == app
        else:
            assert entry.get("icon") in CONCEPT_ICONS and entry["icon"] != "apps", app.name


def test_support_menu():
    groups = {entry["url_name"]: entry["subject"] for _, entry in ENTRIES}
    assert groups["med_assistant:home"] == "Apoio"
    assert groups["med_interop:home"] == "Apoio"
    assert groups["med_messages:inbox"] == "Apoio"
    assert groups["med_messages:forwarded"] == "Meu trabalho"
