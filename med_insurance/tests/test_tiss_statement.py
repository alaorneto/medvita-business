"""The statement's XML read back, and the analysis of a guide, with no database (#109)."""

from __future__ import annotations

from datetime import date

import pytest

from ..services import analysis
from ..tiss import domains, statement
from ..tiss.validation import TissXmlError
from .statement_xml import Line
from .statement_xml import statement as build


def test_the_statement_is_read_with_its_glosas_by_item_and_by_guide():
    (found,) = statement.parse(
        build([Line("00000001"), Line("00000002", released=10_000, glosses=[(1, 5_000, "1705"), (0, 0, "1001")])])
    )
    assert (found.number, found.operator_ans, found.issued_on, found.provider) == (
        "DEM-0001",
        "123456",
        date(2026, 12, 20),
        "11444777000161",
    )
    assert (found.informed, found.released, found.glossed) == (30_000, 25_000, 5_000)
    second = found.guides[1]
    assert (second.number, second.card_number, second.situation, second.released, second.glossed) == (
        "00000002",
        "0001234567890",
        "3",
        10_000,
        5_000,
    )
    assert [(gloss.item, gloss.procedure_code, gloss.code, gloss.amount) for gloss in second.glosses] == [
        (0, "", "1001", 0),
        (1, "10101012", "1705", 5_000),
    ]


def test_the_digest_follows_the_content():
    (first,) = statement.parse(build([Line("00000001")]))
    (same,) = statement.parse(build([Line("00000001")]))
    (other,) = statement.parse(build([Line("00000001")], extra=1))
    assert first.digest == same.digest != other.digest


def test_a_message_that_is_not_a_statement_is_refused():
    content = build([Line("00000001")]).replace(b"DEMONSTRATIVO_ANALISE_CONTA", b"SITUACAO_PROTOCOLO")
    with pytest.raises(TissXmlError):
        statement.parse(content)
    with pytest.raises(TissXmlError):
        statement.parse(b"<?xml version='1.0'?><!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>")


@pytest.mark.parametrize(
    ("situation", "released", "glossed", "expected"),
    [
        ("3", 15_000, 0, "paid"),
        ("6", 15_000, 0, "paid"),
        ("3", 10_000, 5_000, "partial"),
        ("4", 0, 15_000, "glossed"),
        ("4", 0, 0, "glossed"),
        ("2", 0, 0, "analysis"),
        ("8", 0, 0, "analysis"),
    ],
)
def test_the_analysis_of_a_guide(situation, released, glossed, expected):
    assert analysis(situation, 15_000, released, glossed) == expected


def test_the_glosa_reasons_and_situations_come_from_the_schema():
    reasons = domains.gloss_reasons()
    assert len(reasons) > 700 and "" not in reasons and reasons["1705"].startswith("VALOR APRESENTADO")
    assert domains.protocol_situations()["4"] == "Encerrado sem pagamento"
