"""The TISS 04.03.00 eligibility check by webservice: the request and the reading of the answer (#111, ADR 6).

Pure, like the batch: ``request`` writes the ``pedidoElegibilidadeWS`` in the envelope of
``envelope.py``; ``read`` takes the operator's answer as untrusted bytes and keeps only what the
reception needs: eligible or not, the card's validity and the codes of the denial
(``dm_tipoGlosa``). The beneficiary's name the answer brings is never read.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from . import envelope
from .envelope import SOAP, Unreadable, password_digest

ELIGIBLE = "eligible"
NOT_ELIGIBLE = "not_eligible"
REFUSED = "refused"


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


def request(data: EligibilityRequest) -> bytes:
    """The SOAP envelope of the ``pedidoElegibilidadeWS``, in ISO-8859-1, checked by the schema."""
    sender = envelope.Sender(
        transaction=data.transaction,
        sent_at=data.sent_at,
        operator_ans=data.operator_ans,
        provider_code=data.provider_code,
        provider_cnpj=data.provider_cnpj,
        login=data.login,
        password=data.password,
    )
    message = envelope.Message("pedidoElegibilidadeWS", "VERIFICA_ELEGIBILIDADE", sender)
    asked = envelope.add(message.element, "pedidoElegibilidade")
    envelope.contracted(envelope.add(asked, "dadosPrestador"), sender)
    envelope.add(asked, "numeroCarteira", data.card_number[:20])
    if data.card_valid_until is not None:
        envelope.add(asked, "validadeCarteira", data.card_valid_until.isoformat())
    return message.finish()


def read(content: bytes, *, operator_ans: str, card_number: str) -> EligibilityAnswer:
    """The operator's answer to the request of ``card_number``; ``Unreadable`` when it is not one.

    A ``tissFault`` (in the body or in a SOAP fault) is a refusal of the message, final, except the
    operator's own unexpected error, which is tried again. A ``falhaNegocio`` in the header or a
    ``codigoGlosa`` instead of the receipt is a refusal with that code. The receipt must be of the
    same operator and card.
    """
    try:
        answer = envelope.open_answer(content, "respostaElegibilidadeWS")
    except envelope.Refused as error:
        return EligibilityAnswer(REFUSED, (error.code,))
    response = envelope.child(answer, "respostaElegibilidade")
    refused = envelope.text(response, "ans:codigoGlosa/ans:codigoGlosa")
    if refused:
        return EligibilityAnswer(REFUSED, (refused,))
    receipt = envelope.child(response, "reciboElegibilidade")
    if receipt is None:
        raise Unreadable("invalid_answer")
    same_operator = envelope.text(receipt, "ans:registroANS") == operator_ans
    if not same_operator or envelope.text(receipt, "ans:numeroCarteira") != card_number:
        raise Unreadable("other_card")
    valid_until = envelope.day(envelope.text(receipt, "ans:validadeCarteira"))
    if envelope.text(receipt, "ans:respostaSolicitacao") == "S":
        return EligibilityAnswer(ELIGIBLE, (), valid_until)
    codes = envelope.texts(receipt, "ans:motivosNegativa/ans:motivoNegativa/ans:codigoGlosa")
    return EligibilityAnswer(NOT_ELIGIBLE, codes[:5], valid_until)


__all__ = [
    "ELIGIBLE",
    "NOT_ELIGIBLE",
    "REFUSED",
    "SOAP",
    "EligibilityAnswer",
    "EligibilityRequest",
    "Unreadable",
    "password_digest",
    "read",
    "request",
]
