"""How the patient's answers are read from the public page and checked against a version (#173).

Pure functions over a definition (``definition.py``) and the fields of one page: nothing here reads
the database. The public page shows one section at a time, because the core hands a public link's
handler at most 50 fields of a POST; ``definition.MAX_SECTION_FIELDS`` keeps every section under it.

The fields of a question are named by its key: ``q7`` for one value (a single choice sends the
position of the choice), ``q7__2`` for the third choice of a multiple choice, and
``q7__1__substance`` for a column of the first row of a list. An answer is
kept by question key in plain JSON (texts, whole numbers, ISO dates, lists), so the sealed answer
always has the same digest. A question whose condition is not met has no answer: what was typed
in it before the condition changed is dropped.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils.translation import gettext

from . import definition as spec

SHORT_TEXT = 200
LONG_TEXT = 2000
LIST_TEXT = 120
# The columns of each row of a list type, with how the page labels them.
LIST_COLUMNS = {
    "allergy_list": ("substance", "reaction"),
    "medication_list": ("name", "dose", "frequency"),
}
_DATE_BR = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
# Typed on a numeric keyboard, without the slashes.
_DATE_DIGITS = re.compile(r"^(\d{2})(\d{2})(\d{4})$")
_DATE_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_NUMBER = re.compile(r"^-?\d{1,6}([.,]\d{1,2})?$")

__all__ = [
    "LIST_COLUMNS",
    "answered",
    "missing",
    "parse_date",
    "read_section",
    "shown",
    "visible_sections",
]


def parse_date(text: object) -> dt.date | None:
    """A date typed as dd/mm/aaaa or ddmmaaaa (or the ISO a date input sends); ``None`` when it is not a real date."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    found = _DATE_BR.match(text) or _DATE_DIGITS.match(text)
    if found:
        day, month, year = (int(part) for part in found.groups())
    else:
        found = _DATE_ISO.match(text)
        if not found:
            return None
        year, month, day = (int(part) for part in found.groups())
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def shown(question: Mapping[str, Any], answers: Mapping[str, Any]) -> bool:
    """Whether ``question`` shows, given the answers so far: its condition met, or none."""
    condition = question.get("condition")
    if not condition:
        return True
    given = answers.get(condition.get("question", ""))
    if isinstance(given, list):
        return condition.get("value") in given
    return given == condition.get("value")


