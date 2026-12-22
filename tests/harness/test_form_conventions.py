"""Conventions of the forms of the apps, read from the code without a database."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BROWSER_FORMATS = {"DateInput": "%Y-%m-%d"}


def _inputs(tree: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in BROWSER_FORMATS
    ]


def _format(call: ast.Call) -> object:
    value = next((item.value for item in call.keywords if item.arg == "format"), None)
    return value.value if isinstance(value, ast.Constant) else None


def test_every_date_field_shows_its_value_in_the_browser():
    """#263: without the format the browser drops the value, and saving erases the stored date."""
    found = wrong = 0
    places = []
    for path in sorted(ROOT.glob("med_*/**/*.py")):
        if "tests" in path.parts:
            continue
        for call in _inputs(ast.parse(path.read_text(encoding="utf-8"))):
            found += 1
            if _format(call) != BROWSER_FORMATS["DateInput"]:
                wrong += 1
                places.append(f"{path.relative_to(ROOT).as_posix()}:{call.lineno}")
    assert found, "no date field found: the check no longer reads the forms"
    assert not wrong, f"date fields without format: {places}"
