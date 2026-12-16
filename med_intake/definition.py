"""The definition of a form: its sections and questions, and the rules that keep it answerable.

A definition is plain data, kept in JSON in the form's draft and frozen in each version::

    {"next": 3, "sections": [
        {"key": "s1", "title": "Queixa", "block": "", "questions": [
            {"key": "q2", "type": "long_text", "label": "O que traz você à consulta?", "help": "",
             "required": True, "unit": "", "min": None, "max": None, "choices": [],
             "condition": None, "destination": ""},
        ]},
    ]}

Keys (``s<n>``, ``q<n>``) are given from ``next`` and never reused, so an answer keeps pointing at
its question across versions. A question is one of the eight ``TYPES``; the two list types exist only
inside the ready-made blocks of allergies and medications. A question may be shown only when an
earlier question has a given answer (one level: the earlier question is never conditional itself,
and is a yes/no or a choice question). The questions of a block are fixed by the block and carry its
``destination`` in the closed vocabulary of ``DESTINATIONS``; every other question goes to the
encounter section (``destination`` empty).

Every function here is pure: it returns a new definition, or raises ``InvalidInput`` (the field of
the error is the field of the page) or ``NotFound`` (a key the definition does not have).
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from typing import Any

from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import InvalidInput, NotFound

TYPES = {
    "short_text": gettext_lazy("Texto curto"),
    "long_text": gettext_lazy("Texto longo"),
    "number": gettext_lazy("Número"),
    "date": gettext_lazy("Data"),
    "yes_no": gettext_lazy("Sim ou não"),
    "single_choice": gettext_lazy("Escolha única"),
    "multiple_choice": gettext_lazy("Múltipla escolha"),
    "scale": gettext_lazy("Escala de 0 a 10"),
}
# Only inside their blocks: each item is a substance and its reaction, or a medication, dose and frequency.
LIST_TYPES = {
    "allergy_list": gettext_lazy("Lista de alergias"),
    "medication_list": gettext_lazy("Lista de medicamentos"),
}
CHOICE_TYPES = ("single_choice", "multiple_choice")
CONDITION_TYPES = ("yes_no", *CHOICE_TYPES)
YES_NO = {"yes": gettext_lazy("Sim"), "no": gettext_lazy("Não")}

MAX_SECTIONS = 30
MAX_QUESTIONS = 150
MAX_CHOICES = 20
NUMBER_LIMIT = 100_000
# The public page shows one section at a time and the core hands it at most 50 fields of a POST
# (with its own token and the page's three): a section has at most 40 fields. A list question
# has ``LIST_ROWS`` rows of two or three fields; a multiple choice, one field per choice.
LIST_ROWS = 5
MAX_SECTION_FIELDS = 40

# The ready-made blocks: their title and their fixed questions (key, type, label, help, destination).
BLOCKS: dict[str, tuple[Any, tuple[tuple[str, str, Any, Any, str], ...]]] = {
    "contact": (
        gettext_lazy("Contato e endereço"),
        (
            ("phone", "short_text", gettext_lazy("Celular"), gettext_lazy("Com DDD."), "patient.phone"),
            ("email", "short_text", gettext_lazy("E-mail"), "", "patient.email"),
            ("postal_code", "short_text", gettext_lazy("CEP"), "", "patient.postal_code"),
            ("street", "short_text", gettext_lazy("Logradouro"), "", "patient.street"),
            ("number", "short_text", gettext_lazy("Número"), "", "patient.number"),
            ("complement", "short_text", gettext_lazy("Complemento"), "", "patient.complement"),
            ("district", "short_text", gettext_lazy("Bairro"), "", "patient.district"),
            ("city", "short_text", gettext_lazy("Cidade"), "", "patient.city"),
            ("state", "short_text", gettext_lazy("UF"), "", "patient.state"),
        ),
    ),
    "coverage": (
        gettext_lazy("Convênio"),
        (
            (
                "insurer_name",
                "short_text",
                gettext_lazy("Convênio"),
                gettext_lazy("Deixe em branco se for particular."),
                "coverage.insurer_name",
            ),
            ("plan_name", "short_text", gettext_lazy("Plano"), "", "coverage.plan_name"),
            ("card_number", "short_text", gettext_lazy("Número da carteirinha"), "", "coverage.card_number"),
            (
                "holder_name",
                "short_text",
                gettext_lazy("Titular"),
                gettext_lazy("Só se o titular não for você."),
                "coverage.holder_name",
            ),
            ("valid_until", "date", gettext_lazy("Validade da carteirinha"), "", "coverage.valid_until"),
        ),
    ),
    "allergies": (
        gettext_lazy("Alergias"),
        (
            (
                "allergies",
                "allergy_list",
                gettext_lazy("Alergias"),
                gettext_lazy("A substância e a reação que ela causa. Deixe em branco se não tiver alergia."),
                "records.allergies",
            ),
        ),
    ),
    "medications": (
        gettext_lazy("Medicamentos em uso"),
        (
            (
                "medications",
                "medication_list",
                gettext_lazy("Medicamentos em uso"),
                gettext_lazy("O nome, a dose e de quanto em quanto tempo. Deixe em branco se não usa nenhum."),
                "records.medications",
            ),
        ),
    ),
}
DESTINATIONS = frozenset(spec[4] for _, questions in BLOCKS.values() for spec in questions)

__all__ = [
    "BLOCKS",
    "CHOICE_TYPES",
    "CONDITION_TYPES",
    "DESTINATIONS",
    "LIST_ROWS",
    "LIST_TYPES",
    "MAX_SECTION_FIELDS",
    "TYPES",
    "YES_NO",
    "add_question",
    "add_section",
    "check",
    "condition_options",
    "edit_question",
    "edit_section",
    "empty",
    "field_count",
    "move_question",
    "move_section",
    "normalized",
    "questions",
    "remove_question",
    "remove_section",
    "type_label",
    "value_label",
]


def empty() -> dict[str, Any]:
    return {"next": 1, "sections": []}


def normalized(definition: Mapping[str, Any] | None) -> dict[str, Any]:
    """A deep copy of ``definition`` with every key present (an empty draft is ``{}``)."""
    result = empty()
    if not definition:
        return result
    result["next"] = int(definition.get("next") or 1)
    for section in definition.get("sections") or ():
        questions_ = []
        for question in section.get("questions") or ():
            questions_.append(
                {
                    "key": str(question["key"]),
                    "type": str(question.get("type", "")),
                    "label": str(question.get("label", "")),
                    "help": str(question.get("help", "")),
                    "required": bool(question.get("required", False)),
                    "unit": str(question.get("unit", "")),
                    "min": question.get("min"),
                    "max": question.get("max"),
                    "choices": [str(choice) for choice in question.get("choices") or ()],
                    "condition": copy.deepcopy(question.get("condition")) or None,
                    "destination": str(question.get("destination", "")),
                }
            )
        result["sections"].append(
            {
                "key": str(section["key"]),
                "title": str(section.get("title", "")),
                "block": str(section.get("block", "")),
                "questions": questions_,
            }
        )
    return result


def questions(definition: Mapping[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """``(section, question)`` in the order the patient reads them."""
    for section in definition.get("sections") or ():
        for question in section.get("questions") or ():
            yield section, question


def field_count(question: Mapping[str, Any]) -> int:
    """How many fields of the public page ``question`` takes."""
    kind = question.get("type")
    if kind == "multiple_choice":
        return len(question.get("choices") or ())
    if kind == "allergy_list":
        return LIST_ROWS * 2
    if kind == "medication_list":
        return LIST_ROWS * 3
    return 1


def _crowded(section: Mapping[str, Any]) -> bool:
    return sum(field_count(question) for question in section.get("questions") or ()) > MAX_SECTION_FIELDS


def _crowded_text() -> str:
    return gettext("Esta seção passaria de %(count)s campos, o que cabe numa página do celular. Crie outra seção.") % {
        "count": MAX_SECTION_FIELDS
    }


def type_label(code: str) -> str:
    return str(TYPES.get(code) or LIST_TYPES.get(code) or code)


def value_label(question: Mapping[str, Any], value: str) -> str:
    """How an answer that a condition waits for reads: "Sim", "Não" or the choice itself."""
    if question.get("type") == "yes_no":
        return str(YES_NO.get(value, value))
    return value


# ------------------------------------------------------------------------------------ sections


def _next_key(definition: dict[str, Any], prefix: str) -> str:
    number = definition["next"]
    definition["next"] = number + 1
    return f"{prefix}{number}"


def _section(definition: dict[str, Any], key: object) -> dict[str, Any]:
    for section in definition["sections"]:
        if section["key"] == key:
            return section
    raise NotFound()


def _title(title: object, field: str = "title") -> str:
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
        raise InvalidInput({field: [gettext("Informe um título de até 120 caracteres.")]})
    return title.strip()


def add_section(definition: Mapping[str, Any], *, title: object = "", block: object = "") -> tuple[dict[str, Any], str]:
    """A new section at the end: a free one with ``title``, or the ready-made ``block`` with its questions."""
    result = normalized(definition)
    if len(result["sections"]) >= MAX_SECTIONS:
        raise InvalidInput(
            {"title": [gettext("Um formulário tem no máximo %(count)s seções.") % {"count": MAX_SECTIONS}]}
        )
    if block:
        if not isinstance(block, str) or block not in BLOCKS:
            raise InvalidInput({"block": [gettext("Escolha um dos blocos prontos.")]})
        if any(section["block"] == block for section in result["sections"]):
            raise InvalidInput({"block": [gettext("Este formulário já tem este bloco.")]})
        block_title, specs = BLOCKS[block]
        if _count(result) + len(specs) > MAX_QUESTIONS:
            raise InvalidInput({"block": [_too_many()]})
        key = _next_key(result, "s")
        section = {"key": key, "title": str(block_title), "block": block, "questions": []}
        for _code, kind, label, help_text, destination in specs:
            section["questions"].append(_question(result, kind, str(label), str(help_text), destination))
        result["sections"].append(section)
        return result, key
    key = _next_key(result, "s")
    result["sections"].append({"key": key, "title": _title(title), "block": "", "questions": []})
    return result, key


def _question(definition: dict[str, Any], kind: str, label: str, help_text: str, destination: str) -> dict[str, Any]:
    return {
        "key": _next_key(definition, "q"),
        "type": kind,
        "label": label,
        "help": help_text,
        "required": False,
        "unit": "",
        "min": None,
        "max": None,
        "choices": [],
        "condition": None,
        "destination": destination,
    }


def edit_section(definition: Mapping[str, Any], key: object, *, title: object) -> dict[str, Any]:
    """Rename a section (a block's too: its questions stay as the block has them)."""
    result = normalized(definition)
    _section(result, key)["title"] = _title(title)
    return result


def remove_section(definition: Mapping[str, Any], key: object) -> dict[str, Any]:
    """Take a section and its questions out of the draft; refused while a later question depends on one."""
    result = normalized(definition)
    section = _section(result, key)
    result["sections"].remove(section)
    check(result, field="section")
    return result


def move_section(definition: Mapping[str, Any], key: object, offset: int) -> dict[str, Any]:
    """Move a section one place up (``-1``) or down (``1``); refused when a condition would point ahead."""
    result = normalized(definition)
    section = _section(result, key)
    index = result["sections"].index(section)
    target = index + offset
    if offset not in (-1, 1) or not 0 <= target < len(result["sections"]):
        return result
    result["sections"][index], result["sections"][target] = result["sections"][target], section
    check(result, field="section")
    return result


# ------------------------------------------------------------------------------------ questions


def _count(definition: Mapping[str, Any]) -> int:
    return sum(1 for _ in questions(definition))


def _too_many() -> str:
    return gettext("Um formulário tem no máximo %(count)s perguntas.") % {"count": MAX_QUESTIONS}


def _find(definition: dict[str, Any], key: object) -> tuple[dict[str, Any], dict[str, Any]]:
    for section, question in questions(definition):
        if question["key"] == key:
            return section, question
    raise NotFound()


def _limit(value: object, field: str, errors: dict[str, list[str]]) -> int | None:
    if value is None or value == "":
        return None
    if type(value) is not int or not -NUMBER_LIMIT <= value <= NUMBER_LIMIT:
        errors[field] = [gettext("Use um número inteiro entre -100000 e 100000.")]
        return None
    return value


def _fill(question: dict[str, Any], values: Mapping[str, Any]) -> None:
    """Write the editable fields of ``question`` from ``values``, all checked before anything changes."""
    errors: dict[str, list[str]] = {}
    kind = values.get("type")
    if not isinstance(kind, str) or kind not in TYPES:
        errors["type"] = [gettext("Escolha um dos tipos de pergunta.")]
    label = values.get("label")
    if not isinstance(label, str) or not label.strip() or len(label.strip()) > 200:
        errors["label"] = [gettext("Escreva a pergunta, com até 200 caracteres.")]
    help_text = values.get("help", "")
    if not isinstance(help_text, str) or len(help_text.strip()) > 300:
        errors["help"] = [gettext("Use até 300 caracteres na ajuda.")]
    required = values.get("required", False)
    if not isinstance(required, bool):
        errors["required"] = [gettext("Diga se a pergunta é obrigatória.")]
    unit, low, high, choices = "", None, None, []
    if kind == "number":
        unit = values.get("unit", "")
        if not isinstance(unit, str) or len(unit.strip()) > 20:
            errors["unit"] = [gettext("Use até 20 caracteres na unidade, como kg ou cm.")]
            unit = ""
        unit = unit.strip()
        low = _limit(values.get("min_value"), "min_value", errors)
        high = _limit(values.get("max_value"), "max_value", errors)
        if low is not None and high is not None and low > high:
            errors["max_value"] = [gettext("O máximo não pode ser menor que o mínimo.")]
    if kind in CHOICE_TYPES:
        given = values.get("choices", ())
        if not isinstance(given, (list, tuple)) or not all(isinstance(item, str) for item in given):
            given = ()
        choices = list(dict.fromkeys(item.strip() for item in given if item.strip()))
        if len(choices) < 2 or len(choices) > MAX_CHOICES:
            errors["choices"] = [gettext("Escreva de 2 a 20 opções, uma por linha.")]
        elif any(len(item) > 80 for item in choices):
            errors["choices"] = [gettext("Cada opção tem até 80 caracteres.")]
    if errors:
        raise InvalidInput(errors)
    question.update(
        type=kind,
        label=label.strip(),
        help=help_text.strip(),
        required=required,
        unit=unit,
        min=low,
        max=high,
        choices=choices,
    )
    target = values.get("condition_question", "")
    if not target:
        question["condition"] = None
        return
    value = values.get("condition_value", "")
    if not isinstance(target, str) or not isinstance(value, str) or not value:
        raise InvalidInput({"condition": [gettext("Escolha a pergunta e a resposta que mostram esta.")]})
    question["condition"] = {"question": target, "value": value}


def add_question(
    definition: Mapping[str, Any], section_key: object, values: Mapping[str, Any]
) -> tuple[dict[str, Any], str]:
    """A new question at the end of a free section."""
    result = normalized(definition)
    section = _section(result, section_key)
    if section["block"]:
        raise InvalidInput({"section": [gettext("As perguntas de um bloco pronto não mudam.")]})
    if _count(result) >= MAX_QUESTIONS:
        raise InvalidInput({"label": [_too_many()]})
    question = _question(result, "short_text", "", "", "")
    _fill(question, values)
    section["questions"].append(question)
    if _crowded(section):
        raise InvalidInput({"choices" if question["type"] == "multiple_choice" else "label": [_crowded_text()]})
    check(result, field="condition")
    return result, question["key"]


def edit_question(definition: Mapping[str, Any], key: object, values: Mapping[str, Any]) -> dict[str, Any]:
    """Change a question of a free section; refused when a question that depends on it would break."""
    result = normalized(definition)
    section, question = _find(result, key)
    if section["block"]:
        raise InvalidInput({"section": [gettext("As perguntas de um bloco pronto não mudam.")]})
    _fill(question, values)
    if _crowded(section):
        raise InvalidInput({"choices" if question["type"] == "multiple_choice" else "label": [_crowded_text()]})
    check(result, field="condition")
    return result


def remove_question(definition: Mapping[str, Any], key: object) -> dict[str, Any]:
    """Take a question of a free section out of the draft; refused while another depends on it."""
    result = normalized(definition)
    section, question = _find(result, key)
    if section["block"]:
        raise InvalidInput({"section": [gettext("Remova o bloco inteiro: as perguntas dele não mudam.")]})
    section["questions"].remove(question)
    check(result, field="question")
    return result


def move_question(definition: Mapping[str, Any], key: object, offset: int) -> dict[str, Any]:
    """Move a question one place up or down in its section; refused when a condition would point ahead."""
    result = normalized(definition)
    section, question = _find(result, key)
    if section["block"]:
        raise InvalidInput({"section": [gettext("As perguntas de um bloco pronto não mudam.")]})
    items = section["questions"]
    index = items.index(question)
    target = index + offset
    if offset not in (-1, 1) or not 0 <= target < len(items):
        return result
    items[index], items[target] = items[target], question
    check(result, field="question")
    return result


# ------------------------------------------------------------------------------------ the whole


def condition_options(definition: Mapping[str, Any], *, before: str | None = None) -> list[tuple[str, str, str]]:
    """``(question key, value, text)`` a question placed before ``before`` (or at the end) can wait for.

    Only the earlier questions that are not conditional themselves and have fixed answers (yes/no
    or choices) qualify, so the condition stays one level deep.
    """
    options: list[tuple[str, str, str]] = []
    for _, question in questions(normalized(definition)):
        if question["key"] == before:
            break
        if question["condition"] or question["type"] not in CONDITION_TYPES:
            continue
        values = list(YES_NO) if question["type"] == "yes_no" else question["choices"]
        for value in values:
            text = gettext("“%(question)s” é %(answer)s") % {
                "question": question["label"],
                "answer": value_label(question, value),
            }
            options.append((question["key"], value, text))
    return options


def check(definition: Mapping[str, Any], *, field: str = "definition") -> None:
    """Refuse a definition the patient could not answer: a condition that points ahead, deeper or nowhere.

    Also the closed vocabularies: the type of each question (the list types only in their block)
    and the destination (only a block's). The error goes to ``field``.
    """
    seen: dict[str, dict[str, Any]] = {}
    keys: set[str] = set()
    for section in definition.get("sections") or ():
        if _crowded(section):
            raise InvalidInput({field: [_crowded_text()]})
    for section, question in questions(definition):
        kind, block = question.get("type"), section.get("block", "")
        if block:
            if block not in BLOCKS:
                raise InvalidInput({field: [gettext("Bloco pronto desconhecido.")]})
            if question.get("destination") not in DESTINATIONS or question.get("condition"):
                raise InvalidInput({field: [gettext("As perguntas de um bloco pronto não mudam.")]})
            if kind not in TYPES and kind not in LIST_TYPES:
                raise InvalidInput({field: [gettext("Tipo de pergunta desconhecido.")]})
        elif kind not in TYPES or question.get("destination"):
            raise InvalidInput({field: [gettext("Tipo de pergunta desconhecido.")]})
        if question["key"] in keys:
            raise InvalidInput({field: [gettext("Duas perguntas com a mesma chave.")]})
        keys.add(question["key"])
        condition = question.get("condition")
        if condition:
            target = seen.get(condition.get("question", ""))
            label = question.get("label", "")
            if target is None:
                raise InvalidInput(
                    {
                        field: [
                            gettext("“%(label)s” só pode depender de uma pergunta que vem antes dela.")
                            % {"label": label}
                        ]
                    }
                )
            if target.get("condition"):
                raise InvalidInput(
                    {
                        field: [
                            gettext("“%(label)s” depende de uma pergunta que também depende de outra: use só um nível.")
                            % {"label": label}
                        ]
                    }
                )
            allowed = list(YES_NO) if target["type"] == "yes_no" else target.get("choices", [])
            if target["type"] not in CONDITION_TYPES or condition.get("value") not in allowed:
                raise InvalidInput(
                    {
                        field: [
                            gettext("“%(label)s” espera uma resposta que “%(target)s” não tem.")
                            % {"label": label, "target": target.get("label", "")}
                        ]
                    }
                )
        seen[question["key"]] = question
