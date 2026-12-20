"""The definition of a form (#172), without the database: sections, questions, blocks and conditions."""

from __future__ import annotations

import pytest

from skeleton.service_api import InvalidInput, NotFound

from .. import definition as spec
from ..services import default_definition


def q(kind="short_text", label="Pergunta", **values):
    return {"type": kind, "label": label, **values}


def draft_with_yes_no():
    """A section with "Fuma?" (yes/no) and "Quantos cigarros?" shown on yes."""
    draft, section = spec.add_section(spec.empty(), title="Hábitos")
    draft, smokes = spec.add_question(draft, section, q("yes_no", "Fuma?"))
    draft, how_many = spec.add_question(
        draft, section, q("number", "Quantos cigarros por dia?", condition_question=smokes, condition_value="yes")
    )
    return draft, section, smokes, how_many


def errors(excinfo):
    return excinfo.value.errors


def test_the_eight_types_are_accepted_with_their_own_fields():
    draft, section = spec.add_section(spec.empty(), title="Tudo")
    draft, _ = spec.add_question(draft, section, q("short_text", required=True, help="Ajuda."))
    draft, _ = spec.add_question(draft, section, q("long_text"))
    draft, _ = spec.add_question(draft, section, q("number", unit=" kg ", min_value=0, max_value=300))
    draft, _ = spec.add_question(draft, section, q("date"))
    draft, _ = spec.add_question(draft, section, q("yes_no"))
    draft, _ = spec.add_question(draft, section, q("single_choice", choices=["A", " B ", "A"]))
    draft, _ = spec.add_question(draft, section, q("multiple_choice", choices=("X", "Y", "Z")))
    draft, _ = spec.add_question(draft, section, q("scale", unit="kg", choices=["ignored", "too"]))
    items = [question for _, question in spec.questions(draft)]
    assert [item["type"] for item in items] == list(spec.TYPES)
    assert items[0]["required"] and items[0]["help"] == "Ajuda."
    assert (items[2]["unit"], items[2]["min"], items[2]["max"]) == ("kg", 0, 300)
    assert items[5]["choices"] == ["A", "B"]
    # The fields that do not apply to a type are not kept.
    assert items[7]["unit"] == "" and items[7]["choices"] == []
    assert len({item["key"] for item in items}) == 8


@pytest.mark.parametrize(
    ("values", "field"),
    [
        (q("rating"), "type"),
        (q("allergy_list"), "type"),
        (q(label="  "), "label"),
        (q(label="x" * 201), "label"),
        (q(help="x" * 301), "help"),
        (q("single_choice", choices=["Só uma"]), "choices"),
        (q("multiple_choice", choices=[str(n) for n in range(21)]), "choices"),
        (q("number", min_value=10, max_value=1), "max_value"),
        (q("number", min_value=1.5), "min_value"),
        (q("number", unit="x" * 21), "unit"),
    ],
)
def test_a_question_that_cannot_be_answered_is_refused_on_its_field(values, field):
    draft, section = spec.add_section(spec.empty(), title="Seção")
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_question(draft, section, values)
    assert field in errors(excinfo)


def test_a_condition_on_an_earlier_answer_is_one_level_deep():
    draft, section, smokes, how_many = draft_with_yes_no()
    assert spec.normalized(draft)["sections"][0]["questions"][1]["condition"] == {"question": smokes, "value": "yes"}
    # Only the earlier, unconditional questions with fixed answers can condition another.
    assert spec.condition_options(draft) == [(smokes, "yes", "“Fuma?” é Sim"), (smokes, "no", "“Fuma?” é Não")]
    assert spec.condition_options(draft, before=smokes) == []
    # A question that depends on a conditional one is two levels deep.
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_question(draft, section, q(condition_question=how_many, condition_value="1"))
    assert "condition" in errors(excinfo) and "um nível" in errors(excinfo)["condition"][0]


@pytest.mark.parametrize(
    ("target", "value"),
    [("q99", "yes"), ("", "yes")],
)
def test_a_condition_on_a_question_that_does_not_exist_is_refused(target, value):
    draft, section, _smokes, _ = draft_with_yes_no()
    values = q(condition_question=target or "q99", condition_value=value)
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_question(draft, section, values)
    assert "condition" in errors(excinfo)


def test_a_condition_on_an_answer_the_question_does_not_have_is_refused():
    draft, section, smokes, _ = draft_with_yes_no()
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_question(draft, section, q(condition_question=smokes, condition_value="maybe"))
    assert "condition" in errors(excinfo)
    draft, text = spec.add_question(draft, section, q("short_text", "Marca?"))
    with pytest.raises(InvalidInput):  # a free text has no fixed answer to wait for
        spec.add_question(draft, section, q(condition_question=text, condition_value="x"))


