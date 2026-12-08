"""Confere o conteúdo de um .skapp: só arquivos do próprio pacote, sem os de desenvolvimento.

    python tools/check_package.py dist/io.medvita.nfse-0.1.0.skapp med_nfse

Usado pelo CI depois de `packages build --git-ref HEAD` com uma chave descartável. Lê o inventário
do manifesto embutido (`files`) e falha se algum caminho for de desenvolvimento (AGENTS.md,
.gitattributes, conftest.py...), do repositório (tools/, .github/, suite.json) ou de outra app
daqui, ou se o pacote não tiver LICENSE.
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path, PurePosixPath

DEVELOPMENT = {"AGENTS.md", ".gitattributes", ".gitignore", "conftest.py", "pyproject.toml"}
REPOSITORY_FILES = {"suite.json"}
REPOSITORY_DIRECTORIES = {"tools", ".github", ".claude", "var"}
ROOT = Path(__file__).resolve().parents[1]


def repository_apps(root: Path = ROOT) -> set[str]:
    """Os pacotes daqui: os diretórios med_* com manifest.json e a app de referência dos testes."""
    apps = {path.parent.name for path in root.glob("med_*/manifest.json")}
    return apps | {path.parent.name for path in root.glob("tests/apps/*/manifest.json")}


def problems(paths: list[str], package: str, apps: set[str]) -> list[str]:
    found = []
    for path in paths:
        parts = PurePosixPath(path).parts
        if PurePosixPath(path).name in DEVELOPMENT:
            found.append(f"development file in the package: {path}")
        if PurePosixPath(path).name in REPOSITORY_FILES:
            found.append(f"repository file in the package: {path}")
        if any(part in apps and part != package for part in parts):
            found.append(f"file of another app in the package: {path}")
        if parts and parts[0] in REPOSITORY_DIRECTORIES:
            found.append(f"repository file in the package: {path}")
    if "LICENSE" not in {PurePosixPath(path).name for path in paths}:
        found.append("the package has no LICENSE")
    return found


def main(argv: list[str]) -> int:
    archive_path, package = argv
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    paths = [item["path"] for item in manifest["files"]]
    found = problems(paths, package, repository_apps())
    for line in found:
        print(line, file=sys.stderr)
    print(f"{package}: {len(paths)} files, {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
