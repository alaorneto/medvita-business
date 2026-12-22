"""The operator's statement of account analysis, imported: paid and glossed guides and the appeal (#109)."""

from __future__ import annotations

from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from ..models import Gloss, Statement, StatementGuide
from ..service_api import InsuranceService
from . import scenario as setup
from .statement_xml import Line, statement

scenario = setup.scenario


def three_issued(scenario):
    """Three consultations issued at R$ 150,00 each (guides 00000001 to 00000003)."""
    operator = scenario.priced()
    scenario.billing()
    for _ in range(3):
        scenario.visit("cons")
    assert [guide.number for guide in scenario.guides("issued")][::-1] == ["00000001", "00000002", "00000003"]
    return operator


def analysed(scenario):
    return {guide.number: guide for guide in scenario.guides("issued")}


LINES = [
    Line("00000001"),
    Line("00000002", released=10_000, glosses=[(1, 5_000, "1705"), (0, 0, "1001")]),
    Line("00000003", released=0, glosses=[(1, 15_000, "1001")], situation="4"),
]


def test_the_import_marks_the_guides_paid_and_glossed(scenario):
    operator = three_issued(scenario)
    result = scenario.import_statement(operator, statement(LINES))
    assert (result.created, result.repeated, result.matched, result.unmatched) == (1, 0, 3, 0)
    (made,) = result.statements
    assert (made.number, made.informed, made.released, made.glossed) == ("DEM-0001", 45_000, 25_000, 20_000)
    guides = analysed(scenario)
    assert [(guides[n].analysis, guides[n].released_amount, guides[n].glossed_amount) for n in sorted(guides)] == [
        ("paid", 15_000, 0),
        ("partial", 10_000, 5_000),
        ("glossed", 0, 15_000),
    ]
    with scenario.as_finance() as actor:
        detail = InsuranceService().statement(actor=actor, statement_id=made.sysid)
        glosses = InsuranceService().guide_glosses(actor=actor, guide_id=guides["00000002"].sysid)
    assert [(row.guide.number, row.situation_label) for row in detail.guides] == [
        ("00000001", "Liberado para pagamento"),
        ("00000002", "Liberado para pagamento"),
        ("00000003", "Encerrado sem pagamento"),
    ]
    assert [(gloss.item, gloss.code, gloss.amount) for gloss in glosses] == [(0, "1001", 0), (1, "1705", 5_000)]
    assert glosses[0].reason.startswith("N") and "CARTEIRA" in glosses[0].reason  # the schema's label


def test_importing_again_does_not_duplicate(scenario):
    operator = three_issued(scenario)
    content = statement(LINES)
    scenario.import_statement(operator, content)
    again = scenario.import_statement(operator, content)
    assert (again.created, again.repeated, again.matched) == (0, 1, 0)
    with scenario.clinic.as_system():
        assert (Statement.objects.count(), StatementGuide.objects.count(), Gloss.objects.count()) == (1, 3, 3)
    with pytest.raises(Conflict) as error:
        scenario.import_statement(operator, statement(LINES, extra=1))  # same number, other content
    assert error.value.code == "statement_changed"


def test_a_statement_of_another_operator_or_provider_is_refused(scenario):
    operator = three_issued(scenario)
    for content in (statement(LINES, ans="654321"), statement(LINES, provider_cnpj="11222333000181")):
        with pytest.raises(InvalidInput) as error:
            scenario.import_statement(operator, content)
        assert set(error.value.errors) == {"file"}
    other = scenario.operator(ans_code="654321", name="Outra", cnpj="33000167000101")
    with pytest.raises(InvalidInput):
        scenario.import_statement(other, statement(LINES))  # the file says 123456
    # A guide of another operator, or with another card, is not touched.
    result = scenario.import_statement(other, statement(LINES, ans="654321"))
    assert (result.matched, result.unmatched) == (0, 3)
    assert {guide.analysis for guide in scenario.guides("issued")} == {""}
    result = scenario.import_statement(
        operator, statement([Line("00000001", card="0000000000001"), Line("00000099")], number="DEM-9")
    )
    assert (result.matched, result.unmatched) == (0, 2)


def test_a_file_that_is_not_a_statement_is_refused_without_its_values(scenario):
    operator = three_issued(scenario)
    batch = scenario.batch(operator)
    with scenario.as_finance() as actor:
        content = InsuranceService().batch_file(actor=actor, batch_id=batch.sysid).content
    for wrong in (content, statement(LINES).replace(b"0001234567890", b"000123456789012345678901")):
        with pytest.raises(InvalidInput) as error:
            scenario.import_statement(operator, wrong)
        assert "0001234567890" not in str(error.value.errors) and "1234567890123" not in str(error.value.errors)


