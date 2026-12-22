"""The SOAP 1.1 envelope of the operator's TISS 04.03.00 webservice, shared by its operations (#111, #241, ADR 6).

``Message`` writes one ``document/literal`` message: the header every operation carries (the
transaction, the clinic as the operator knows it, the operator and ``loginSenhaPrestador``), the body
the operation fills and the hash, checked by the webservice schema before it goes. ``open_answer``
takes the operator's answer as untrusted bytes (the reader of ``validation.parse``: no DOCTYPE,
entity nor network) and gives the element of the answer, or says why there is none.

The password goes as the TISS asks, the MD5 of the password in lowercase hex (Componente
Organizacional, item 147). The MD5 does not protect it: the TLS does. Neither the password nor its
MD5 is ever put in an error, a log or an event; the envelope goes only to the backend.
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
# The operator's ``tissFault`` that is its own failure, not the message's: the job tries again.
RETRY_FAULTS = frozenset({"ErroInesperadoServidor"})


class Unreadable(Exception):
    """The answer is not a TISS answer to this request; ``retry`` when it looks like the operator's own failure."""

    def __init__(self, reason: str, *, retry: bool = False) -> None:
        self.reason = reason
        self.retry = retry
        super().__init__(reason)


class Refused(Exception):
    """The operator refused the message (``tissFault`` or ``falhaNegocio``), with its code: final."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class Sender:
    """What every message says of who sends it and to whom."""

    transaction: str  # sequencialTransacao, up to 12 characters, unique per request
    sent_at: datetime  # in the clinic's clock
    operator_ans: str
    provider_code: str  # codigoPrestadorNaOperadora; empty: the CNPJ identifies the clinic
    provider_cnpj: str
    login: str
    password: str


def add(parent: etree._Element, name: str, text: str | None = None) -> etree._Element:
    child = etree.SubElement(parent, _ANS + name)
    if text is not None:
        child.text = ascii_text(text)
    return child


def contracted(parent: etree._Element, sender: Sender) -> None:
    """``ct_contratadoDados``: the clinic's code at the operator, else its CNPJ."""
    if sender.provider_code:
        add(parent, "codigoPrestadorNaOperadora", sender.provider_code)
    else:
        add(parent, "cnpjContratado", sender.provider_cnpj)


def password_digest(password: str) -> str:
    """``senhaPrestador``: the MD5 of the password, lowercase hex (32 characters)."""
    return hashlib.md5(password.encode("utf-8"), usedforsecurity=False).hexdigest()


class Message:
    """One message being written: ``element`` is the operation's own, after the header."""

    def __init__(self, name: str, transaction_type: str, sender: Sender) -> None:
        self._envelope = etree.Element(_SOAP + "Envelope", nsmap={"soapenv": SOAP, "ans": NAMESPACE})
        body = etree.SubElement(self._envelope, _SOAP + "Body")
        self.element = etree.SubElement(body, _ANS + name)
        header = add(self.element, "cabecalho")
        transaction = add(header, "identificacaoTransacao")
        add(transaction, "tipoTransacao", transaction_type)
        add(transaction, "sequencialTransacao", sender.transaction[:12])
        add(transaction, "dataRegistroTransacao", sender.sent_at.date().isoformat())
        clock = sender.sent_at.time().replace(microsecond=0, tzinfo=None)
        add(transaction, "horaRegistroTransacao", clock.isoformat())
        origin = add(add(header, "origem"), "identificacaoPrestador")
        if sender.provider_code:
            add(origin, "codigoPrestadorNaOperadora", sender.provider_code)
        else:
            add(origin, "CNPJ", sender.provider_cnpj)
        add(add(header, "destino"), "registroANS", sender.operator_ans)
        add(header, "Padrao", VERSION)
        login = add(header, "loginSenhaPrestador")
        add(login, "loginPrestador", sender.login[:20])
        add(login, "senhaPrestador", password_digest(sender.password))

    def finish(self) -> bytes:
        """The envelope with the hash, in ISO-8859-1; ``TissXmlError`` when the schema refuses the message."""
        digest = add(self.element, "hash")
        digest.text = hashlib.md5(leaf_text(self.element).encode("ascii"), usedforsecurity=False).hexdigest()
        check(self.element, WS_SCHEMA)
        return etree.tostring(self._envelope, xml_declaration=True, encoding="ISO-8859-1")


def text(node: etree._Element | None, path: str) -> str:
    found = node.find(path, {"ans": NAMESPACE}) if node is not None else None
    return (found.text or "").strip() if found is not None else ""


def texts(node: etree._Element, path: str) -> tuple[str, ...]:
    values = ((item.text or "").strip() for item in node.iterfind(path, {"ans": NAMESPACE}))
    return tuple(value for value in values if value)


def day(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def child(node: etree._Element | None, name: str) -> etree._Element | None:
    return node.find(_ANS + name) if node is not None else None


def open_answer(content: bytes, name: str) -> etree._Element:
    """The element ``name`` of the operator's answer, valid by the webservice schema.

    ``Refused`` for a ``tissFault`` (in the body or in a SOAP fault) or a ``falhaNegocio`` in the
    header; ``Unreadable`` for anything that is not the answer, to be tried again when it is the
    operator's own unexpected error or a SOAP fault without a TISS code.
    """
    try:
        root = parse(content).getroot()
    except TissXmlError:
        raise Unreadable("invalid_answer") from None
    body = root.find(_SOAP + "Body") if root.tag == _SOAP + "Envelope" else None
    if body is None:
        raise Unreadable("invalid_answer")
    fault = next(iter(body.iter(_ANS + "tissFault")), None)
    if fault is not None:
        code = (fault.text or "").strip()
        if code in RETRY_FAULTS:
            raise Unreadable("operator_error", retry=True)
        raise Refused(code[:40] or "fault")
    if body.find(_SOAP + "Fault") is not None:
        raise Unreadable("soap_fault", retry=True)
    answer = body.find(_ANS + name)
    if answer is None:
        raise Unreadable("invalid_answer")
    try:
        check(answer, WS_SCHEMA)
    except TissXmlError as error:
        raise Unreadable("invalid_answer") from error
    failure = text(answer, "ans:cabecalho/ans:falhaNegocio")
    if failure:
        raise Refused(failure)
    return answer
