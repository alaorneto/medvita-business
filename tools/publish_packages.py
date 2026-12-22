"""Monta, assina e indexa os pacotes `.skapp` de todas as apps daqui, para uma tag de versão.

    python tools/publish_packages.py publish --tag v0.4.0 --work DIR --private-key K --public-key P
    python tools/publish_packages.py renew --tag v0.4.0 --work DIR --private-key K --public-key P

Usado pelo workflow `publish.yml` e ensaiado pelo job `packages` do CI com uma chave descartável
(`--ref HEAD`). Não fala com o GitHub: quem baixa e anexa os arquivos é o workflow. Em `DIR`:

- `published/`: os `.skapp` que a release da tag já tem; são conferidos e indexados, nunca remontados;
- `previous/skeleton-index.json`: o índice anterior, cujas entradas continuam no novo;
- `upload/`: só os pacotes montados agora, que faltam na release;
- `index/`: o índice assinado e a chave pública.

`publish` cobre toda app `med_*` com `manifest.json`: uma app nova entra sozinha. `renew` só assina o
índice anterior de novo, com outra validade. Precisa do núcleo instalado e das ferramentas de `tools/`.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER = "katua-tech"
PUBLIC_KEY = f"{PUBLISHER}.pub.pem"
INDEX = "skeleton-index.json"
VALID_DAYS = 120
TAG = re.compile(r"^v(?P<version>\d+\.\d+\.\d+(?:-(?P<channel>alpha|beta|rc)\.\d+)?)$")


class PublishError(Exception):
    pass


def parse_tag(tag: str) -> tuple[str, str]:
    """A versão e o canal da tag: `v0.4.0` é `stable`; `v0.4.0-beta.1` é `beta`."""
    match = TAG.match(tag)
    if match is None:
        raise PublishError(f"{tag}: não é uma tag de versão (vX.Y.Z ou vX.Y.Z-canal.N)")
    return match["version"], match["channel"] or "stable"


def app_manifests(root: Path = ROOT) -> dict[str, dict]:
    """O manifesto de cada app daqui, por pacote. A app de referência dos testes não é publicada."""
    manifests = {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(root.glob("med_*/manifest.json"))
    }
    if not manifests:
        raise PublishError("nenhuma app med_* com manifest.json")
    return manifests


def check_versions(manifests: dict[str, dict], version: str) -> None:
    for package, manifest in manifests.items():
        found = (manifest["package_name"], manifest["version"], manifest["publisher"])
        if found != (package, version, PUBLISHER):
            raise PublishError(f"{package}: o manifesto diz {found}, e a tag pede {(package, version, PUBLISHER)}")


def check_package(inspected: dict, manifest: dict) -> None:
    """O pacote é o da app e da versão esperadas, assinado pelo publicador."""
    fields = ("app_id", "version", "publisher", "package_name")
    found = [inspected["manifest"][field] for field in fields]
    if inspected["trusted"] is not True or found != [manifest[field] for field in fields]:
        raise PublishError(f"pacote inesperado: {found}, confiável: {inspected['trusted']}")


def check_index(index: dict, expected: dict[str, str]) -> list[str]:
    """Todo artefato em `<tag>/<arquivo>`, e cada pacote de `expected` (artefato → digest) no índice."""
    lines, digests = [], {}
    for entry in sorted(index["catalog"]["entries"], key=lambda item: (item["component_id"], item["version"])):
        tag, _, name = entry["artifact"].partition("/")
        if not tag or not name or "/" in name:
            raise PublishError(f"artefato fora de <tag>/<arquivo>: {entry['artifact']}")
        digests[entry["artifact"]] = entry["digest"]
        lines.append(f"{entry['component_id']} {entry['version']} {entry['artifact']} {entry['digest']}")
    for artifact, digest in expected.items():
        if digests.get(artifact) != digest:
            raise PublishError(f"{artifact}: ausente do índice ou com outro digest")
    return lines


def _run(*command: str) -> str:
    result = subprocess.run([sys.executable, *command], cwd=ROOT, stdout=subprocess.PIPE, text=True, check=False)  # noqa: S603
    if result.returncode:
        print(result.stdout, file=sys.stderr)
        raise PublishError(f"falhou: {' '.join(command[:4])}")
    return result.stdout


def _packages(*command: str) -> str:
    return _run("-m", "skeleton.system.packages", *command)


def _build(package: str, ref: str, target: Path, private_key: Path) -> None:
    with tempfile.TemporaryDirectory() as directory:
        fetched = _run("tools/app_wheels.py", "fetch", package, "--dest", directory).splitlines()
        wheels = [argument for wheel in fetched for argument in ("--wheel", wheel)]
        arguments = ("--app-root", package, "--git-ref", ref, "--output", str(target))
        _packages("build", *arguments, "--private-key", str(private_key), *wheels)


def publish(command: str, tag: str, ref: str, work: Path, private_key: Path, public_key: Path) -> None:
    version, channel = parse_tag(tag)
    published, upload, output = work / "published", work / "upload", work / "index"
    for directory in (upload, output):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
    shutil.copyfile(public_key, output / PUBLIC_KEY)
    trust = work / "trust.json"
    trust.write_text(json.dumps({PUBLISHER: f"{output.name}/{PUBLIC_KEY}"}), encoding="utf-8")

    artifacts, expected = [], {}
    if command == "publish":
        manifests = app_manifests()
        check_versions(manifests, version)
        for package, manifest in manifests.items():
            name = f"{package}-{version}.skapp"
            artifact = published / name
            if artifact.is_file():
                print(f"{name}: já publicado, não é montado de novo", flush=True)
            else:
                artifact = upload / name
                _build(package, ref, artifact, private_key)
                print(f"{name}: montado", flush=True)
            _run("tools/check_package.py", str(artifact), package)
            _packages("validate", "--trust-store", str(trust), str(artifact))
            inspected = json.loads(_packages("inspect", "--trust-store", str(trust), str(artifact)))
            check_package(inspected, manifest)
            artifacts.append(str(artifact))
            expected[f"{tag}/{name}"] = inspected["digest"]

    previous = work / "previous" / INDEX
    if command == "renew" and not previous.is_file():
        raise PublishError(f"nenhum {INDEX} anterior para renovar")
    now = datetime.now(UTC)
    index = output / INDEX
    _packages(
        "index",
        *("--output", str(index), "--private-key", str(private_key), "--trust-store", str(trust)),
        *("--publisher", PUBLISHER, "--channel", channel, "--artifact-base", tag),
        *("--expires-at", (now + timedelta(days=VALID_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")),
        *("--generation", str(int(now.timestamp()))),
        *(("--previous", str(previous)) if previous.is_file() else ()),
        *artifacts,
    )
    _packages("validate-index", "--trust-store", str(trust), str(index))
    for line in check_index(json.loads(index.read_text(encoding="utf-8")), expected):
        print(line)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("publish", "renew"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--ref", help="o commit de onde os pacotes são montados (padrão: a tag)")
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--private-key", required=True, type=Path)
    parser.add_argument("--public-key", required=True, type=Path)
    options = parser.parse_args(argv)
    try:
        publish(
            options.command,
            options.tag,
            options.ref or options.tag,
            options.work.resolve(),
            options.private_key.resolve(),
            options.public_key.resolve(),
        )
    except PublishError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
