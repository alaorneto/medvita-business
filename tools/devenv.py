"""Imprime as variáveis de ambiente de desenvolvimento do Medvita Business.

    eval "$(python tools/devenv.py)"                        # bash, zsh
    python tools/devenv.py --powershell | Invoke-Expression  # PowerShell
    python tools/devenv.py --dotenv >> "$GITHUB_ENV"         # CI (NOME=valor, avisos no stderr)

As apps entram por SKELETON_DEV_APPS, na ordem em que o Django as carrega: primeiro as quatro do
Medvita Core, do checkout fixado em MEDVITA_CORE_REF (por padrão em var/medvita-core, ou onde
MEDVITA_CORE_PATH disser); depois as apps daqui (diretórios med_* com manifest.json), uma
dependência antes de quem depende dela; por fim a app de referência dos testes. As first-party do
núcleo de que as apps do Core dependem entram por SKELETON_BUNDLED_APPS. Os caminhos são absolutos.

O script nunca imprime senha: TEST_DATABASE_URL e TEST_MIGRATION_DATABASE_URL vêm do ambiente ou
do .env da raiz (ignorado pelo Git). Se o checkout do Medvita Core falta ou está em outra tag, ele
diz como trazê-lo, num comentário.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_APPS = ("med_patients", "med_scheduling", "med_records", "med_finance")
REFERENCE_APP = "tests/apps/med_business_example"
BUNDLED = ("calendar", "ledger")
CORE_REPOSITORY = "https://github.com/alaorneto/medvita-core"


def pinned_core_ref() -> str:
    """MEDVITA_CORE_REF do CI: a tag do Medvita Core contra a qual as apps daqui são escritas."""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    match = re.search(r"^  MEDVITA_CORE_REF: (v\d+\.\d+\.\d+)$", text, re.MULTILINE)
    if match is None:
        raise SystemExit("MEDVITA_CORE_REF não encontrado em .github/workflows/ci.yml")
    return match.group(1)


def core_path() -> Path:
    return Path(os.environ.get("MEDVITA_CORE_PATH") or ROOT / "var" / "medvita-core").resolve()


def business_apps(root: Path = ROOT) -> list[str]:
    """Os diretórios med_* com manifest.json, uma dependência antes de quem depende dela."""
    manifests = {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(root.glob("med_*/manifest.json"))
    }
    by_id = {manifest["app_id"]: name for name, manifest in manifests.items()}
    ordered: list[str] = []

    def visit(name: str, trail: tuple[str, ...]) -> None:
        if name in ordered:
            return
        if name in trail:
            raise SystemExit(f"Dependência circular entre apps: {' -> '.join((*trail, name))}")
        for app_id in sorted(manifests[name].get("dependencies", {})):
            if app_id in by_id:
                visit(by_id[app_id], (*trail, name))
        ordered.append(name)

    for name in manifests:
        visit(name, ())
    return ordered


def variables() -> dict[str, str]:
    core = core_path()
    paths = [core / app for app in CORE_APPS] + [ROOT / app for app in business_apps()] + [ROOT / REFERENCE_APP]
    return {
        "DJANGO_SETTINGS_MODULE": "skeleton.testing.host.settings",
        "SKELETON_DEV_APPS": ",".join(path.as_posix() for path in paths),
        "SKELETON_BUNDLED_APPS": ",".join(BUNDLED),
        "SKELETON_TEST_ALLOW_SCHEMA_RESET": "1",
    }


def core_warning() -> str | None:
    """Um aviso quando o checkout do Medvita Core falta ou não está na tag fixada; None se está certo."""
    ref = pinned_core_ref()
    core = core_path()
    clone = f"git clone --depth 1 --branch {ref} {CORE_REPOSITORY} {core.as_posix()}"
    if not (core / "med_patients" / "manifest.json").is_file():
        return f"# falta o Medvita Core {ref}: {clone}"
    result = subprocess.run(
        ["git", "-C", str(core), "describe", "--tags", "--exact-match"],
        capture_output=True,
        text=True,
        check=False,
    )
    found = result.stdout.strip()
    if found != ref:
        return f"# o Medvita Core em {core.as_posix()} está em {found or 'outra revisão'}, não em {ref}: apague-o e rode {clone}"
    return None


def render(values: dict[str, str], *, powershell: bool = False, dotenv: bool = False) -> str:
    if dotenv:
        warning = core_warning()
        if warning:
            print(warning, file=sys.stderr)
        return "\n".join(f"{name}={value}" for name, value in values.items())

    def quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'" if powershell else "'" + value.replace("'", "'\\''") + "'"

    lines = [
        f"$env:{name} = {quote(value)}" if powershell else f"export {name}={quote(value)}"
        for name, value in values.items()
    ]
    warning = core_warning()
    if warning:
        lines.append(warning)
    missing = [name for name in ("TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL") if not os.environ.get(name)]
    if missing and not (ROOT / ".env").is_file():
        lines.append(f"# defina {' e '.join(missing)} (veja docs/development.md)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--powershell", action="store_true", help="formato $env: do PowerShell")
    output.add_argument("--dotenv", action="store_true", help="NOME=valor, para o $GITHUB_ENV do CI")
    arguments = parser.parse_args(argv)
    print(render(variables(), powershell=arguments.powershell, dotenv=arguments.dotenv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
