"""O harness e as ferramentas do repositório: banco descartável, conferência do pacote e ordem das apps."""

from __future__ import annotations

import importlib.util
import json
import tomllib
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
app_wheels = _load("business_app_wheels", ROOT / "tools" / "app_wheels.py")
publish_packages = _load("business_publish_packages", ROOT / "tools" / "publish_packages.py")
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


# Wheels das apps (#168)


def _wheel_app(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(app_wheels, "ROOT", root)
    (root / "med_x").mkdir()
    manifest = {"files": [{"path": "LICENSE", "role": "doc", "sha256": "0" * 64, "size": 1}], "python_dependencies": []}
    (root / "med_x" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root / "med_x" / "manifest.json"


def _wheel_file(directory: Path, name: str, data: bytes = b"wheel") -> Path:
    directory.mkdir(exist_ok=True)
    (directory / name).write_bytes(data)
    return directory / name


def test_pin_writes_the_wheels_and_keeps_the_other_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = _wheel_app(tmp_path, monkeypatch)
    wheels = tmp_path / "wheels"
    paths = [
        _wheel_file(wheels, "uritools-7.0.3-py3-none-any.whl"),
        _wheel_file(wheels, "Asn1crypto-1.5.1-py2.py3-none-any.whl", b"x"),
    ]
    app_wheels.pin("med_x", paths)
    written = json.loads(manifest.read_text(encoding="utf-8"))
    assert [item["name"] for item in written["python_dependencies"]] == ["asn1crypto", "uritools"]
    assert written["python_dependencies"][1]["sha256"] == app_wheels.sha256(b"wheel")
    assert [item["path"] for item in written["files"]] == [
        "LICENSE",
        "wheels/Asn1crypto-1.5.1-py2.py3-none-any.whl",
        "wheels/uritools-7.0.3-py3-none-any.whl",
    ]
    assert b"\r\n" not in manifest.read_bytes()


@pytest.mark.parametrize(
    "names",
    [
        ["lxml-6.2.1-cp314-cp314-manylinux_2_28_x86_64.whl"],
        ["attrs-26.1.0-py3-none-any.whl", "attrs-26.0.0-py3-none-any.whl"],
    ],
    ids=["native", "repeated"],
)
def test_pin_refuses_a_native_or_repeated_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str]
) -> None:
    manifest = _wheel_app(tmp_path, monkeypatch)
    before = manifest.read_bytes()
    with pytest.raises(app_wheels.WheelError):
        app_wheels.pin("med_x", [_wheel_file(tmp_path / "wheels", name) for name in names])
    assert manifest.read_bytes() == before


def _pinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: bytes = b"wheel") -> None:
    _wheel_app(tmp_path, monkeypatch)
    app_wheels.pin("med_x", [_wheel_file(tmp_path / "source", "attrs-26.1.0-py3-none-any.whl", data)])


def _pypi(monkeypatch: pytest.MonkeyPatch, digest: str, url: str, data: bytes) -> list[str]:
    calls = []

    def get(address: str) -> bytes:
        calls.append(address)
        if address.startswith("https://pypi.org/"):
            entry = {"filename": "attrs-26.1.0-py3-none-any.whl", "url": url, "digests": {"sha256": digest}}
            return json.dumps({"urls": [entry]}).encode()
        return data

    monkeypatch.setattr(app_wheels, "_get", get)
    return calls


def test_fetch_downloads_and_checks_the_declared_wheel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pinned(tmp_path, monkeypatch)
    calls = _pypi(monkeypatch, app_wheels.sha256(b"wheel"), "https://files.pythonhosted.org/a.whl", b"wheel")
    [path] = app_wheels.fetch("med_x", tmp_path / "out")
    assert path.read_bytes() == b"wheel"
    assert calls == ["https://pypi.org/pypi/attrs/26.1.0/json", "https://files.pythonhosted.org/a.whl"]
    calls.clear()
    assert app_wheels.fetch("med_x", tmp_path / "out") == [path]
    assert calls == []


