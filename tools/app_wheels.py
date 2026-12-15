"""Os wheels que uma app daqui leva no pacote (`python_dependencies` do manifest.json).

    python tools/app_wheels.py fetch med_signature --dest /tmp/wheels
    python tools/app_wheels.py pin med_signature /tmp/wheels/*.whl

`fetch` baixa do PyPI cada wheel que o manifesto declara, pelo nome exato do arquivo, e confere o
SHA-256 contra o do PyPI e o do manifesto; imprime o caminho de cada um, um por linha, para o
`packages build --wheel` e para o `pip install` do CI. Um arquivo que já está no destino com o hash
certo não é baixado de novo; com outro hash, reprova.

`pin` grava no manifesto, a partir dos wheels dados, a lista `python_dependencies` (nome, versão,
arquivo e SHA-256) e as entradas `wheels/` de `files` que o núcleo exige no manifesto de origem.
O resto do manifesto fica como está. Só wheels puros (`py3-none-any`) são aceitos: o pacote instala
em qualquer alvo, e o que é nativo vem do núcleo.

Os wheels nunca entram no repositório. Só biblioteca padrão: roda antes de o núcleo estar instalado.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPI = "https://pypi.org/pypi/{name}/{version}/json"
# nome-versão(-build)?-python-abi-plataforma.whl (PEP 427), só o caso puro.
PURE = re.compile(r"^(?P<name>[A-Za-z0-9_.]+)-(?P<version>[A-Za-z0-9_.!+]+)-(py3|py2\.py3)-none-any\.whl$")
ATTEMPTS = 4


class WheelError(Exception):
    pass


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def manifest_path(app: str) -> Path:
    """O manifest.json da raiz da app (`med_signature`, `med_signature/` ou `tests/apps/<pacote>`)."""
    path = (ROOT / app / "manifest.json").resolve()
    if not path.is_file() or not path.is_relative_to(ROOT):
        raise WheelError(f"{app}: não é uma app daqui com manifest.json")
    return path


def declared(app: str) -> list[dict]:
    return json.loads(manifest_path(app).read_text(encoding="utf-8"))["python_dependencies"]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get(url: str) -> bytes:
    for attempt in range(ATTEMPTS):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 (só https do PyPI)
                return response.read()
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == ATTEMPTS - 1:
                raise WheelError(f"falha ao baixar {url}: {error}") from None
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def fetch(app: str, destination: Path) -> list[Path]:
    destination.mkdir(parents=True, exist_ok=True)
    paths = []
    for dependency in declared(app):
        filename = dependency["wheel"].removeprefix("wheels/")
        target = destination / filename
        if target.is_file():
            if sha256(target.read_bytes()) != dependency["sha256"]:
                raise WheelError(f"{filename}: o arquivo no destino tem outro SHA-256")
            paths.append(target)
            continue
        release = json.loads(_get(PYPI.format(name=dependency["name"], version=dependency["version"])))
        entry = next((item for item in release["urls"] if item["filename"] == filename), None)
        if entry is None:
            raise WheelError(f"{filename}: o PyPI não publica esse arquivo")
        if entry["digests"]["sha256"] != dependency["sha256"]:
            raise WheelError(f"{filename}: o SHA-256 do PyPI difere do manifesto")
        if not entry["url"].startswith("https://files.pythonhosted.org/"):
            raise WheelError(f"{filename}: endereço fora do PyPI")
        data = _get(entry["url"])
        if sha256(data) != dependency["sha256"]:
            raise WheelError(f"{filename}: o arquivo baixado tem outro SHA-256")
        target.write_bytes(data)
        paths.append(target)
    return paths


def pin(app: str, wheels: list[Path]) -> dict:
    path = manifest_path(app)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    dependencies, files, names = [], [], set()
    for wheel in sorted(wheels, key=lambda item: canonical(item.name.split("-")[0])):
        match = PURE.match(wheel.name)
        if match is None:
            raise WheelError(f"{wheel.name}: só wheels puros (py3-none-any) entram no pacote")
        name = canonical(match["name"])
        if name in names:
            raise WheelError(f"{wheel.name}: a distribuição aparece mais de uma vez")
        names.add(name)
        data = wheel.read_bytes()
        digest = sha256(data)
        dependencies.append(
            {"name": name, "sha256": digest, "version": match["version"], "wheel": f"wheels/{wheel.name}"}
        )
        files.append({"path": f"wheels/{wheel.name}", "role": "wheel", "sha256": digest, "size": len(data)})
    manifest["python_dependencies"] = dependencies
    manifest["files"] = [item for item in manifest["files"] if not item["path"].startswith("wheels/")] + files
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return manifest


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_command = commands.add_parser("fetch", help="baixa e confere os wheels declarados")
    fetch_command.add_argument("app")
    fetch_command.add_argument("--dest", required=True, type=Path)
    pin_command = commands.add_parser("pin", help="grava os wheels dados no manifesto")
    pin_command.add_argument("app")
    pin_command.add_argument("wheels", nargs="+", type=Path)
    options = parser.parse_args(argv)
    try:
        if options.command == "fetch":
            for wheel in fetch(options.app, options.dest):
                print(wheel)
        else:
            manifest = pin(options.app, options.wheels)
            print(f"{options.app}: {len(manifest['python_dependencies'])} wheel(s)")
    except WheelError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
