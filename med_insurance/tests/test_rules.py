"""The rules with no database (#106, #107): documents, the TUSS file, the matching of a card and the guide."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from .. import services
from ..reference_data import ReferenceDataError, read_tuss

GOOD = services.OperatorView(uuid4(), "123456", "Saúde Boa", "11222333000181", 30)
OTHER = services.OperatorView(uuid4(), "654321", "Vida Plena", "11444777000161", 45)


@dataclass(frozen=True)
class Card:
    sysid: object
    insurer_name: str = "Saúde Boa"
    insurer_code: str = "123456"
    plan_name: str = "Ouro"
    card_number: str = "0001234567890"
    holder_name: str = "Maria Paciente"
    valid_until: date | None = None


def table(operator, plan="", **prices):
    return services.TableView(
        uuid4(), operator.sysid, services.fold(plan), {k.lstrip("p"): v for k, v in prices.items()}
    )


TERMS = {
    "10101012": services.TermView("Consulta em consultório", date(2008, 1, 1)),
    "40301630": services.TermView("Hemograma"),
    "20103018": services.TermView("Reeducação postural global", date(2008, 1, 1), date(2010, 12, 31)),
}


def assemble(card, *tables, code="10101012", day=date(2026, 12, 7)):
    return services.assemble(
        procedure_code=code, performed_on=day, coverage=card, operators=(GOOD, OTHER), tables=tables, terms=TERMS
    )


def test_the_documents_of_an_operator():
    assert services.is_cnpj("11222333000181")
    assert not services.is_cnpj("11222333000182")
    assert not services.is_cnpj("11111111111111")
    assert services.is_ans_code("123456") and not services.is_ans_code("12345")
    assert services.fold("  Plano  Ouro Básico ") == "plano ouro basico"
    assert services.council_text("crm", "123456", "sp") == "CRM 123456/SP"
    assert services.council_text("crm", "", "SP") == ""


def test_the_consultation_codes_go_on_the_consultation_guide_and_the_rest_on_sp_sadt():
    assert services.guide_kind("10101012") == "consultation"
    assert services.guide_kind("10101020") == "consultation"
    assert services.guide_kind("10101039") == "sadt"  # emergency room
    assert services.guide_kind("40301630") == "sadt"
    assert services.guide_kind("") == "sadt"


def test_a_guide_takes_the_card_the_operator_and_the_plan_price():
    general = table(GOOD, p10101012=12_000, p40301630=2_000)
    gold = table(GOOD, "OURO", p10101012=15_000)
    found = assemble(Card(uuid4()), general, gold)
    assert isinstance(found, services.Assembly)
    assert (found.kind, found.operator, found.amount, found.table_id) == ("consultation", GOOD, 15_000, gold.sysid)
    assert (found.card_number, found.plan_name, found.procedure_term) == (
        "0001234567890",
        "Ouro",
        "Consulta em consultório",
    )
    exam = assemble(Card(uuid4()), general, gold, code="40301630")
    assert (exam.kind, exam.amount, exam.table_id) == ("sadt", 2_000, general.sysid)  # the plan's table lacks it


def test_the_operator_is_found_by_the_ans_code_else_by_the_only_one_of_the_name():
    assert services.operator_for(Card(uuid4(), insurer_code="654321"), (GOOD, OTHER)) == OTHER
    assert services.operator_for(Card(uuid4(), insurer_code="999999"), (GOOD, OTHER)) is None
    assert services.operator_for(Card(uuid4(), insurer_code="", insurer_name="vida  plena"), (GOOD, OTHER)) == OTHER
    twin = services.OperatorView(uuid4(), "777777", "Vida Plena", "11222333000181", 30)
    assert services.operator_for(Card(uuid4(), insurer_code="", insurer_name="Vida Plena"), (OTHER, twin)) is None


@pytest.mark.parametrize(
    ("card", "code", "reason"),
    [
        (None, "10101012", "no_coverage"),
        (Card(uuid4(), valid_until=date(2026, 12, 6)), "10101012", "card_expired"),
        (Card(uuid4(), insurer_code="999999"), "10101012", "no_operator"),
        (Card(uuid4()), "AVAL", "no_procedure"),
        (Card(uuid4()), "10101039", "no_procedure"),  # a TUSS code, but not in the table loaded
        (Card(uuid4()), "20103018", "procedure_out_of_force"),
        (Card(uuid4(), card_number="1" * 21), "10101012", "card_number_too_long"),
        (Card(uuid4(), insurer_code="654321"), "10101012", "no_price"),
    ],
)
def test_a_guide_that_cannot_be_completed_says_why(card, code, reason):
    assert assemble(card, table(GOOD, p10101012=12_000), code=code) == reason
    assert reason in services.REASONS


def test_a_card_valid_on_the_day_of_the_visit_is_taken():
    found = assemble(Card(uuid4(), valid_until=date(2026, 12, 7)), table(GOOD, p10101012=12_000))
    assert isinstance(found, services.Assembly) and found.card_valid_until == date(2026, 12, 7)


def test_a_tuss_file_is_read_whole(tmp_path: Path):
    path = tmp_path / "tuss.csv"
    path.write_text(
        "codigo;termo\n10101012; Consulta  em consultório \n\n40301630;Hemograma;2008-01-01;31/12/2030\n",
        encoding="utf-8",
    )
    assert read_tuss(path) == [
        ("10101012", "Consulta em consultório", None, None),
        ("40301630", "Hemograma", date(2008, 1, 1), date(2030, 12, 31)),
    ]
    path.write_bytes("10101012;Consulta em consultório;01/01/2008;\n".encode("cp1252"))
    assert read_tuss(path) == [("10101012", "Consulta em consultório", date(2008, 1, 1), None)]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("10101012;Consulta\n1010101;Curto\n", "Line 2: a TUSS code has 8 digits."),
        ("10101012;Consulta\n10101012;De novo\n", "Line 2: repeated code."),
        ("10101012;Consulta;extra\n", "Line 1: use code;term or"),
        ("10101012;Consulta;32/01/2008;\n", "Line 1: a date of validity"),
        ("10101012;Consulta;01/01/2010;31/12/2009\n", "Line 1: the validity ends before"),
        ("10101012;\n", "Line 1: the term needs"),
        ("codigo;termo\n", "no procedure"),
    ],
)
def test_a_bad_tuss_file_names_the_first_bad_line(tmp_path: Path, text, message):
    path = tmp_path / "tuss.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ReferenceDataError, match=message) as error:
        read_tuss(path)
    assert "Consulta" not in str(error.value)
