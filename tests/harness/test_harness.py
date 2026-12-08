"""O harness e as ferramentas do repositório: banco descartável, conferência do pacote e ordem das apps."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from skeleton.testing.database import disposable_database_pair

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_package = _load("business_check_package", ROOT / "tools" / "check_package.py")
devenv = _load("business_devenv", ROOT / "tools" / "devenv.py")
harness = _load("business_conftest", ROOT / "conftest.py")


# Banco descartável


def test_each_worker_gets_its_own_test_database() -> None:
    url = "postgresql://skeleton_runtime@127.0.0.1:5432/ci_skeleton_test"
    assert harness.worker_url(url, "gw3") == "postgresql://skeleton_runtime@127.0.0.1:5432/ci_gw3_skeleton_test"


@pytest.mark.parametrize("database", ["medvita", "medvita_test", "_skeleton_test"])
def test_the_worker_database_refuses_a_name_outside_the_test_suffix(database: str) -> None:
    with pytest.raises(RuntimeError, match="_skeleton_test"):
        harness.worker_url(f"postgresql://skeleton_runtime@127.0.0.1:5432/{database}", "gw0")


def test_the_disposable_pair_refuses_a_database_outside_the_test_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKELETON_TEST_ALLOW_SCHEMA_RESET", "1")
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://skeleton_runtime@127.0.0.1:5432/medvita")
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", "postgresql://skeleton_owner@127.0.0.1:5432/medvita")
    with pytest.raises(RuntimeError, match="_skeleton_test"):
        disposable_database_pair()


# Conferência do pacote

APPS = {"med_nfse", "med_signature", "med_business_example"}


def test_a_clean_package_has_no_problem() -> None:
    paths = ["LICENSE", "manifest.json", "apps.py", "service_api.py", "docs/spec.md", "migrations/0001_initial.py"]
    assert check_package.problems(paths, "med_nfse", APPS) == []


@pytest.mark.parametrize("path", ["AGENTS.md", ".gitattributes", "conftest.py", "pyproject.toml", "docs/AGENTS.md"])
def test_a_development_file_fails_the_package(path: str) -> None:
    assert check_package.problems(["LICENSE", path], "med_nfse", APPS) == [f"development file in the package: {path}"]


@pytest.mark.parametrize("path", ["suite.json", "tools/devenv.py", ".github/workflows/ci.yml", "var/x.py"])
def test_a_repository_file_fails_the_package(path: str) -> None:
    assert check_package.problems(["LICENSE", path], "med_nfse", APPS) == [f"repository file in the package: {path}"]


def test_a_file_of_another_app_fails_the_package() -> None:
    path = "med_signature/service_api.py"
    assert check_package.problems(["LICENSE", path], "med_nfse", APPS) == [
        f"file of another app in the package: {path}"
    ]


def test_a_package_without_license_fails() -> None:
    assert check_package.problems(["manifest.json"], "med_nfse", APPS) == ["the package has no LICENSE"]


def test_the_repository_apps_include_the_reference_app() -> None:
    assert "med_business_example" in check_package.repository_apps()


# Ordem das apps


def _app(root: Path, name: str, dependencies: dict[str, str]) -> None:
    (root / name).mkdir()
    manifest = {"app_id": f"io.medvita.{name.removeprefix('med_')}", "dependencies": dependencies}
    (root / name / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_a_dependency_loads_before_the_app_that_depends_on_it(tmp_path: Path) -> None:
    _app(tmp_path, "med_nfse", {"io.medvita.signature": ">=0.1.0", "io.medvita.finance": ">=0.9.0"})
    _app(tmp_path, "med_prescription", {"io.medvita.signature": ">=0.1.0"})
    _app(tmp_path, "med_signature", {"io.medvita.patients": ">=0.9.0"})
    order = devenv.business_apps(tmp_path)
    assert sorted(order) == ["med_nfse", "med_prescription", "med_signature"]
    assert order.index("med_signature") < order.index("med_nfse")
    assert order.index("med_signature") < order.index("med_prescription")


def test_a_circular_dependency_is_refused(tmp_path: Path) -> None:
    _app(tmp_path, "med_a", {"io.medvita.b": ">=0.1.0"})
    _app(tmp_path, "med_b", {"io.medvita.a": ">=0.1.0"})
    with pytest.raises(SystemExit, match="circular"):
        devenv.business_apps(tmp_path)


def test_the_core_pin_comes_from_the_ci() -> None:
    assert devenv.pinned_core_ref().startswith("v")
