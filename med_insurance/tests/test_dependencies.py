"""The app's third-party library: ``lxml`` comes from the core, never in the app's package (#224).

The XSD validation of the TISS messages (``tiss/validation.py``) needs ``lxml``. The core
(``django-skeleton``) installs it, for its SAML login, as it does for the Assinatura digital: the app
declares no Python dependency and bundles no wheel. If the core stops installing it, this test fails
before the app does.
"""

from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

APP = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((APP / "manifest.json").read_text(encoding="utf-8"))


def _installed_by(root: str) -> dict[str, Version]:
    """Every distribution ``root`` installs here (any extra), with the version installed."""
    seen: dict[str, Version] = {}
    pending = [root]
    while pending:
        name = pending.pop()
        key = canonicalize_name(name)
        if key in seen:
            continue
        try:
            seen[key] = Version(importlib.metadata.version(name))
        except importlib.metadata.PackageNotFoundError:
            continue
        for item in importlib.metadata.requires(name) or ():
            requirement = Requirement(item)
            if (
                requirement.marker is None
                or requirement.marker.evaluate({"extra": ""})
                or "extra" in str(requirement.marker)
            ):
                pending.append(requirement.name)
    return seen


def test_the_core_installs_the_lxml_the_validation_uses():
    core = _installed_by("django-skeleton")
    assert "lxml" in core and core["lxml"] >= Version("5")
    from lxml import etree

    assert etree.LXML_VERSION >= (5,)


def test_the_package_bundles_no_library():
    assert MANIFEST["python_dependencies"] == []
    assert not [item for item in MANIFEST["files"] if item.get("role") == "wheel"]