def visible_sections(definition: Mapping[str, Any], answers: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The sections with at least one question that shows, in order."""
    return [
        section
        for section in definition.get("sections") or ()
        if any(shown(question, answers) for question in section.get("questions") or ())
    ]


def _blank(value: Any) -> bool:
    return value in (None, "", [])


def _text(raw: str, limit: int, errors: list[str]) -> str:
    text = raw.strip()
    if len(text) > limit:
        errors.append(gettext("Use até %(count)s caracteres.") % {"count": limit})
    return text


def _number(question: Mapping[str, Any], raw: str, errors: list[str]) -> str:
    text = raw.strip().replace(" ", "")
    if not text:
        return ""
    if not _NUMBER.match(text):
        errors.append(gettext("Escreva só o número, com até duas casas depois da vírgula."))
        return text
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        errors.append(gettext("Escreva só o número."))
        return text
    low, high = question.get("min"), question.get("max")
    if low is not None and value < low or high is not None and value > high:
        if low is not None and high is not None:
            errors.append(gettext("Escreva um número de %(low)s a %(high)s.") % {"low": low, "high": high})
        elif low is not None:
            errors.append(gettext("Escreva um número a partir de %(low)s.") % {"low": low})
        else:
            errors.append(gettext("Escreva um número até %(high)s.") % {"high": high})
    # Kept as text with a point ("72,5" is "72.5"): a seal never holds a float.
    return format(value, "f")


def _date(raw: str, errors: list[str]) -> str:
    if not raw.strip():
        return ""
    found = parse_date(raw)
    if found is None:
        errors.append(gettext("Escreva uma data que existe, como 31/12/2026."))
        return raw.strip()
    return found.isoformat()


def _rows(question: Mapping[str, Any], form: Mapping[str, str], errors: list[str]) -> list[dict[str, str]]:
    columns = LIST_COLUMNS[question["type"]]
    rows = []
    for number in range(1, spec.LIST_ROWS + 1):
        row = {column: form.get(f"{question['key']}__{number}__{column}", "").strip() for column in columns}
        if not any(row.values()):
            continue
        if not row[columns[0]]:
            first = gettext("a substância") if question["type"] == "allergy_list" else gettext("o medicamento")
            errors.append(gettext("Na linha %(number)s, escreva %(what)s.") % {"number": number, "what": first})
        if any(len(text) > LIST_TEXT for text in row.values()):
            errors.append(gettext("Use até %(count)s caracteres em cada campo.") % {"count": LIST_TEXT})
        rows.append(row)
    return rows


def _value(question: Mapping[str, Any], form: Mapping[str, str], errors: list[str]) -> Any:
    kind, key = question["type"], question["key"]
    raw = form.get(key, "")
    if kind == "short_text":
        return _text(raw, SHORT_TEXT, errors)
    if kind == "long_text":
        return _text(raw, LONG_TEXT, errors)
    if kind == "number":
        return _number(question, raw, errors)
    if kind == "date":
        return _date(raw, errors)
    if kind == "yes_no":
        if raw and raw not in spec.YES_NO:
            errors.append(gettext("Escolha sim ou não."))
        return raw if raw in spec.YES_NO else ""
    if kind == "single_choice":
        # The page sends the choice's position, so a choice is never cut by its own text.
        positions = {str(index): choice for index, choice in enumerate(question["choices"])}
        if raw and raw not in positions:
            errors.append(gettext("Escolha uma das opções."))
        return positions.get(raw, "")
    if kind == "multiple_choice":
        return [choice for index, choice in enumerate(question["choices"]) if form.get(f"{key}__{index}")]
    if kind == "scale":
        if raw and raw not in {str(number) for number in range(11)}:
            errors.append(gettext("Escolha uma nota de 0 a 10."))
            return ""
        return int(raw) if raw else ""
    if kind in LIST_COLUMNS:
        return _rows(question, form, errors)
    errors.append(gettext("Pergunta de tipo desconhecido."))
    return ""


def read_section(
    section: Mapping[str, Any], form: Mapping[str, str], answers: Mapping[str, Any], *, require: bool = True
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """The answers of one section's page, and the errors by question key.

    ``answers`` are the ones given so far (the earlier sections), which decide the conditions; a
    condition on a question of this same section is decided by what this page sent. Blank answers
    are left out; a required question that shows and is blank is an error, unless ``require`` is
    False (going back a page keeps what was typed without asking for the rest).
    """
    values: dict[str, Any] = {}
    errors: dict[str, list[str]] = {}
    for question in section.get("questions") or ():
        if not shown(question, {**answers, **values}):
            continue
        found: list[str] = []
        value = _value(question, form, found)
        if require and not found and question.get("required") and _blank(value):
            found.append(gettext("Responda esta pergunta."))
        if found:
            errors[question["key"]] = found
        if not _blank(value):
            values[question["key"]] = value
    return values, errors


def answered(definition: Mapping[str, Any], draft: Mapping[str, Any]) -> dict[str, Any]:
    """The draft without the answers whose question no longer shows (its condition changed)."""
    result: dict[str, Any] = {}
    for _, question in spec.questions(definition):
        if question["key"] in draft and shown(question, result):
            result[question["key"]] = draft[question["key"]]
    return result


def missing(definition: Mapping[str, Any], answers: Mapping[str, Any]) -> str | None:
    """The key of the first section with a required question that shows and has no answer, or None."""
    for section in definition.get("sections") or ():
        for question in section.get("questions") or ():
            if question.get("required") and shown(question, answers) and _blank(answers.get(question["key"])):
                return section["key"]
    return None
