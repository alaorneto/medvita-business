"""Unit (#173): how a page's fields become answers, and the limit that keeps a section in one POST of the core."""

from __future__ import annotations

import datetime as dt

import pytest

from skeleton.service_api import InvalidInput

from .. import answering
from .. import definition as spec
from ..services import default_definition


def question(kind, label, **values):
    base = {
        "type": kind,
        "label": label,
        "help": "",
        "required": False,
        "unit": "",
        "min_value": None,
        "max_value": None,
        "choices": (),
        "condition_question": "",
        "condition_value": "",
    }
    return {**base, **values}


@pytest.fixture
def form():
    """One section with each kind of value, and a second one that depends on the first."""
    draft = spec.empty()
    draft, first = spec.add_section(draft, title="Saúde")
    draft, smokes = spec.add_question(draft, first, question("yes_no", "Você fuma?", required=True))
    draft, count = spec.add_question(
        draft,
        first,
        question(
            "number",
            "Cigarros por dia",
            required=True,
            min_value=1,
            max_value=60,
            condition_question=smokes,
            condition_value="yes",
        ),
    )
    draft, blood = spec.add_question(draft, first, question("single_choice", "Tipo sanguíneo", choices=("A", "B", "O")))
    draft, sports = spec.add_question(
        draft, first, question("multiple_choice", "Esportes", choices=("Corrida", "Natação", "Bicicleta"))
    )
    draft, pain = spec.add_question(draft, first, question("scale", "Dor hoje"))
    draft, last = spec.add_question(draft, first, question("date", "Último exame"))
    draft, second = spec.add_section(draft, title="Natação")
    draft, pool = spec.add_question(
        draft,
        second,
        question("short_text", "Onde nada?", required=True, condition_question=sports, condition_value="Natação"),
    )
    keys = {
        "smokes": smokes,
        "count": count,
        "blood": blood,
        "sports": sports,
        "pain": pain,
        "last": last,
        "pool": pool,
    }
    return spec.normalized(draft), keys


def test_each_kind_of_field_is_read_as_plain_json(form):
    definition, keys = form
    section = definition["sections"][0]
    values, errors = answering.read_section(
        section,
        {
            keys["smokes"]: "yes",
            keys["count"]: "12,5",
            keys["blood"]: "2",
            f"{keys['sports']}__1": "on",
            keys["pain"]: "7",
            keys["last"]: "05/03/2026",
        },
        {},
    )
    assert errors == {}
    assert values == {
        keys["smokes"]: "yes",
        keys["count"]: "12.5",
        keys["blood"]: "O",
        keys["sports"]: ["Natação"],
        keys["pain"]: 7,
        keys["last"]: "2026-03-05",
    }


def test_a_bad_value_is_an_error_with_what_to_do(form):
    definition, keys = form
    section = definition["sections"][0]
    _, errors = answering.read_section(
        section,
        {keys["smokes"]: "talvez", keys["blood"]: "9", keys["pain"]: "11", keys["last"]: "31/02/2026"},
        {},
    )
    assert errors[keys["smokes"]] == ["Escolha sim ou não."]
    assert errors[keys["blood"]] == ["Escolha uma das opções."]
    assert errors[keys["pain"]] == ["Escolha uma nota de 0 a 10."]
    assert errors[keys["last"]] == ["Escreva uma data que existe, como 31/12/2026."]
    _, errors = answering.read_section(section, {keys["smokes"]: "yes", keys["count"]: "80"}, {})
    assert errors[keys["count"]] == ["Escreva um número de 1 a 60."]
    _, errors = answering.read_section(section, {keys["smokes"]: "yes", keys["count"]: "1e3"}, {})
    assert errors[keys["count"]] == ["Escreva só o número, com até duas casas depois da vírgula."]


