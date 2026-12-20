"""The signature's third-party libraries.

- ``cryptography`` comes from the core (#167): the vault uses it, but does not bundle its own copy.
- ``pyHanko`` and what the core does not install go in the app's package as exact pure wheels (#168);
  ``lxml``, ``certifi`` and ``idna``, which pyHanko asks for, come from the core like ``cryptography``.
- ``qrcode``, with which pyHanko draws the QR code of the verification (#178, #98), comes from the core
  too: ``django-skeleton`` requires it since v0.34.0, for the apps' QR code of a link
  (alaorneto/skeleton#1410), and also through ``django-allauth[mfa]``, whose ``mfa`` extra requires it.
"""

from __future__ import annotations

import importlib.metadata
import json
import re
from pathlib import Path

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPOSITORY = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((REPOSITORY / "med_signature" / "manifest.json").read_text(encoding="utf-8"))
DECLARED = {canonicalize_name(item["name"]): item for item in MANIFEST["python_dependencies"]}
CRYPTOGRAPHY = re.compile(r"^\s*(from|import)\s+cryptography\b", re.MULTILINE)
PYHANKO = re.compile(r"^\s*(from|import)\s+pyhanko(_certvalidator)?\b", re.MULTILINE)
QRCODE = re.compile(r"^\s*(from|import)\s+qrcode\b", re.MULTILINE)
FROM_THE_CORE = ("cryptography", "lxml", "certifi", "idna")
PURE = re.compile(r"-(py3|py2\.py3)-none-any\.whl$")
# The core's only release target (deploy/release/recipe.json of the core), and the oldest Python the
# app declares: the bundled wheels must cover pyHanko's requirements on both.
TARGETS = (
    {"python_version": "3.14", "python_full_version": "3.14.0", "sys_platform": "linux", "platform_system": "Linux"},
    {"python_version": "3.12", "python_full_version": "3.12.0", "sys_platform": "linux", "platform_system": "Linux"},
)


def _requirements(name: str, extras: frozenset[str], environment: dict) -> list[Requirement]:
    found = []
    for item in importlib.metadata.requires(name) or ():
        requirement = Requirement(item)
        if requirement.marker is None or any(
            requirement.marker.evaluate({**environment, "extra": extra}) for extra in extras | {""}
        ):
            found.append(requirement)
    return found


def _closure(root: str, environment: dict) -> dict[str, Version | None]:
    """Every distribution ``root`` installs on ``environment``, with the version installed here.

    One not installed here (only another Python's or platform's) is listed with ``None`` and not followed.
    """
    seen: dict[str, Version | None] = {}
    visited: set[tuple[str, frozenset[str]]] = set()
    pending = [(root, frozenset())]
    while pending:
        name, extras = pending.pop()
        key = canonicalize_name(name)
        if (key, extras) in visited:
            continue
        visited.add((key, extras))
        try:
            seen[key] = Version(importlib.metadata.version(name))
        except importlib.metadata.PackageNotFoundError:
            seen.setdefault(key, None)
            continue
        pending += [(item.name, frozenset(item.extras)) for item in _requirements(name, extras, environment)]
    return seen


def _target(values: dict) -> dict:
    return {**default_environment(), "platform_machine": "x86_64", "os_name": "posix", **values}


def _runtime_modules():
    for path in REPOSITORY.glob("med_*/**/*.py"):
        if "tests" not in path.relative_to(REPOSITORY).parts:
            yield path


# cryptography (#167)


def test_the_core_requires_the_cryptography_the_vault_uses():
    requirements = [Requirement(item) for item in importlib.metadata.requires("django-skeleton") or ()]
    [core] = [item for item in requirements if item.name == "cryptography"]
    installed = Version(importlib.metadata.version("cryptography"))
    assert installed in core.specifier and installed >= Version("51")


def test_no_other_app_uses_cryptography_outside_its_tests():
    found = [
        path.relative_to(REPOSITORY).as_posix()
        for path in _runtime_modules()
        if not path.is_relative_to(REPOSITORY / "med_signature") and CRYPTOGRAPHY.search(path.read_text("utf-8"))
    ]
    assert found == []


# qrcode (#178)


