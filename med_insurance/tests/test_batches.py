"""The TISS batch of guides: built, validated by the XSD, closed, downloaded and cancelled (#108)."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ElementTree
from unittest import mock

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from ..models import BatchGuide, Guide
from ..service_api import InsuranceService
from ..tiss import validation
from . import scenario as setup

scenario = setup.scenario
NS = "{http://www.ans.gov.br/padroes/tiss/schemas}"


def independent_hash(content: bytes) -> tuple[str, str]:
    """The hash written in the file and the MD5 of its leaf texts, read with the standard library."""
    root = ElementTree.fromstring(content)  # noqa: S314 - our own file, read apart from lxml
    written = root.find(f"{NS}epilogo/{NS}hash").text
    leaves = "".join(node.text or "" for node in root.iter() if len(node) == 0 and node.tag != f"{NS}hash")
    return written, hashlib.md5(leaves.encode("iso-8859-1"), usedforsecurity=False).hexdigest()


def download(scenario, batch_id, user=None):
    with scenario.clinic.as_user(user or scenario.side.finance) as actor:
        return InsuranceService().batch_file(actor=actor, batch_id=batch_id)


def test_a_consultation_batch_passes_the_xsd_with_the_tiss_hash(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("cons")
    scenario.visit("cons")
    assert {guide.council_number for guide in scenario.guides()} == {""}  # the consumer cannot read it
    made = scenario.batch(operator)
    assert (made.number, made.kind, made.status, made.guide_count, made.total) == (
        "000001",
        "consultation",
        "closed",
        2,
        30_000,
    )
    found = download(scenario, made.sysid)
    tree = validation.validate(found.content)
    written, computed = independent_hash(found.content)
    assert written == computed == made.tiss_hash and len(written) == 32 and written == written.lower()
    assert found.sha256 == hashlib.sha256(found.content).hexdigest()
    assert found.content.startswith(b"<?xml version='1.0' encoding='ISO-8859-1'?>")
    assert found.content.isascii() and found.content.count(b"\n") == 1  # folded text, no indentation
    assert found.filename == "tiss-lote-000001-ans-123456.xml"
    assert b"Maria" not in found.content and "Maria" not in found.filename  # no beneficiary name
    guides = tree.getroot().findall(f".//{NS}guiaConsulta")
    assert [item.findtext(f"{NS}cabecalhoConsulta/{NS}numeroGuiaPrestador") for item in guides] == [
        "00000001",
        "00000002",
    ]
    professional = guides[0].find(f"{NS}profissionalExecutante")
    assert [professional.findtext(f"{NS}{name}") for name in ("conselhoProfissional", "UF", "CBOS")] == [
        "06",
        "35",
        "225125",
    ]
    assert guides[0].findtext(f"{NS}contratadoExecutante/{NS}CNES") == "1234567"
    assert guides[0].findtext(f".//{NS}valorProcedimento") == "150.00"
    # The batch's reading filled the council of the guides: the file is rebuilt the same.
    assert {guide.council_number for guide in scenario.guides()} == {"123456"}
    assert download(scenario, made.sysid).content == found.content


def test_an_sp_sadt_batch_passes_the_xsd(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("exam")
    made = scenario.batch(operator, "sadt")
    found = download(scenario, made.sysid)
    tree = validation.validate(found.content)
    (guide,) = tree.getroot().findall(f".//{NS}guiaSP-SADT")
    assert guide.findtext(f"{NS}dadosAtendimento/{NS}tipoAtendimento") == "13"
    assert guide.findtext(f"{NS}dadosSolicitante/{NS}nomeContratadoSolicitante") == "Clinica Boa Saude"
    assert guide.findtext(f".//{NS}descricaoProcedimento").startswith("Hemograma com contagem de plaquetas ou fracoes")
    assert guide.findtext(f"{NS}valorTotal/{NS}valorTotalGeral") == "25.00"
    written, computed = independent_hash(found.content)
    assert written == computed == made.tiss_hash


def test_a_guide_already_billed_does_not_enter_another_batch(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("cons")
    made = scenario.batch(operator)
    with pytest.raises(Conflict) as error:
        scenario.batch(operator)
    assert error.value.code == "no_guides"
    (link,) = _links(scenario)
    with scenario.clinic.as_system():
        with pytest.raises((IntegrityError, ValidationError)), transaction.atomic():
            BatchGuide(
                organization_id=link.organization_id,
                batch_id=link.batch_id,
                guide_id=link.guide_id,
                position=2,
                cbos="225125",
            ).save()
    with scenario.as_finance() as actor:
        cancelled = InsuranceService().cancel_batch(actor=actor, batch_id=made.sysid, expected_revision=made.revision)
        assert cancelled.status == "cancelled"
        with pytest.raises(Conflict):
            InsuranceService().batch_file(actor=actor, batch_id=made.sysid)
    again = scenario.batch(operator)
    assert (again.number, again.guide_count) == ("000002", 1)


def _links(scenario):
    with scenario.clinic.as_system():
        return list(BatchGuide.objects.all())


def test_the_same_key_returns_the_batch_already_closed(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("cons")
    first = scenario.batch(operator, idempotency_key="lote")
    assert scenario.batch(operator, idempotency_key="lote").sysid == first.sysid


def test_a_guide_that_lacks_something_blocks_the_batch_naming_it(scenario):
    operator = scenario.priced()
    scenario.visit("cons")
    with pytest.raises(InvalidInput) as error:
        scenario.batch(operator)
    texts = error.value.errors["guides"]
    assert any("CNES" in text for text in texts)
    assert "Guia 00000001: falta o CBO-S do profissional." in texts
    scenario.billing(cbos="")
    with pytest.raises(InvalidInput) as error:
        scenario.batch(operator)
    assert list(error.value.errors["guides"]) == ["Guia 00000001: falta o CBO-S do profissional."]
    with scenario.clinic.as_system():
        Guide.objects.update(council_number="", council_code="")
        professional_id = Guide.objects.get().professional_id
        Guide.objects.update(professional_id=None)
    with pytest.raises(InvalidInput) as error:
        scenario.batch(operator)
    assert list(error.value.errors["guides"]) == ["Guia 00000001: falta o conselho do profissional."]
    with scenario.clinic.as_system():
        Guide.objects.update(professional_id=professional_id)
    with scenario.as_finance() as actor:
        InsuranceService().set_cbos(actor=actor, professional_id=scenario.professional.sysid, cbos="225125")
        with pytest.raises(InvalidInput):
            InsuranceService().set_cbos(actor=actor, professional_id=scenario.professional.sysid, cbos="123456")
    assert scenario.batch(operator).guide_count == 1


def test_the_batch_asks_a_kind_of_care_of_the_schema(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("exam")
    for value in ("05", "23", ""):  # 05 only in a comment of the XSD; 23 has no label there
        with pytest.raises(InvalidInput) as error:
            scenario.batch(operator, "sadt", service_type=value)
        assert set(error.value.errors) == {"service_type"}
    with pytest.raises(InvalidInput):
        scenario.batch(operator, "consultation", consultation_type="5")


def test_another_organization_and_a_reader_cannot_reach_the_batch(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("cons")
    made = scenario.batch(operator)
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InsuranceService().batch_file(actor=actor, batch_id=made.sysid)
        with pytest.raises(NotFound):
            InsuranceService().batch(actor=actor, batch_id=made.sysid)
    with clinic.as_user(scenario.side.reception) as actor:
        assert InsuranceService().batch(actor=actor, batch_id=made.sysid).batch.guide_count == 1
        with pytest.raises(Forbidden):
            InsuranceService().batch_file(actor=actor, batch_id=made.sysid)
        with pytest.raises(Forbidden):
            InsuranceService().build_batch(
                actor=actor,
                operator_id=operator.sysid,
                kind="consultation",
                period_start=made.period_start,
                period_end=made.period_end,
                consultation_type="1",
                idempotency_key="r",
            )
    with clinic.as_user(scenario.side.doctor) as actor:
        with pytest.raises(NotFound):
            InsuranceService().batch_file(actor=actor, batch_id=made.sysid)


def _client(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_the_batch_is_built_and_downloaded_from_the_pages(scenario):
    operator = scenario.priced()
    scenario.billing()
    scenario.visit("cons")
    day = setup.next_monday()
    org = scenario.clinic.org_a.pk
    finance = _client(scenario.side.finance)
    text = finance.get(reverse("med_insurance:batches", args=(org,))).content.decode()
    assert "Nenhum lote montado." in text and "Montar e fechar o lote" in text
    response = finance.post(
        reverse("med_insurance:batches", args=(org,)),
        {
            "operator": str(operator.sysid),
            "kind": "consultation",
            "period_start": (day.replace(day=1)).isoformat(),
            "period_end": day.isoformat(),
            "consultation_type": "1",
            "service_type": "",
            "idempotency_key": "page-1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Lote 000001 fechado com 1 guia(s)." in text and "Baixar o XML" in text
    batch_id = response.context["detail"].batch.sysid
    target = reverse("med_insurance:batch_file", args=(org, batch_id))
    found = finance.get(target)
    assert found.status_code == 200
    assert found["Content-Disposition"] == 'attachment; filename="tiss-lote-000001-ans-123456.xml"'
    assert "no-store" in found["Cache-Control"]
    validation.validate(found.content)
    reception = _client(scenario.side.reception)
    assert reception.get(target).status_code == 404
    text = reception.get(reverse("med_insurance:batch", args=(org, batch_id))).content.decode()
    assert "Baixar o XML" not in text and "Cancelar o lote" not in text and "Maria Paciente" in text


def test_the_billing_page_keeps_the_clinic_and_the_cbos(scenario):
    org = scenario.clinic.org_a.pk
    finance = _client(scenario.side.finance)
    target = reverse("med_insurance:billing", args=(org,))
    with scenario.as_finance() as actor:
        book = InsuranceService().book(actor=actor)
    response = finance.post(
        target,
        {
            "action": "provider",
            "name": "Clínica Boa Saúde",
            "cnpj": "11.444.777/0001-61",
            "cnes": "1234567",
            "expected_revision": book.revision,
        },
        follow=True,
    )
    assert "Dados do faturamento salvos." in response.content.decode()
    response = finance.post(
        target,
        {"action": "cbos", "professional_id": str(scenario.professional.sysid), "cbos": "225125"},
        follow=True,
    )
    text = response.content.decode()
    assert "CBO-S salvo." in text and "Médico clínico" in text
    with scenario.as_finance() as actor:
        (code,) = InsuranceService().professional_codes(actor=actor)
        assert InsuranceService().book(actor=actor).cnes == "1234567"
    assert code.cbos == "225125"
    assert _client(scenario.side.reception).post(target, {"action": "cbos"}).status_code == 404


def test_a_batch_the_schema_refuses_says_why_in_portuguese_without_the_value(scenario):
    from ..tiss import domains

    operator = scenario.priced()
    scenario.visit("cons")
    accepted = {**domains.cbos(), "999990": "Fora do esquema"}
    with mock.patch.object(domains, "cbos", return_value=accepted):
        scenario.billing(cbos="999990")
        with pytest.raises(InvalidInput) as error:
            scenario.batch(operator)
    (text,) = error.value.errors["xml"]
    assert text == "Linha 2: CBOS: o valor não segue a regra enumeration do esquema"  # line 1: the declaration
    assert "999990" not in text
