"""Pure rules of the Prescription app: the search key, the items, the controlled lists and the document text.

Nothing here reads the database; ``service_api`` calls these with what it read. The rules of the
controlled prescription (#101) cite Portaria SVS/MS 344/1998 and the adendos of RDC 1.036/2026
(``docs/spec.md``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.utils.translation import gettext, gettext_lazy

MAX_ITEMS = 20
# The item fields and their sizes; ``medication`` and ``dosage`` are required.
ITEM_FIELDS = {
    "medication": 200,
    "presentation": 120,
    "quantity": 60,
    "route": 60,
    "dosage": 500,
}
ROUTES = (
    "oral",
    "sublingual",
    "tópico",
    "oftálmico",
    "otológico",
    "nasal",
    "inalatório",
    "retal",
    "vaginal",
    "intramuscular",
    "intravenoso",
    "subcutâneo",
    "transdérmico",
)


def fold(text: str) -> str:
    """Lower case, without accents and repeated spaces: how the catalog is searched."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return " ".join(plain.lower().split())


def _one_line(value: Any) -> str:
    return " ".join(str(value).split()) if isinstance(value, str) else ""


def clean_items(items: Any) -> tuple[list[dict[str, str]], dict[str, list[str]]]:
    """The items as stored, and the errors by field (``items.<n>.<field>``); a row left blank is dropped."""
    errors: dict[str, list[str]] = {}
    if not isinstance(items, list | tuple) or len(items) > MAX_ITEMS:
        return [], {"items": [gettext("Envie até %(count)s medicamentos.") % {"count": MAX_ITEMS}]}
    cleaned = []
    for item in items:
        if not isinstance(item, dict):
            return [], {"items": [gettext("Cada medicamento é um conjunto de campos.")]}
        row = {field: _one_line(item.get(field, "")) for field in ITEM_FIELDS}
        row["product_ref"] = _one_line(item.get("product_ref", ""))
        if not any(row[field] for field in ITEM_FIELDS):
            continue
        number = len(cleaned) + 1
        for field, size in ITEM_FIELDS.items():
            if len(row[field]) > size:
                errors.setdefault(f"items.{number}.{field}", []).append(
                    gettext("Use até %(size)s caracteres.") % {"size": size}
                )
        if not row["medication"]:
            errors.setdefault(f"items.{number}.medication", []).append(gettext("Informe o medicamento."))
        if not row["dosage"]:
            errors.setdefault(f"items.{number}.dosage", []).append(gettext("Informe a posologia."))
        cleaned.append(row)
    return cleaned, errors


def _use(route: str) -> str:
    if not route:
        return ""
    return (
        route[:1].upper() + route[1:] if fold(route).startswith("uso") else gettext("Uso %(route)s") % {"route": route}
    )


def body(items: list[dict[str, str]]) -> str:
    """The text of the clinical document: the patient, then the items grouped by route, numbered."""
    return "\n".join([gettext("Paciente: {{patient_name}}"), *_items_text(items)]) + "\n"


# ------------------------------------------------------------------------- controlled lists (#101)

# The rules of the substances, from the lightest to the strictest prescription.
RULES = ("common", "special", "limit", "notification", "proscribed")
# Lists C2 and C5, adendo 2 of each: a medicine for topical use goes without retained prescription.
TOPICAL_EXEMPT_LISTS = frozenset({"C2", "C5"})
TOPICAL_NOTE = "Listas C2 e C5, adendo 2: uso tópico vai em receita comum, sem retenção."
# Portaria 344/1998, art. 57: at most three substances of list C1 in one prescription, unless the
# prescriber justifies it with the CID or the diagnosis (art. 60).
MAX_C1 = 3
MAX_JUSTIFICATION = 500
# The rendered document of the Prontuário takes up to 20,000 characters.
MAX_BODY = 20_000
_QUANTITY = re.compile(r"\d.*\(\s*[^\d()\s][^()]*\)")


@dataclass(frozen=True)
class Substance:
    """A substance of the lists as the service reads it: ``names`` folded, the first one the substance."""

    substance: str
    list_code: str
    rule: str
    names: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class Match:
    """A substance an item names, and the rule it takes in that item (the topical exemption applied)."""

    substance: str
    list_code: str
    rule: str
    note: str


def _pattern(name: str) -> re.Pattern[str] | None:
    words = name.split()
    if not words:
        return None
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)")


def compile_substances(substances: Iterable[Substance]) -> list[tuple[re.Pattern[str], Substance]]:
    """The whole-word patterns of every name of every substance, for ``matches``."""
    compiled = []
    for substance in substances:
        for name in substance.names:
            pattern = _pattern(name)
            if pattern is not None:
                compiled.append((pattern, substance))
    return compiled


def topical(route: str) -> bool:
    """Whether the route of an item is for use on the skin or mucosa, as adendo 2 of lists C2 and C5 says."""
    folded = fold(route)
    return folded.startswith(("topic", "uso topic", "cutane", "dermat", "uso dermat"))


def matches(text: str, route: str, compiled: list[tuple[re.Pattern[str], Substance]]) -> tuple[Match, ...]:
    """The substances ``text`` names, as whole words without accents and case, each once, strictest first."""
    folded = fold(text)
    found: dict[tuple[str, str], Match] = {}
    for pattern, substance in compiled:
        key = (substance.list_code, substance.substance)
        if key in found or not pattern.search(folded):
            continue
        rule, note = substance.rule, substance.note
        if substance.list_code in TOPICAL_EXEMPT_LISTS and topical(route):
            rule, note = "common", TOPICAL_NOTE
        found[key] = Match(substance.substance, substance.list_code, rule, note)
    return tuple(sorted(found.values(), key=lambda match: (-RULES.index(match.rule), match.list_code)))