def _qrcode_from_the_core(environment: dict) -> Version | None:
    """The ``qrcode`` the core installs on ``environment``, when pyHanko's ``qr`` extra accepts it."""
    installed = _closure("django-skeleton", environment).get("qrcode")
    [wanted] = [item for item in _requirements("pyhanko", frozenset({"qr"}), _target({})) if item.name == "qrcode"]
    return installed if installed is not None and installed in wanted.specifier else None


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target["python_version"])
def test_the_core_installs_the_qrcode_pyhanko_draws_with(target):
    found = _qrcode_from_the_core(_target(target))
    assert found is not None and found >= Version("7.3.1")


def test_without_the_core_bringing_it_the_qrcode_test_fails(monkeypatch):
    requires = importlib.metadata.requires

    def without_qrcode(name):
        # A core that no longer brings qrcode, by itself or by its login (allauth): pyHanko still asks for it.
        items = requires(name) or []
        if canonicalize_name(name) not in ("django-skeleton", "django-allauth"):
            return items
        return [item for item in items if Requirement(item).name != "qrcode"]

    monkeypatch.setattr(importlib.metadata, "requires", without_qrcode)
    assert _qrcode_from_the_core(_target(TARGETS[0])) is None


def test_the_package_does_not_bundle_qrcode():
    assert "qrcode" not in DECLARED


def test_no_other_app_uses_qrcode_outside_its_tests():
    found = [
        path.relative_to(REPOSITORY).as_posix()
        for path in _runtime_modules()
        if not path.is_relative_to(REPOSITORY / "med_signature") and QRCODE.search(path.read_text("utf-8"))
    ]
    assert found == []


# pyHanko (#168)


def test_the_package_bundles_pyhanko_as_exact_pure_wheels():
    assert DECLARED["pyhanko"]["version"] == "0.38.2"
    assert DECLARED["pyhanko-certvalidator"]["version"] == "0.33.1"
    inventory = {item["path"]: item for item in MANIFEST["files"] if item["path"].startswith("wheels/")}
    for item in DECLARED.values():
        assert PURE.search(item["wheel"]), item["wheel"]
        assert inventory[item["wheel"]]["sha256"] == item["sha256"]
        assert inventory[item["wheel"]]["role"] == "wheel"
    assert len(inventory) == len(DECLARED)


@pytest.mark.parametrize("target", TARGETS, ids=["core-target", "python-3.12"])
def test_the_core_brings_what_pyhanko_needs_and_the_app_duplicates_none(target):
    core = _closure("django-skeleton", _target(target))
    assert set(FROM_THE_CORE) <= core.keys()
    # A bundled copy of something the core installs would replace the core's pin in the lock.
    assert DECLARED.keys().isdisjoint(core)


@pytest.mark.parametrize("target", TARGETS, ids=["core-target", "python-3.12"])
def test_the_bundled_wheels_and_the_core_cover_every_requirement(target):
    environment = _target(target)
    core = _closure("django-skeleton", environment)
    for name, item in DECLARED.items():
        assert importlib.metadata.version(name) == item["version"], f"{name}: install the bundled wheels"
        for requirement in _requirements(name, frozenset(), environment):
            dependency = canonicalize_name(requirement.name)
            assert dependency in DECLARED or dependency in core, f"{name} needs {dependency}, which nobody installs"
            # A distribution of the core that this Python does not have (another version's) is the core's.
            version = Version(DECLARED[dependency]["version"]) if dependency in DECLARED else core[dependency]
            assert version is None or requirement.specifier.contains(version, prereleases=True), (
                f"{name}: {requirement}"
            )


def test_pyhanko_imports_with_the_bundled_version():
    from pyhanko.version import __version__

    assert __version__ == DECLARED["pyhanko"]["version"]


def test_no_other_app_declares_or_imports_pyhanko():
    others = [path for path in REPOSITORY.glob("med_*/manifest.json") if path.parent.name != "med_signature"]
    others += list(REPOSITORY.glob("tests/apps/*/manifest.json"))
    for path in others:
        names = {canonicalize_name(item["name"]) for item in json.loads(path.read_text("utf-8"))["python_dependencies"]}
        assert names.isdisjoint({"pyhanko", "pyhanko-certvalidator"}), path
    found = [
        path.relative_to(REPOSITORY).as_posix()
        for path in REPOSITORY.glob("med_*/**/*.py")
        if not path.is_relative_to(REPOSITORY / "med_signature") and PYHANKO.search(path.read_text("utf-8"))
    ]
    assert found == []