def test_a_later_statement_updates_the_guide_and_an_older_one_does_not(scenario):
    operator = three_issued(scenario)
    scenario.import_statement(operator, statement(LINES, issued_on=date(2026, 12, 20)))
    # The appeal won: the operator re-analyses guide 2 and releases the rest.
    scenario.import_statement(
        operator, statement([Line("00000002", released=15_000)], number="DEM-0002", issued_on=date(2026, 12, 27))
    )
    assert analysed(scenario)["00000002"].analysis == "paid"
    scenario.import_statement(
        operator,
        statement(
            [Line("00000002", released=0, glosses=[(1, 15_000, "1001")])],
            number="DEM-0000",
            issued_on=date(2026, 12, 1),
        ),
    )
    assert analysed(scenario)["00000002"].analysis == "paid"


def test_the_appeal_of_a_glosa_is_recorded_once_by_who_writes_the_book(scenario):
    operator = three_issued(scenario)
    scenario.import_statement(operator, statement(LINES))
    guide = analysed(scenario)["00000002"]
    service = InsuranceService()
    with scenario.as_finance() as actor:
        gloss = [item for item in service.guide_glosses(actor=actor, guide_id=guide.sysid) if item.item == 1][0]
        appealed = service.appeal_gloss(
            actor=actor, gloss_id=gloss.sysid, text="Valor da tabela vigente.", expected_revision=gloss.revision
        )
        assert (appealed.appeal_text, appealed.appealed_by) == ("Valor da tabela vigente.", scenario.side.finance.pk)
        with pytest.raises(Conflict) as error:
            service.appeal_gloss(
                actor=actor, gloss_id=gloss.sysid, text="De novo.", expected_revision=appealed.revision
            )
        assert error.value.code == "already_appealed"
        other = [item for item in service.guide_glosses(actor=actor, guide_id=guide.sysid) if item.item == 0][0]
        with pytest.raises(InvalidInput):
            service.appeal_gloss(actor=actor, gloss_id=other.sysid, text="x" * 501, expected_revision=other.revision)
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        with pytest.raises(Forbidden):
            service.appeal_gloss(actor=actor, gloss_id=other.sysid, text="Sim.", expected_revision=other.revision)
        with pytest.raises(Forbidden):
            service.import_statement(actor=actor, operator_id=operator.sysid, content=statement(LINES, number="X"))
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            service.appeal_gloss(actor=actor, gloss_id=other.sysid, text="Sim.", expected_revision=other.revision)
        with pytest.raises(NotFound):
            service.guide_glosses(actor=actor, guide_id=guide.sysid)


def test_a_statement_is_imported_from_the_page(scenario):
    operator = three_issued(scenario)
    org = scenario.clinic.org_a.pk
    finance = Client()
    finance.force_login(scenario.side.finance)
    target = reverse("med_insurance:statements", args=(org,))
    assert "Nenhum demonstrativo importado." in finance.get(target).content.decode()
    upload = SimpleUploadedFile("demonstrativo.xml", statement(LINES), content_type="application/xml")
    response = finance.post(target, {"operator": str(operator.sysid), "file": upload}, follow=True)
    text = response.content.decode()
    assert "1 novo(s), 0 já importado(s), 3 guia(s) conferida(s)" in text
    assert "Glosada em parte" in text and "Registrar recurso" in text and "Maria Paciente" in text
    reception = Client()
    reception.force_login(scenario.side.reception)
    page = reception.get(response.request["PATH_INFO"]).content.decode()
    assert "Glosada em parte" in page and "Registrar recurso" not in page
    upload = SimpleUploadedFile("demonstrativo.xml", statement(LINES, number="R"), content_type="application/xml")
    assert reception.post(target, {"operator": str(operator.sysid), "file": upload}).status_code == 404


def test_a_refused_upload_reads_in_portuguese_on_the_page(scenario):
    operator = three_issued(scenario)
    org = scenario.clinic.org_a.pk
    finance = Client()
    finance.force_login(scenario.side.finance)
    target = reverse("med_insurance:statements", args=(org,))
    wrong = statement(LINES).replace(b"0001234567890", b"000123456789012345678901")
    upload = SimpleUploadedFile("demonstrativo.xml", wrong, content_type="application/xml")
    text = finance.post(target, {"operator": str(operator.sysid), "file": upload}).content.decode()
    assert "O demonstrativo não foi importado:" in text
    assert "numeroCarteira: o valor não segue a regra maxLength do esquema" in text and "Linha " in text
    assert "000123456789012345678901" not in text
    upload = SimpleUploadedFile("lote.xml", b"<a><b></a>", content_type="application/xml")
    text = finance.post(target, {"operator": str(operator.sysid), "file": upload}).content.decode()
    assert "Linha 1: o XML está malformado" in text
