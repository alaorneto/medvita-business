"""Build ``med_prescription/refdata/medicamentos_anvisa.csv`` from the Anvisa open data (#102, #100). Development only.

Anvisa publishes, in https://dados.anvisa.gov.br/dados/, the registered medicines
(``DADOS_ABERTOS_MEDICAMENTOS.csv``, monthly) and the restrictions of each presentation
(``TA_RESTRICAO_MEDICAMENTO.csv``, daily), both separated by ``;`` in Windows-1252. This script keeps
one row per product and active ingredient with an active registration (``SITUACAO_REGISTRO=Ativo``),
adds the pharmaceutical forms and the restrictions of the presentations with the same product name,
and writes the UTF-8 file ``load_medications`` reads (``med_prescription/docs/adr.md``).

    py -3 -I tools/refdata_medications.py <DADOS_ABERTOS_MEDICAMENTOS.csv> <TA_RESTRICAO_MEDICAMENTO.csv>

Run it with ``-I`` and outside the folder of the download: the files are data, never code. It prints
how many products matched a presentation, the number ``med_prescription/refdata/README.md`` records.
"""

from __future__ import annotations

import csv
import html
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "med_prescription" / "refdata" / "medicamentos_anvisa.csv"
COLUMNS = (
    "product",
    "active_ingredient",
    "registration",
    "category",
    "therapeutic_class",
    "forms",
    "restriction",
    "hospital_only",
)
# The regulatory categories as Anvisa spells them, folded (the file mixes cases and broken accents).
CATEGORIES = {
    "SIMILAR": "Similar",
    "GENERICO": "Genérico",
    "NOVO": "Novo",
    "BAIXO RISCO": "Baixo risco",
    "ESPECIFICO": "Específico",
    "FITOTERAPICO": "Fitoterápico",
    "DINAMIZADO": "Dinamizado",
    "BIOLOGICO": "Biológico",
    "RADIOFARMACO": "Radiofármaco",
    "PRODUTO DE TERAPIA AVANCADA": "Produto de terapia avançada",
}
# The restrictions of prescription as Anvisa writes them, folded, and how the catalog shows them.
RESTRICTIONS = {
    "VENDA SOB PRESCRICAO MEDICA": "Venda sob prescrição médica",
    "VENDA SEM PRESCRICAO MEDICA": "Venda sem prescrição médica",
    "VENDA SOB PRESCRICAO MEDICA SUJEITA A RETENCAO DE RECEITA": "Venda sob prescrição médica, com retenção da receita",
    'VENDA SOB PRESCRICAO MEDICA SUJEITA A NOTIFICACAO DE RECEITA "A"': "Venda sob notificação de receita A",
    'VENDA SOB PRESCRICAO MEDICA SUJEITA A NOTIFICACAO DE RECEITA "B"': "Venda sob notificação de receita B",
    "RESTRITO A HOSPITAIS": "Restrito a hospitais",
    "USO PROFISSIONAL/EMPRESA ESPECIALIZADA": "Uso profissional",
}
MAX_FORMS = 8
LIMITS = {"product": 200, "active_ingredient": 600, "therapeutic_class": 200, "forms": 600, "restriction": 300}


def fold(text: str) -> str:
    """Upper case, without accents and repeated spaces: the key that joins the two files."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return " ".join(plain.upper().split())


def clean(text: str) -> str:
    """One line, without HTML entities (``&#193;`` in some names) nor undecodable characters."""
    return " ".join(html.unescape(text or "").replace("\ufffd", "").split())


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="cp1252", newline="", errors="replace") as handle:
        return list(csv.DictReader(handle, delimiter=";"))


def medication_rows(registered: Path, restricted: Path) -> tuple[list[tuple[str, ...]], int]:
    """The rows of the target file, sorted by product, and how many products matched a presentation."""
    presentations: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in _rows(restricted):
        presentations[fold(row.get("NO_PRODUTO", ""))].append(row)
    products: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in _rows(registered):
        if clean(row.get("SITUACAO_REGISTRO", "")).lower() != "ativo":
            continue
        product = clean(row.get("NOME_PRODUTO", ""))
        if not product:
            continue
        products[(fold(product), fold(row.get("PRINCIPIO_ATIVO", "")))].append(row)
    out = []
    matched = 0
    for (name_key, _), rows in products.items():
        first = min(rows, key=lambda item: clean(item.get("NUMERO_REGISTRO_PRODUTO", "")))
        categories = Counter(CATEGORIES.get(fold(item.get("CATEGORIA_REGULATORIA", "")), "") for item in rows)
        category = next((value for value, _ in categories.most_common() if value), "")
        classes = Counter(clean(item.get("CLASSE_TERAPEUTICA", "")) for item in rows)
        therapeutic = next((value for value, _ in classes.most_common() if value), "")
        found = presentations.get(name_key, [])
        if found:
            matched += 1
        forms = list(dict.fromkeys(clean(item.get("DS_FORMA_FISICA", "")).capitalize() for item in found))
        restrictions = list(
            dict.fromkeys(RESTRICTIONS.get(fold(item.get("DS_RESTRICAO_PRESCRICAO", "")), "") for item in found)
        )
        hospital = bool(found) and all(fold(item.get("ST_RESTRITO_HOSPITAL", "")) == "SIM" for item in found)
        values = {
            "product": clean(first["NOME_PRODUTO"]),
            "active_ingredient": clean(first.get("PRINCIPIO_ATIVO", "")),
            "registration": clean(first.get("NUMERO_REGISTRO_PRODUTO", "")),
            "category": category,
            "therapeutic_class": therapeutic,
            "forms": " | ".join(form for form in forms if form)[: LIMITS["forms"]],
            "restriction": " | ".join(item for item in restrictions if item),
            "hospital_only": "1" if hospital else "0",
        }
        for column, size in LIMITS.items():
            values[column] = values[column][:size]
        values["forms"] = " | ".join(values["forms"].split(" | ")[:MAX_FORMS])
        out.append(tuple(values[column] for column in COLUMNS))
    out.sort(key=lambda row: (fold(row[0]), fold(row[1])))
    return out, matched


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    rows, matched = medication_rows(Path(argv[1]), Path(argv[2]))
    if len(rows) < 5000:
        print(f"Only {len(rows)} products: are they the right files?")
        return 1
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with TARGET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(f"{len(rows)} products written to {TARGET.relative_to(ROOT)}; {matched} with a presentation.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