def test_a_condition_never_points_ahead():
    draft, section, smokes, how_many = draft_with_yes_no()
    # Moving the condition above its question, or the question below it, is refused.
    with pytest.raises(InvalidInput) as excinfo:
        spec.move_question(draft, how_many, -1)
    assert "question" in errors(excinfo)
    with pytest.raises(InvalidInput):
        spec.move_question(draft, smokes, 1)
    # A later section that the first depends on cannot come first.
    draft, later = spec.add_section(draft, title="Depois")
    draft, _ = spec.add_question(draft, later, q(condition_question=smokes, condition_value="no"))
    with pytest.raises(InvalidInput) as excinfo:
        spec.move_section(draft, later, -1)
    assert "section" in errors(excinfo)
    # At the edge, a move changes nothing.
    assert spec.move_section(draft, section, -1) == spec.normalized(draft)


def test_a_question_another_depends_on_is_neither_removed_nor_left_without_the_answer():
    draft, section, smokes, how_many = draft_with_yes_no()
    with pytest.raises(InvalidInput):
        spec.remove_question(draft, smokes)
    # The section goes with both; a question of another section that depends on it holds it.
    assert list(spec.questions(spec.remove_section(draft, section))) == []
    with_later, later = spec.add_section(draft, title="Depois")
    with_later, _ = spec.add_question(with_later, later, q(condition_question=smokes, condition_value="no"))
    with pytest.raises(InvalidInput):
        spec.remove_section(with_later, section)
    with pytest.raises(InvalidInput) as excinfo:
        spec.edit_question(draft, smokes, q("short_text", "Fuma?"))
    assert "condition" in errors(excinfo)
    # Without the dependent, the question goes.
    draft = spec.remove_question(draft, how_many)
    draft = spec.remove_question(draft, smokes)
    assert list(spec.questions(draft)) == []


def test_editing_a_choice_keeps_the_dependent_only_with_its_answer():
    draft, section = spec.add_section(spec.empty(), title="Seção")
    draft, color = spec.add_question(draft, section, q("single_choice", "Cor?", choices=["Azul", "Verde"]))
    draft, _ = spec.add_question(draft, section, q(condition_question=color, condition_value="Verde"))
    draft = spec.edit_question(draft, color, q("single_choice", "Cor preferida?", choices=["Verde", "Roxo"]))
    with pytest.raises(InvalidInput):
        spec.edit_question(draft, color, q("single_choice", "Cor?", choices=["Azul", "Roxo"]))


def test_blocks_carry_their_destinations_and_never_change():
    draft = spec.empty()
    for block in spec.BLOCKS:
        draft, _ = spec.add_section(draft, block=block)
    destinations = [question["destination"] for _, question in spec.questions(draft)]
    assert set(destinations) == spec.DESTINATIONS
    assert "records.allergies" in destinations and "patient.phone" in destinations
    kinds = {question["type"] for _, question in spec.questions(draft)}
    assert {"allergy_list", "medication_list"} <= kinds
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_section(draft, block="contact")
    assert "block" in errors(excinfo)
    with pytest.raises(InvalidInput):
        spec.add_section(draft, block="exams")
    section, question = next(spec.questions(draft))
    for change in (
        lambda: spec.add_question(draft, section["key"], q()),
        lambda: spec.edit_question(draft, question["key"], q()),
        lambda: spec.remove_question(draft, question["key"]),
        lambda: spec.move_question(draft, question["key"], 1),
    ):
        with pytest.raises(InvalidInput):
            change()
    # The block's title changes; the whole block goes.
    draft = spec.edit_section(draft, section["key"], title="Seus contatos")
    draft = spec.remove_section(draft, section["key"])
    assert not any(item["block"] == "contact" for item in draft["sections"])


def test_check_refuses_a_definition_written_outside_the_functions():
    draft, section = spec.add_section(spec.empty(), title="Seção")
    draft, key = spec.add_question(draft, section, q())
    tampered = spec.normalized(draft)
    tampered["sections"][0]["questions"][0]["destination"] = "patient.cpf"
    with pytest.raises(InvalidInput):
        spec.check(tampered)
    tampered = spec.normalized(draft)
    tampered["sections"][0]["questions"][0]["type"] = "file_upload"
    with pytest.raises(InvalidInput):
        spec.check(tampered)


def test_keys_are_never_reused_and_unknown_keys_are_not_found():
    draft, section = spec.add_section(spec.empty(), title="Seção")
    draft, first = spec.add_question(draft, section, q())
    draft = spec.remove_question(draft, first)
    draft, second = spec.add_question(draft, section, q())
    assert first != second
    with pytest.raises(NotFound):
        spec.edit_question(draft, "q404", q())
    with pytest.raises(NotFound):
        spec.add_question(draft, "s404", q())
    with pytest.raises(InvalidInput) as excinfo:
        spec.add_section(draft, title="")
    assert "title" in errors(excinfo)


def test_the_default_form_is_a_valid_anamnesis_with_the_four_blocks():
    draft = default_definition()
    spec.check(draft)
    blocks = [section["block"] for section in draft["sections"] if section["block"]]
    assert sorted(blocks) == sorted(spec.BLOCKS)
    conditional = [question for _, question in spec.questions(draft) if question["condition"]]
    assert len(conditional) == 2
