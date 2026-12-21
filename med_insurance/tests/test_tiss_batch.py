"""The XML of each kind of guide, its hash and the TISS domains, with no database (#108)."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ElementTree
from datetime import date, time

import pytest

from ..tiss import batch, domains, validation

NS = "{http://www.ans.gov.br/padroes/tiss/schemas}"


def guide(number: str = "00000001", **values) -> batch.GuideData:
    data = {
        "number": number,
        "card_number": "0001234567890",
        "performed_on": date(2026, 12, 7),
        "procedure_code": "10101012",
        "procedure_term": "Consulta em consultório (no horário normal ou preestabelecido) & retorno <1>",
        "amount": 15_050,
        "professional_name": "Dra. Ana Lúcia",
        "council_code": "06",
        "council_number": "123456",
        "council_uf": "35",
        "cbos": "225125",
    } | values
    return batch.GuideData(**data)


def lot(kind: str = "consultation", guides=None, **values) -> batch.BatchData:
    data = {
        "number": "000001",
        "kind": kind,
        "operator_ans": "123456",
        "provider_code": "",
        "provider_cnpj": "11444777000161",
        "provider_name": "Clínica São José & Filhos",
        "cnes": "1234567",
        "transaction_date": date(2026, 12, 21),
        "transaction_time": time(10, 5, 3, 120),
        "consultation_type": "1" if kind == "consultation" else "",
        "service_type": "13" if kind == "sadt" else "",
        "guides": tuple(guides or (guide(), guide("00000002", amount=12_000))),
    } | values
    return batch.BatchData(**data)


@pytest.mark.parametrize("kind", ["consultation", "sadt"])
def test_each_kind_of_guide_passes_the_schema(kind):
    content = batch.build(lot(kind))
    validation.validate(content)
    root = ElementTree.fromstring(content)  # noqa: S314 - our own file, read apart from lxml
    name = "guiaConsulta" if kind == "consultation" else "guiaSP-SADT"
    assert len(root.findall(f".//{NS}{name}")) == 2
    assert root.findtext(f"{NS}cabecalho/{NS}identificacaoTransacao/{NS}horaRegistroTransacao") == "10:05:03"
    assert root.findtext(f"{NS}cabecalho/{NS}origem/{NS}identificacaoPrestador/{NS}CNPJ") == "11444777000161"


def test_the_code_at_the_operator_identifies_the_clinic_when_there_is_one():
    content = batch.build(lot(provider_code="PREST-0042"))
    validation.validate(content)
    root = ElementTree.fromstring(content)  # noqa: S314 - our own file, read apart from lxml
    assert root.findtext(f".//{NS}identificacaoPrestador/{NS}codigoPrestadorNaOperadora") == "PREST-0042"
    assert root.find(f".//{NS}contratadoExecutante/{NS}cnpjContratado") is None


def test_the_hash_is_the_md5_of_the_leaf_texts_and_reads_the_same_in_both_encodings():
    content = batch.build(lot("sadt"))
    assert content.isascii()
    root = ElementTree.fromstring(content)  # noqa: S314 - our own file, read apart from lxml
    written = root.findtext(f"{NS}epilogo/{NS}hash")
    leaves = [node.text or "" for node in root.iter() if len(node) == 0 and node.tag != f"{NS}hash"]
    text = "".join(leaves)
    assert (
        written
        == hashlib.md5(text.encode("iso-8859-1"), usedforsecurity=False).hexdigest()
        == hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()
    )
    assert "ENVIO_LOTE_GUIAS000001" in text and "Clinica Sao Jose e Filhos" in text
    assert batch.build(lot("sadt")) == content  # deterministic


def test_the_text_is_folded_to_plain_ascii():
    assert batch.ascii_text("Clínica São José & Filhos <ltda>") == "Clinica Sao Jose e Filhos ltda"
    assert batch.ascii_text("Ação  —  ºª") == "Acao oa"
    assert batch.money(15_050) == "150.50" and batch.money(5) == "0.05"


def test_a_batch_has_one_to_one_hundred_guides():
    with pytest.raises(ValueError):
        batch.build(lot(guides=[guide()] * 101))
    validation.validate(batch.build(lot(guides=[guide(f"{index:08d}") for index in range(1, 101)])))


def test_a_guide_out_of_the_schema_is_refused_with_its_line_and_element():
    content = batch.build(lot(guides=[guide(cbos="123456")]))
    with pytest.raises(validation.TissXmlError) as error:
        validation.validate(content)
    assert {issue.element for issue in error.value.issues} == {"CBOS"} and "123456" not in str(error.value)


def test_the_domains_come_from_the_schema():
    assert dict(domains.service_types()) == {
        "01": "Remoção",
        "02": "Pequena Cirurgia",
        "03": "Outras Terapias",
        "04": "Consulta",
        "08": "Quimioterapia",
        "09": "Radioterapia",
        "10": "Terapia Renal Substitutiva (TRS)",
        "13": "Pequenos atendimentos",
    }
    codes = domains.uf_codes()
    assert (codes["SP"], codes["RJ"], codes["DF"], len(codes)) == ("35", "33", "53", 28)
    labels = domains.cbos()
    assert labels["225125"] == "Médico clínico" and "999999" in labels and len(labels) > 150
