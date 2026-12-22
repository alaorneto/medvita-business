"""The authorization messages and the reading of the operator's answers, without a database (#241, ADR 11)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from lxml import etree

from ..tiss import authorization, envelope, validation
from . import authorization_xml as xml
from . import eligibility_xml

NS = {"ans": validation.NAMESPACE, "soap": envelope.SOAP}
SENDER = envelope.Sender(
    transaction="5d0b7c1e6a35",
    sent_at=datetime(2026, 12, 21, 10, 5, 3),
    operator_ans="123456",
    provider_code="",
    provider_cnpj="11444777000161",
    login="clinica",
    password="s3gredo-da-clinica",
)
GUIDE = authorization.GuideKey("00000001", "0001234567890")


def procedure(**values):
    data = {
        "guide": GUIDE,
        "provider_name": "Clínica Boa Saúde",
        "professional_name": "Dra. Ana",
        "council_code": "06",
        "council_number": "123456",
        "council_uf": "35",
        "cbos": "225125",
        "asked_on": date(2026, 12, 21),
        "procedure_code": "10101012",
        "procedure_term": "Consulta em consultório",
    } | values
    return authorization.ProcedureRequest(**data)


def body(content, name):
    message = etree.fromstring(content).find(f"soap:Body/ans:{name}", NS)
    validation.check(message, validation.WS_SCHEMA)
    return message


def read(content, operation="request", **values):
    name = authorization.REQUEST_ANSWER if operation == "request" else authorization.STATUS_ANSWER
    data = {"operator_ans": "123456", "guide": GUIDE, "procedure_code": "10101012"} | values
    return authorization.read(content, name, **data)


def test_the_request_follows_the_schema_and_has_no_indication_unless_given():
    content = authorization.request(SENDER, procedure())
    message = body(content, "solicitacaoProcedimentoWS")
    guide = message.find("ans:solicitacaoProcedimento/ans:solicitacaoSP-SADT", NS)
    assert guide.findtext("ans:cabecalhoSolicitacao/ans:numeroGuiaPrestador", namespaces=NS) == "00000001"
    assert guide.findtext("ans:tipoEtapaAutorizacao", namespaces=NS) == "1"
    assert guide.findtext("ans:procedimentosSolicitados/ans:procedimento/ans:codigoProcedimento", namespaces=NS) == (
        "10101012"
    )
    assert guide.find("ans:indicacaoClinica", NS) is None
    assert b"s3gredo-da-clinica" not in content


def test_the_indication_goes_when_given_and_never_in_a_repr():
    data = procedure(indication="Dor torácica há três dias")
    message = body(authorization.request(SENDER, data), "solicitacaoProcedimentoWS")
    assert message.findtext(".//ans:indicacaoClinica", namespaces=NS) == "Dor toracica ha tres dias"
    assert "torácica" not in repr(data)


def test_the_situation_request_names_the_same_guide_and_card():
    message = body(authorization.status_request(SENDER, GUIDE), "solicitacaoStatusAutorizacaoWS")
    assert message.findtext(".//ans:identificacaoSolicitacao/ans:numeroGuiaPrestador", namespaces=NS) == "00000001"
    assert message.findtext(".//ans:numeroCarteira", namespaces=NS) == "0001234567890"


@pytest.mark.parametrize("operation", ["request", "status"])
def test_an_approval_brings_the_code_and_its_dates_and_nothing_else(operation):
    found = read(xml.answer(operation), operation)
    assert found == authorization.AuthorizationAnswer(
        "approved", (), "OP-778899", "SENHA123", date(2026, 12, 21), date(2027, 3, 31)
    )
    assert xml.FREE_TEXT not in repr(found) and "BENEFICIARIO" not in repr(found)


@pytest.mark.parametrize(
    "status, expected",
    [("2", "analysis"), ("3", "denied"), ("4", "justification"), ("5", "documents"), ("6", "cancelled")],
)
def test_each_situation_of_the_tiss(status, expected):
    found = read(xml.answer(status=status, denials=("1013",) if status == "3" else ()))
    assert (found.status, found.authorization_code, found.valid_until) == (expected, "", None)
    assert found.codes == (("1013",) if status == "3" else ())


@pytest.mark.parametrize(
    "values, expected",
    [({"quantity": 1}, "approved"), ({"quantity": 0}, "denied"), ({"quantity": 1, "code": "40301630"}, "denied")],
)
def test_partly_authorized_depends_on_the_procedure_asked(values, expected):
    assert read(xml.answer(status="7", **values)).status == expected


@pytest.mark.parametrize(
    "content, code",
    [
        (xml.answer(refused="1001"), "1001"),
        (xml.answer(failure="1002"), "1002"),
        (eligibility_xml.fault("LoginInvalido"), "LoginInvalido"),
    ],
)
def test_a_refusal_of_the_message_keeps_its_code(content, code):
    assert read(content) == authorization.AuthorizationAnswer("refused", (code,))


@pytest.mark.parametrize(
    "content, reason",
    [
        (xml.answer(guide="00000009"), "other_guide"),
        (xml.answer(card="0009999999999"), "other_guide"),
        (xml.answer(ans="654321"), "other_operator"),
        (xml.answer("status"), "invalid_answer"),
        (xml.answer(status="9"), "invalid_answer"),
        (b"<html>erro</html>", "invalid_answer"),
    ],
)
def test_an_answer_that_is_not_of_this_request_is_not_read(content, reason):
    with pytest.raises(envelope.Unreadable) as error:
        read(content)
    assert (error.value.reason, error.value.retry) == (reason, False)