@pytest.mark.parametrize(
    ("digest", "url", "data"),
    [
        ("0" * 64, "https://files.pythonhosted.org/a.whl", b"wheel"),
        (None, "https://example.com/a.whl", b"wheel"),
        (None, "https://files.pythonhosted.org/a.whl", b"other"),
    ],
    ids=["pypi-digest", "host", "downloaded-bytes"],
)
def test_fetch_refuses_a_wheel_that_does_not_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, digest: str | None, url: str, data: bytes
) -> None:
    _pinned(tmp_path, monkeypatch)
    _pypi(monkeypatch, digest or app_wheels.sha256(b"wheel"), url, data)
    with pytest.raises(app_wheels.WheelError):
        app_wheels.fetch("med_x", tmp_path / "out")
    assert not (tmp_path / "out" / "attrs-26.1.0-py3-none-any.whl").exists()


def test_fetch_refuses_a_changed_file_in_the_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pinned(tmp_path, monkeypatch)
    _wheel_file(tmp_path / "out", "attrs-26.1.0-py3-none-any.whl", b"tampered")
    with pytest.raises(app_wheels.WheelError, match="SHA-256"):
        app_wheels.fetch("med_x", tmp_path / "out")


def test_an_app_outside_the_repository_is_refused() -> None:
    with pytest.raises(app_wheels.WheelError):
        app_wheels.manifest_path("../outside")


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


# Publicação dos pacotes (#239)


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v0.4.0", ("0.4.0", "stable")),
        ("v1.2.3-beta.1", ("1.2.3-beta.1", "beta")),
        ("v0.4.0-rc.2", ("0.4.0-rc.2", "rc")),
    ],
)
def test_the_tag_gives_the_version_and_the_channel(tag: str, expected: tuple[str, str]) -> None:
    assert publish_packages.parse_tag(tag) == expected


@pytest.mark.parametrize("tag", ["0.4.0", "v0.4", "v0.4.0-dev.1", "main", "v0.4.0/x"])
def test_a_tag_that_is_not_a_version_is_refused(tag: str) -> None:
    with pytest.raises(publish_packages.PublishError, match="não é uma tag"):
        publish_packages.parse_tag(tag)


def test_every_app_here_is_published_and_the_reference_app_is_not() -> None:
    manifests = publish_packages.app_manifests()
    assert set(manifests) == {path.parent.name for path in ROOT.glob("med_*/manifest.json")}
    assert "med_business_example" not in manifests
    (version,) = {manifest["version"] for manifest in manifests.values()}  # One release train.
    publish_packages.check_versions(manifests, version)


def test_a_manifest_of_another_version_stops_the_publication() -> None:
    manifests = {"med_nfse": {"package_name": "med_nfse", "version": "0.3.0", "publisher": "katua-tech"}}
    with pytest.raises(publish_packages.PublishError, match="med_nfse"):
        publish_packages.check_versions(manifests, "0.4.0")


@pytest.mark.parametrize("change", [{"trusted": False}, {"version": "0.3.0"}, {"publisher": "outro"}])
def test_an_unexpected_package_is_refused(change: dict) -> None:
    manifest = {"app_id": "io.medvita.nfse", "version": "0.4.0", "publisher": "katua-tech", "package_name": "med_nfse"}
    good = {"trusted": True, "manifest": manifest}
    publish_packages.check_package(good, manifest)
    trusted = change.get("trusted", True)
    fields = {key: value for key, value in change.items() if key != "trusted"}
    with pytest.raises(publish_packages.PublishError, match="inesperado"):
        publish_packages.check_package({"trusted": trusted, "manifest": manifest | fields}, manifest)


def _index(artifact: str) -> dict:
    entry = {"component_id": "io.medvita.nfse", "version": "0.4.0", "artifact": artifact, "digest": "a1"}
    return {"catalog": {"entries": [entry]}}