def test_a_condition_on_the_same_page_and_on_an_earlier_one(form):
    definition, keys = form
    first, second = definition["sections"]
    values, errors = answering.read_section(first, {keys["smokes"]: "no", keys["count"]: "10"}, {})
    assert errors == {} and keys["count"] not in values  # hidden, so not kept
    values, errors = answering.read_section(first, {keys["smokes"]: "yes"}, {})
    assert errors == {keys["count"]: ["Responda esta pergunta."]}
    assert answering.visible_sections(definition, {keys["sports"]: ["Corrida"]}) == [first]
    assert answering.visible_sections(definition, {keys["sports"]: ["Natação"]}) == [first, second]
    _, errors = answering.read_section(second, {}, {keys["sports"]: ["Natação"]})
    assert errors == {keys["pool"]: ["Responda esta pergunta."]}
    _, errors = answering.read_section(first, {keys["smokes"]: "yes"}, {}, require=False)
    assert errors == {}


def test_an_answer_whose_condition_changed_is_dropped_and_the_first_gap_is_found(form):
    definition, keys = form
    draft = {keys["smokes"]: "no", keys["count"]: "12", keys["sports"]: ["Corrida"], keys["pool"]: "Clube"}
    assert answering.answered(definition, draft) == {keys["smokes"]: "no", keys["sports"]: ["Corrida"]}
    assert answering.missing(definition, {}) == definition["sections"][0]["key"]
    assert (
        answering.missing(definition, {keys["smokes"]: "no", keys["sports"]: ["Natação"]})
        == (definition["sections"][1]["key"])
    )
    assert answering.missing(definition, {keys["smokes"]: "no"}) is None


def test_the_rows_of_a_list_need_their_first_column():
    draft = spec.empty()
    draft, section = spec.add_section(draft, block="allergies")
    definition = spec.normalized(draft)
    block = definition["sections"][0]
    key = block["questions"][0]["key"]
    values, errors = answering.read_section(
        block, {f"{key}__1__substance": "Dipirona", f"{key}__2__reaction": "Coceira"}, {}
    )
    assert values == {key: [{"substance": "Dipirona", "reaction": ""}, {"substance": "", "reaction": "Coceira"}]}
    assert errors == {key: ["Na linha 2, escreva a substância."]}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("31/12/1980", dt.date(1980, 12, 31)),
        ("1/2/1990", dt.date(1990, 2, 1)),
        (" 1980-12-31 ", dt.date(1980, 12, 31)),
        ("31/02/1980", None),
        ("31-12-1980", None),
        ("", None),
        (None, None),
    ],
)
def test_the_birth_date_as_the_patient_types_it(text, expected):
    assert answering.parse_date(text) == expected


def test_a_section_never_needs_more_fields_than_the_core_hands_a_page():
    for section in default_definition()["sections"]:
        assert sum(spec.field_count(item) for item in section["questions"]) <= spec.MAX_SECTION_FIELDS
    draft = spec.empty()
    draft, section = spec.add_section(draft, title="Muitas")
    for label in ("Sintomas", "Doenças"):
        many = tuple(f"{label} {number}" for number in range(20))
        draft, _ = spec.add_question(draft, section, question("multiple_choice", label, choices=many))
    with pytest.raises(InvalidInput) as crowded:
        spec.add_question(draft, section, question("short_text", "Uma a mais"))
    assert "label" in crowded.value.errors
    assert sum(spec.field_count(item) for item in spec.normalized(draft)["sections"][0]["questions"]) == 40


def test_the_review_reads_a_list_row_in_the_columns_order():
    """The database hands a row back with its keys in an order of its own (JSONB: the shorter first)."""
    from ..public import answer_text as _text

    rows = [{"reaction": "Urticária", "substance": "Dipirona"}, {"reaction": "", "substance": "Látex"}]
    assert _text({"type": "allergy_list"}, rows) == "Dipirona — Urticária; Látex"
    medication = [{"dose": "50 mg", "frequency": "", "name": "Losartana"}]
    assert _text({"type": "medication_list"}, medication) == "Losartana — 50 mg"
