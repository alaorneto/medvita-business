"""The eligibility request and the reading of the operator's answer, without a database (#111, ADR 6)."""

from __future__ import annotations

import hashlib
from datetime import date, datetime

import pytest
from lxml import etree

from ..tiss import eligibility, validation
from ..tiss.batch import leaf_text
from . import eligibility_xml as xml

ANS_NS = {"ans": validation.NAMESPACE, "soap": eligibility.SOAP}


def request(**values):
    data = {
        "transaction": "5d0b7c1e6a35",
        "sent_at": datetime(2026, 12, 21, 10, 5, 3),
        "operator_ans": "123456",
        "provider_code": "",
        "provider_cnpj": "11444777000161",
        "login": "clinica",
        "password": "s3gredo-da-clinica",
        "card_number": "0001234567890",
        "card_valid_until": None,
    } | values
    return eligibility.request(eligibility.EligibilityRequest(**data))


def read(content, card="0001234567890"):
    return eligibility.read(content, operator_ans="123456", card_number=card)


def test_the_request_follows_the_webservice_schema_with_the_md5_of_the_password():
    content = request()
    root = etree.fromstring(content)
    message = root.find("soap:Body/ans:pedidoElegibilidadeWS", ANS_NS)
    validation.check(message, validation.WS_SCHEMA)
    text = content.decode("iso-8859-1")
    assert "s3gredo-da-clinica" not in text
    assert message.findtext("ans:cabecalho/ans:loginSenhaPrestador/ans:senhaPrestador", namespaces=ANS_NS) == (
        hashlib.md5(b"s3gredo-da-clinica", usedforsecurity=False).hexdigest()
    )
    assert message.findtext("ans:cabecalho/ans:identificacaoTransacao/ans:tipoTransacao", namespaces=ANS_NS) == (
        "VERIFICA_ELEGIBILIDADE"
    )
    assert message.findtext("ans:pedidoElegibilidade/ans:numeroCarteira", namespaces=ANS_NS) == "0001234567890"
    assert message.findtext("ans:pedidoElegibilidade/ans:dadosPrestador/ans:cnpjContratado", namespaces=ANS_NS) == (
        "11444777000161"
    )
    expected = hashlib.md5(leaf_text(message).encode("ascii"), usedforsecurity=False).hexdigest()
    assert message.findtext("ans:hash", namespaces=ANS_NS) == expected


def test_the_code_at_the_operator_identifies_the_clinic_when_there_is_one():
    message = etree.fromstring(request(provider_code="PREST01", card_valid_until=date(2027, 1, 31)))
    asked = message.find("soap:Body/ans:pedidoElegibilidadeWS/ans:pedidoElegibilidade", ANS_NS)
    assert asked.findtext("ans:dadosPrestador/ans:codigoPrestadorNaOperadora", namespaces=ANS_NS) == "PREST01"
    assert asked.findtext("ans:validadeCarteira", namespaces=ANS_NS) == "2027-01-31"


def test_a_value_outside_the_schema_is_never_sent():
    with pytest.raises(validation.TissXmlError):
        request(operator_ans="12")


def test_an_eligible_card_with_its_validity():
    assert read(xml.answer()) == eligibility.EligibilityAnswer("eligible", (), date(2027, 6, 30))


def test_a_denied_card_keeps_the_tiss_codes():
    found = read(xml.answer(eligible=False, denials=("1001", "1013")))
    assert (found.status, found.codes) == ("not_eligible", ("1001", "1013"))


@pytest.mark.parametrize(
    "content, code",
    [
        (xml.answer(refused="1001"), "1001"),
        (xml.answer(failure="1002"), "1002"),
        (xml.fault("LoginInvalido"), "LoginInvalido"),
        (xml.fault("HashInvalido", soap=False), "HashInvalido"),
    ],
)
def test_a_refusal_of_the_message_is_final(content, code):
    assert read(content) == eligibility.EligibilityAnswer("refused", (code,))


def test_the_operators_own_error_is_tried_again():
    with pytest.raises(eligibility.Unreadable) as error:
        read(xml.fault("ErroInesperadoServidor"))
    assert error.value.retry


@pytest.mark.parametrize(
    "content, reason",
    [
        (xml.answer(card="0009999999999"), "other_card"),
        (xml.answer(ans="654321"), "other_card"),
        (b"<a/>", "invalid_answer"),
        (b"<?xml version='1.0'?><!DOCTYPE a [<!ENTITY x 'y'>]><a>&x;</a>", "invalid_answer"),
        (b"not xml", "invalid_answer"),
        (xml.ENVELOPE.format(body="<ans:respostaElegibilidadeWS/>").encode(), "invalid_answer"),
    ],
)
def test_an_answer_that_is_not_one_for_this_card_is_unreadable(content, reason):
    with pytest.raises(eligibility.Unreadable) as error:
        read(content)
    assert (error.value.reason, error.value.retry) == (reason, False)


def test_the_beneficiarys_name_is_never_read():
    assert "BENEFICIARIO" not in repr(read(xml.answer()))