def test_the_index_points_each_package_to_its_release() -> None:
    artifact = "v0.4.0/med_nfse-0.4.0.skapp"
    assert publish_packages.check_index(_index(artifact), {artifact: "a1"}) == [f"io.medvita.nfse 0.4.0 {artifact} a1"]
    for expected in ({artifact: "b2"}, {"v0.4.0/med_intake-0.4.0.skapp": "a1"}):
        with pytest.raises(publish_packages.PublishError, match="ausente do índice"):
            publish_packages.check_index(_index(artifact), expected)
    for wrong in ("med_nfse-0.4.0.skapp", "v0.4.0/x/med_nfse-0.4.0.skapp"):
        with pytest.raises(publish_packages.PublishError, match="artefato fora"):
            publish_packages.check_index(_index(wrong), {})


def test_the_index_also_points_the_suite_to_its_release() -> None:
    suite = {"suite_id": "io.medvita.business", "version": "0.4.0", "digest": "c3"}
    package, artifact = "v0.4.0/io.medvita.nfse-0.4.0.skapp", "v0.4.0/io.medvita.business-0.4.0.sksuite"
    index = _index(package)
    with pytest.raises(publish_packages.PublishError, match="ausente do índice"):
        publish_packages.check_index(index, {package: "a1", artifact: "c3"})
    index["catalog"]["suites"] = [suite | {"artifact": artifact}]
    assert publish_packages.check_index(index, {package: "a1", artifact: "c3"}) == [
        f"io.medvita.business 0.4.0 {artifact} c3",
        f"io.medvita.nfse 0.4.0 {package} a1",
    ]


# A suíte (#270)


def _suite() -> dict:
    return json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))


def test_every_app_here_is_a_member_of_the_suite() -> None:
    publish_packages.check_suite(_suite(), publish_packages.app_manifests(), _suite()["version"])


def test_the_automation_writes_the_version_of_the_suite_and_of_every_member() -> None:
    config = tomllib.loads((ROOT / ".github" / "dev-workflow.toml").read_text(encoding="utf-8"))
    written = {item["path"] for item in config["versioning"]["files"]}
    assert {"suite.json", *(f"{package}/manifest.json" for package in publish_packages.app_manifests())} <= written


@pytest.mark.parametrize("problem", ["version", "not listed", "not declared", "listed without an app"])
def test_an_app_out_of_step_with_the_suite_stops_the_publication(problem: str) -> None:
    suite, manifests = _suite(), publish_packages.app_manifests()
    version = "9.9.9" if problem == "version" else suite["version"]
    if problem == "not listed":
        suite["members"]["optional"].remove("io.medvita.nfse")
    elif problem == "not declared":
        del manifests["med_nfse"]["suite"]
    elif problem == "listed without an app":
        suite["members"]["optional"].append("io.medvita.ghost")
    with pytest.raises(publish_packages.PublishError, match=r"suite\.json"):
        publish_packages.check_suite(suite, manifests, version)


def _packages(root: Path, **directories: dict[str, bytes]) -> tuple[Path, Path, Path]:
    for name in ("built", "published", "upload"):
        (root / name).mkdir()
        for file, data in directories.get(name, {}).items():
            (root / name / file).write_bytes(data)
    return root / "built", root / "published", root / "upload"


def test_an_incomplete_release_gets_only_what_is_missing(tmp_path: Path) -> None:
    built = {"a.skapp": b"a", "b.skapp": b"b", "s.sksuite": b"s"}
    paths = _packages(tmp_path, built=built, published={"a.skapp": b"a"})
    assert publish_packages.missing_packages(*paths) == ["b.skapp", "s.sksuite"]
    assert {path.name: path.read_bytes() for path in paths[2].iterdir()} == {"b.skapp": b"b", "s.sksuite": b"s"}


def test_a_published_package_of_another_build_stops_the_publication(tmp_path: Path) -> None:
    paths = _packages(tmp_path, built={"a.skapp": b"a", "b.skapp": b"b"}, published={"b.skapp": b"other"})
    with pytest.raises(publish_packages.PublishError, match=r"b\.skapp"):
        publish_packages.missing_packages(*paths)
    assert not list(paths[2].iterdir())
