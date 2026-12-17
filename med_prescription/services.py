"""Pure rules of the Prescription app: the search key, the items and the text of the issued document.

Nothing here reads the database; ``service_api`` calls these with what it read.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from django.utils.translation import gettext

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
    lines = [gettext("Paciente: {{patient_name}}")]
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
    return "\n".join(lines) + "\n"
