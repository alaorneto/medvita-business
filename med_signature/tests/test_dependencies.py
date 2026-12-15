"""``cryptography`` comes from the core (#167): the vault uses it, but does not bundle its own copy."""

from __future__ import annotations

import importlib.metadata
import re
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

REPOSITORY = Path(__file__).resolve().parents[2]
IMPORT = re.compile(r"^\s*(from|import)\s+cryptography\b", re.MULTILINE)


def test_the_core_requires_the_cryptography_the_vault_uses():
    requirements = [Requirement(item) for item in importlib.metadata.requires("django-skeleton") or ()]
    [core] = [item for item in requirements if item.name == "cryptography"]
    installed = Version(importlib.metadata.version("cryptography"))
    assert installed in core.specifier and installed >= Version("51")


def test_the_vault_bundles_no_cryptography_of_its_own():
    import json

    manifest = json.loads((REPOSITORY / "med_signature" / "manifest.json").read_text(encoding="utf-8"))
    assert all(item["name"].lower() != "cryptography" for item in manifest.get("python_dependencies", ()))


def test_no_other_app_uses_cryptography_outside_its_tests():
    found = [
        path.relative_to(REPOSITORY).as_posix()
        for path in REPOSITORY.glob("med_*/**/*.py")
        if not path.is_relative_to(REPOSITORY / "med_signature")
        and "tests" not in path.relative_to(REPOSITORY).parts
        and IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []
