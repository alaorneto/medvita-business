"""The TISS 04.03.00 eligibility check by webservice: the request and the reading of the answer (#111, ADR 6).

Pure, like the batch: ``request`` writes the SOAP 1.1 envelope (``document/literal``) of a
``pedidoElegibilidadeWS``, validated by the webservice schema before it goes; ``read`` takes the
operator's answer as untrusted bytes (the reader of ``validation.parse``: no DOCTYPE, entity nor
network) and keeps only what the reception needs: eligible or not, the card's validity and the
codes of the denial (``dm_tipoGlosa``). The beneficiary's name the answer brings is never read.

The password goes as the TISS asks, the MD5 of the password in lowercase hex
(``loginSenhaPrestador``, Componente Organizacional, item 147). The MD5 does not protect it: the TLS
does. Neither the password nor its MD5 is ever put in an error, a log or an event; the envelope
goes only to the backend.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime

from lxml import etree

from .batch import ascii_text, leaf_text
from .validation import NAMESPACE, VERSION, WS_SCHEMA, TissXmlError, check, parse

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
_ANS = f"{{{NAMESPACE}}}"
_SOAP = f"{{{SOAP}}}"

ELIGIBLE = "eligible"
NOT_ELIGIBLE = "not_eligible"
REFUSED = "refused"
# The operator's ``tissFault`` that is its own failure, not the message's: the job tries again.
RETRY_FAULTS = frozenset({"ErroInesperadoServidor"})


@dataclass(frozen=True, slots=True)
class EligibilityRequest:
    """What the request writes: the transaction, the clinic as the operator knows it and the card."""

    transaction: str  # sequencialTransacao, up to 12 characters, unique per request
    sent_at: datetime  # in the clinic's clock
    operator_ans: str
    provider_code: str  # codigoPrestadorNaOperadora; empty: the CNPJ identifies the clinic
    provider_cnpj: str
    login: str
    password: str
    card_number: str
    card_valid_until: date | None


@dataclass(frozen=True, slots=True)
class EligibilityAnswer:
    """The answer: ``eligible``, ``not_eligible`` (with the denial codes) or ``refused`` (a ``tissFault``
    or a business failure of the message, with its code)."""

    status: str
    codes: tuple[str, ...] = ()
    card_valid_until: date | None = None


class Unreadable(Exception):
    """The answer is not a TISS answer to this request; ``retry`` when it looks like the operator's own failure."""

    def __init__(self, reason: str, *, retry: bool = False) -> None:
        self.reason = reason
        self.retry = retry
        super().__init__(reason)


def _add(parent: etree._Element, name: str, text: str | None = None) -> etree._Element:
    child = etree.SubElement(parent, _ANS + name)
    if text is not None:
        child.text = ascii_text(text)
    return child


def password_digest(password: str) -> str:
    """``senhaPrestador``: the MD5 of the password, lowercase hex (32 characters)."""
    return hashlib.md5(password.encode("utf-8"), usedforsecurity=False).hexdigest()


def request(data: EligibilityRequest) -> bytes:
    """The SOAP envelope of the ``pedidoElegibilidadeWS``, in ISO-8859-1, checked by the schema."""
    envelope = etree.Element(_SOAP + "Envelope", nsmap={"soapenv": SOAP, "ans": NAMESPACE})
    body = etree.SubElement(envelope, _SOAP + "Body")
    message = etree.SubElement(body, _ANS + "pedidoElegibilidadeWS")
    header = _add(message, "cabecalho")
    transaction = _add(header, "identificacaoTransacao")
    _add(transaction, "tipoTransacao", "VERIFICA_ELEGIBILIDADE")
    _add(transaction, "sequencialTransacao", data.transaction[:12])
    _add(transaction, "dataRegistroTransacao", data.sent_at.date().isoformat())
    _add(transaction, "horaRegistroTransacao", data.sent_at.time().replace(microsecond=0, tzinfo=None).isoformat())
    origin = _add(_add(header, "origem"), "identificacaoPrestador")
    if data.provider_code:
        _add(origin, "codigoPrestadorNaOperadora", data.provider_code)
    else:
        _add(origin, "CNPJ", data.provider_cnpj)
    _add(_add(header, "destino"), "registroANS", data.operator_ans)
    _add(header, "Padrao", VERSION)
    login = _add(header, "loginSenhaPrestador")
    _add(login, "loginPrestador", data.login[:20])
    _add(login, "senhaPrestador", password_digest(data.password))
    asked = _add(message, "pedidoElegibilidade")
    provider = _add(asked, "dadosPrestador")
    if data.provider_code:
        _add(provider, "codigoPrestadorNaOperadora", data.provider_code)
    else:
        _add(provider, "cnpjContratado", data.provider_cnpj)
    _add(asked, "numeroCarteira", data.card_number[:20])
    if data.card_valid_until is not None:
        _add(asked, "validadeCarteira", data.card_valid_until.isoformat())
    digest = _add(message, "hash")
    digest.text = hashlib.md5(leaf_text(message).encode("ascii"), usedforsecurity=False).hexdigest()
    check(message, WS_SCHEMA)
    return etree.tostring(envelope, xml_declaration=True, encoding="ISO-8859-1")


def _text(node: etree._Element | None, path: str) -> str:
    found = node.find(path, {"ans": NAMESPACE}) if node is not None else None
    return (found.text or "").strip() if found is not None else ""


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def read(content: bytes, *, operator_ans: str, card_number: str) -> EligibilityAnswer:
    """The operator's answer to the request of ``card_number``; ``Unreadable`` when it is not one.

    A ``tissFault`` (in the body or in a SOAP fault) is a refusal of the message, final, except the
    operator's own unexpected error, which is tried again. A ``falhaNegocio`` in the header or a
    ``codigoGlosa`` instead of the receipt is a refusal with that code. The receipt must be of the
    same operator and card.
    """
    try:
        tree = parse(content)
    except TissXmlError:
        raise Unreadable("invalid_answer") from None
    root = tree.getroot()
    if root.tag != _SOAP + "Envelope":
        raise Unreadable("invalid_answer")
    body = root.find(_SOAP + "Body")
    if body is None:
        raise Unreadable("invalid_answer")
    fault = next(iter(body.iter(_ANS + "tissFault")), None)
    if fault is not None:
        code = (fault.text or "").strip()
        if code in RETRY_FAULTS:
            raise Unreadable("operator_error", retry=True)
        return EligibilityAnswer(REFUSED, (code[:40] or "fault",))
    if body.find(_SOAP + "Fault") is not None:
        raise Unreadable("soap_fault", retry=True)
    answer = body.find(_ANS + "respostaElegibilidadeWS")
    if answer is None:
        raise Unreadable("invalid_answer")
    try:
        check(answer, WS_SCHEMA)
    except TissXmlError as error:
        raise Unreadable("invalid_answer") from error
    failure = _text(answer, "ans:cabecalho/ans:falhaNegocio")
    if failure:
        return EligibilityAnswer(REFUSED, (failure,))
    response = answer.find(_ANS + "respostaElegibilidade")
    refused = _text(response, "ans:codigoGlosa/ans:codigoGlosa")
    if refused:
        return EligibilityAnswer(REFUSED, (refused,))
    receipt = response.find(_ANS + "reciboElegibilidade") if response is not None else None
    if receipt is None:
        raise Unreadable("invalid_answer")
    if _text(receipt, "ans:registroANS") != operator_ans or _text(receipt, "ans:numeroCarteira") != card_number:
        raise Unreadable("other_card")
    valid_until = _day(_text(receipt, "ans:validadeCarteira"))
    if _text(receipt, "ans:respostaSolicitacao") == "S":
        return EligibilityAnswer(ELIGIBLE, (), valid_until)
    codes = tuple(
        (node.text or "").strip()
        for node in receipt.iterfind("ans:motivosNegativa/ans:motivoNegativa/ans:codigoGlosa", {"ans": NAMESPACE})
    )
    return EligibilityAnswer(NOT_ELIGIBLE, tuple(code for code in codes if code)[:5], valid_until)


__all__ = [
    "ELIGIBLE",
    "NOT_ELIGIBLE",
    "REFUSED",
    "EligibilityAnswer",
    "EligibilityRequest",
    "Unreadable",
    "password_digest",
    "read",
    "request",
]