# The patient's link to the PDF (#104): as long as the validity of the special prescription (art. 52, §1º).
LINK_DAYS = 30
# The channel the link went by (#183), as the sentence "Enviado por ..." names it.
CHANNELS = {
    "email": gettext_lazy("e-mail"),
    "whatsapp": gettext_lazy("WhatsApp"),
    "phone": gettext_lazy("telefone"),
}


def share_text(first_name: str, url: str, until: str) -> str:
    """The notice with the patient's link (#104, #183): no medicine, no diagnosis, only the link and its validity.

    Medvita Core sends it by the patient's preferred channel; on WhatsApp its lines become one.
    """
    greeting = gettext("Olá, %(name)s.") % {"name": first_name} if first_name else gettext("Olá.")
    return "\n\n".join(
        (
            greeting,
            gettext("A sua receita está disponível neste link até %(until)s:") % {"until": until},
            url,
            gettext(
                "O link é seu: não o encaminhe. Na farmácia, apresente o PDF; a assinatura digital é conferida pela "
                "página de verificação impressa nele."
            ),
        )
    )


def cites(text: str, name: str) -> bool:
    """Whether ``text`` names ``name`` as whole words, without accents and case."""
    pattern = _pattern(fold(name))
    return pattern is not None and pattern.search(fold(text)) is not None


def duplicates(item_text: str, item_medication: str, in_use: str) -> bool:
    """Whether a medicine in use and an item are the same medicine (#103), informative only.

    Either names the other as whole words: "Losartana potássica 50 mg" and "Losartana" are the same;
    "Losartana" and "Losartanato" are not. ``item_text`` is the item's medicine and the active
    ingredient of its catalog product; ``item_medication`` the medicine as written.
    """
    if not in_use.strip() or not item_medication.strip():
        return False
    return cites(item_text, in_use) or cites(in_use, item_medication)


def strictest(rules: Iterable[str]) -> str:
    """The strictest of ``rules``; ``common`` when none."""
    return max(rules, key=RULES.index, default="common")


def required_kind(rules: Iterable[str]) -> str:
    """The kind of prescription the items ask for: ``special`` when any is ``special`` or ``limit``."""
    return "special" if any(rule in ("special", "limit") for rule in rules) else "common"


def c1_substances(controls: Iterable[tuple[Match, ...]]) -> set[str]:
    """The substances of list C1 that keep their control in the items (art. 57 counts them)."""
    return {
        fold(match.substance)
        for found in controls
        for match in found
        if match.list_code == "C1" and match.rule != "common"
    }


def quantity_in_words(quantity: str) -> bool:
    """Whether the quantity is in figures and in words, as "30 (trinta) comprimidos" (art. 52, § 1º)."""
    return bool(_QUANTITY.search(quantity or ""))


def address_lines(info: Any) -> str:
    """The patient's full address on one line, from ``PatientInfo``; empty without street or city."""
    if not getattr(info, "street", "") or not getattr(info, "city", ""):
        return ""
    street = ", ".join(part for part in (info.street, info.number, info.complement) if part)
    place = " - ".join(
        part for part in (info.district, f"{info.city}/{info.state}" if info.state else info.city) if part
    )
    parts = [street, place]
    if info.postal_code:
        parts.append(gettext("CEP %(code)s") % {"code": info.postal_code})
    return " - ".join(parts)


def _items_text(items: list[dict[str, str]]) -> list[str]:
    lines: list[str] = []
    groups: dict[str, list[dict[str, str]]] = {}
    for item in items:
        groups.setdefault(fold(item["route"]), []).append(item)
    number = 0
    for rows in groups.values():
        lines.append("")
        heading = _use(rows[0]["route"])
        if heading:
            lines.extend((heading, ""))
        for item in rows:
            number += 1
            name = ", ".join(part for part in (item["medication"], item["presentation"]) if part)
            if item["quantity"]:
                name = f"{name} — {item['quantity']}"
            lines.append(f"{number}. {name}")
            lines.append(item["dosage"])
    return lines


def special_body(items: list[dict[str, str]], address: str, justification: str = "") -> str:
    """The Receita de Controle Especial in its two copies (Portaria 344/1998, arts. 52 and 55, Annex XVII).

    Each copy carries in its heading the words art. 52 requires, the patient's name and full address,
    the items, the justification of art. 60 when given, the validity of 30 days and the blocks of the
    buyer and the supplier, which the
    pharmacy fills in. The prescriber, the council and the date come from the document of the
    Prontuário.
    """
    blank = "______________________________"
    copy = [
        gettext("Paciente: {{patient_name}}"),
        gettext("Endereço: %(address)s") % {"address": address or blank},
        *_items_text(items),
        *(["", gettext("Justificativa (art. 60): %(text)s") % {"text": justification}] if justification else []),
        "",
        gettext("Validade: 30 dias a partir da emissão (Portaria SVS/MS 344/1998, art. 52, § 1º)."),
        "",
        gettext("Identificação do comprador"),
        gettext("Nome: %(blank)s") % {"blank": blank},
        gettext("Identidade: %(blank)s Órgão emissor: ________") % {"blank": blank},
        gettext("Endereço: %(blank)s") % {"blank": blank},
        gettext("Cidade: %(blank)s UF: ____") % {"blank": blank},
        gettext("Telefone: %(blank)s") % {"blank": blank},
        "",
        gettext("Identificação do fornecedor"),
        gettext("Assinatura do farmacêutico: %(blank)s") % {"blank": blank},
        gettext("Data: ____/____/________"),
    ]
    lines = [gettext("1ª via - Retenção da Farmácia ou Drogaria"), "", *copy, "", "—" * 20, ""]
    lines += [gettext("2ª via - Orientação ao Paciente"), "", *copy]
    return "\n".join(lines) + "\n"
