"""Build ``med_prescription/refdata/controlados_rdc_1036_2026.csv`` from the text of the RDC (#101). Development only.

Anvisa publishes each update of Annex I of Portaria SVS/MS 344/1998 as an RDC whose annex lists the
substances of every list; the current one is RDC 1.036/2026 (update 101), in the Anvisa legislation
site (anvisalegis.datalegis.net) as HTML in ISO-8859-1. This script reads that page, saved to disk,
keeps the substances of the lists a prescription meets (A1 to C5, E and F), and writes the UTF-8
file ``load_controlled_substances`` reads (``med_prescription/docs/adr.md``). D1 and D2 are
precursors and chemicals: they never decide the prescription and stay out.

    py -3 -I tools/refdata_controlled.py <rdc.html>

Run it with ``-I`` and outside the folder of the download: the page is data, never code.

The list gives each substance its default document (``DEFAULT_RULES``). The adendos that change it
for named substances are in ``OVERRIDES``, transcribed from the adendos of the same RDC with their
number; the script stops when an override names a substance the list no longer has, so a new RDC is
read again by a person before the file changes.
"""

from __future__ import annotations

import csv
import html
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "med_prescription" / "refdata" / "controlados_rdc_1036_2026.csv"
COLUMNS = ("substance", "list", "rule", "names", "note")
LISTS = ("A1", "A2", "A3", "B1", "B2", "C1", "C2", "C3", "C5", "E", "F1", "F2", "F3", "F4")
# The document each list asks for (Portaria 344/1998, arts. 41 to 61, and the headings of the lists).
DEFAULT_RULES = {
    "A1": "notification",
    "A2": "notification",
    "A3": "notification",
    "B1": "notification",
    "B2": "notification",
    "C1": "special",
    "C2": "notification",
    "C3": "notification",
    "C5": "special",
    "E": "proscribed",
    "F1": "proscribed",
    "F2": "proscribed",
    "F3": "proscribed",
    "F4": "proscribed",
}
LIMIT_A1 = "Lista A1, adendo {n}: {what} vai em Receita de Controle Especial; fora disso, Notificação de Receita A."
LIMIT_A2 = (
    "Lista A2, adendo {n}: até {limit} por unidade posológica vai em Receita de Controle Especial; "
    "acima, Notificação de Receita A."
)
# (list, folded substance) -> (rule, note), from the adendos of RDC 1.036/2026.
OVERRIDES = {
    ("A1", "difenoxilato"): (
        "limit",
        LIMIT_A1.format(n=2, what="até 2,5 mg por unidade posológica, com atropina"),
    ),
    ("A1", "opio"): ("limit", LIMIT_A1.format(n=3, what="até 5 mg de morfina anidra por mL")),
    ("A1", "oxicodona"): (
        "limit",
        LIMIT_A1.format(n=5, what="comprimido de liberação controlada de até 40 mg"),
    ),
    ("A1", "buprenorfina"): ("limit", LIMIT_A1.format(n=8, what="adesivo transdérmico de matriz")),
    ("A2", "acetildiidrocodeina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "codeina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "diidrocodeina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "etilmorfina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "folcodina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "nicodicodina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "norcodeina"): ("limit", LIMIT_A2.format(n=2, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "tramadol"): ("limit", LIMIT_A2.format(n=3, limit="100 mg")),
    ("A2", "dextropropoxifeno"): ("limit", LIMIT_A2.format(n=4, limit="100 mg (e 2,5% nas formas indivisíveis)")),
    ("A2", "nalbufina"): ("limit", LIMIT_A2.format(n=5, limit="10 mg de cloridrato de nalbufina")),
    ("A2", "propiram"): ("limit", LIMIT_A2.format(n=6, limit="100 mg, com igual quantidade de metilcelulose")),
    ("B1", "fenobarbital"): ("special", "Lista B1, adendo 2: Receita de Controle Especial."),
    ("B1", "metilfenobarbital"): ("special", "Lista B1, adendo 2: Receita de Controle Especial."),
    ("B1", "barbital"): ("special", "Lista B1, adendo 2: Receita de Controle Especial."),
    ("B1", "barbexaclona"): ("special", "Lista B1, adendo 2: Receita de Controle Especial."),
    ("B1", "perampanel"): ("special", "Lista B1, adendo 9: Receita de Controle Especial."),
    ("B1", "carisoprodol"): ("common", "Lista B1, adendo 16: venda sob prescrição sem retenção de receita."),
    ("B1", "cetamina"): (
        "notification",
        "Lista B1, adendo 14: dispensação e uso só em estabelecimentos de saúde.",
    ),
    ("B1", "escetamina"): (
        "notification",
        "Lista B1, adendos 14 e 15: dispensação e uso só em estabelecimentos de saúde.",
    ),
    ("C1", "loperamida"): ("common", "Lista C1, adendo 2: venda sob prescrição médica sem retenção de receita."),
    ("C1", "misoprostol"): ("special", "Lista C1, adendo 4: compra e uso só em hospital cadastrado."),
    ("C1", "tetracaina"): (
        "special",
        "Lista C1, adendo 5: a retenção da receita depende da via (oftálmica retém; "
        "otorrinolaringológica e odontológica tópica, não).",
    ),
    ("C1", "canabidiol"): ("special", "Lista C1, adendo 13: canabidiol obtido sinteticamente."),
    ("E", "cannabis sativa l."): (
        "limit",
        "Lista E, adendos 13 e 16, e Lista A3, adendos 10 e 12: produto de Cannabis com até 0,2% de THC "
        "vai em Receita de Controle Especial; acima, Notificação de Receita A.",
    ),
}
# The rows whose list moves with the override: Cannabis sativa leaves the proscribed list for A3.
MOVED = {("E", "cannabis sativa l."): "A3"}
HEADING = re.compile(r"^LISTA(?: - | )(A1|A2|A3|B1|B2|C1|C2|C3|C5|D1|D2|E|F|F1|F2|F3|F4)\b")
ENTRY = re.compile(r"^(\d+)\.\s*(.*)$")
MAX_NAME = 120
MAX_ALIAS = 40


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return " ".join("".join(char for char in decomposed if not unicodedata.combining(char)).casefold().split())


def page_lines(path: Path) -> list[str]:
    raw = path.read_bytes().decode("latin-1")
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</td>|</tr>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    lines = (re.sub(r"\s+", " ", line).strip() for line in text.splitlines())
    return [line for line in lines if line]


def entries(lines: list[str]) -> list[tuple[str, str, list[str]]]:
    """(list, name, aliases) of every numbered substance of the annex, in the order of the text."""
    found: list[tuple[str, str, list[str]]] = []
    current = ""
    open_list = False
    index = 0
    while index < len(lines):
        line = lines[index]
        heading = HEADING.match(line)
        if heading:
            current, open_list = heading.group(1), heading.group(1) in LISTS
            index += 1
            continue
        if line.startswith("ADENDO") or line.startswith("b) CLASSES"):
            open_list = False
        entry = ENTRY.match(line) if open_list else None
        if entry is None:
            index += 1
            continue
        name = entry.group(2)
        if not name and index + 1 < len(lines):
            index += 1
            name = lines[index]
        aliases: list[str] = []
        if index + 2 < len(lines) and lines[index + 1] == "ou":
            aliases = [alias.strip() for alias in lines[index + 2].split(";")]
            index += 2
        found.append((current, name, aliases))
        index += 1
    return found


def names_of(name: str, aliases: list[str]) -> tuple[str, list[str]]:
    """The substance as the list writes it, and the other names a prescription may use."""
    others = list(aliases)
    main = name
    if " ou " in main:
        main, *rest = main.split(" ou ")
        others.extend(rest)
    inner = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", main)
    if inner and not re.search(r"\d", inner.group(2)) and len(inner.group(2)) <= MAX_ALIAS:
        main = inner.group(1)
        others.append(inner.group(2))
    main = main.strip()
    if main.isupper():
        main = main.capitalize()
    clean = []
    for other in others:
        other = other.strip()
        if other and len(other) <= MAX_ALIAS and fold(other) != fold(main) and fold(other) not in map(fold, clean):
            clean.append(other)
    return main, clean


def build(path: Path) -> list[dict[str, str]]:
    rows: dict[tuple[str, str], dict[str, str]] = {}
    used: set[tuple[str, str]] = set()
    for code, name, aliases in entries(page_lines(path)):
        substance, others = names_of(name, aliases)
        if not substance or len(substance) > MAX_NAME:
            continue
        if code == "E" and len(substance.split()) > 2:
            # A plant of list E is written with its botanist ("Cannabis sativa L."); a prescription is not.
            others.insert(0, " ".join(substance.split()[:2]))
        key = (code, fold(substance))
        rule, note = OVERRIDES.get(key, (DEFAULT_RULES[code], ""))
        if key in OVERRIDES:
            used.add(key)
        rows.setdefault(
            key,
            {
                "substance": substance,
                "list": MOVED.get(key, code),
                "rule": rule,
                "names": " | ".join(others),
                "note": note,
            },
        )
    missing = sorted(set(OVERRIDES) - used)
    if missing:
        raise SystemExit(f"overrides without a substance in the lists: {missing}")
    counts = {code: sum(1 for (list_code, _), _row in rows.items() if list_code == code) for code in LISTS}
    if any(counts[code] == 0 for code in LISTS):
        raise SystemExit(f"a list came empty: {counts}")
    print("substances per list:", counts)
    return list(rows.values())


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    rows = build(Path(argv[0]))
    with TARGET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    rules = {rule: sum(1 for row in rows if row["rule"] == rule) for rule in sorted({row["rule"] for row in rows})}
    print(f"{len(rows)} substances written to {TARGET.relative_to(ROOT)}; by rule: {rules}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
