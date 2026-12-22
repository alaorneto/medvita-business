"""Operator answers to the eligibility request, as SOAP envelopes, for the tests (#111).

Built with the TISS 04.03.00 elements the webservice schema asks; ``answer`` validates against it
by the app's reader. Only test data: the beneficiary's name is a placeholder the app never reads.
"""

from __future__ import annotations

import hashlib

ENVELOPE = (
    '<?xml version="1.0" encoding="ISO-8859-1"?>'
    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
    'xmlns:ans="http://www.ans.gov.br/padroes/tiss/schemas"><soapenv:Body>{body}</soapenv:Body></soapenv:Envelope>'
)


def _header(ans: str, failure: str = "") -> str:
    fault = f"<ans:falhaNegocio>{failure}</ans:falhaNegocio>" if failure else ""
    return (
        "<ans:cabecalho><ans:identificacaoTransacao>"
        "<ans:tipoTransacao>SITUACAO_ELEGIBILIDADE</ans:tipoTransacao>"
        "<ans:sequencialTransacao>900001</ans:sequencialTransacao>"
        "<ans:dataRegistroTransacao>2026-12-21</ans:dataRegistroTransacao>"
        "<ans:horaRegistroTransacao>10:00:00</ans:horaRegistroTransacao>"
        f"</ans:identificacaoTransacao>{fault}<ans:origem><ans:registroANS>{ans}</ans:registroANS></ans:origem>"
        "<ans:destino><ans:identificacaoPrestador><ans:CNPJ>11444777000161</ans:CNPJ></ans:identificacaoPrestador>"
        "</ans:destino><ans:Padrao>4.03.00</ans:Padrao></ans:cabecalho>"
    )


def answer(
    *,
    card: str = "0001234567890",
    ans: str = "123456",
    eligible: bool = True,
    valid_until: str = "2027-06-30",
    denials: tuple[str, ...] = (),
    refused: str = "",
    failure: str = "",
) -> bytes:
    """``respostaElegibilidadeWS``: the receipt (eligible or denied with ``denials``) or ``refused`` (codigoGlosa)."""
    if refused:
        response = f"<ans:codigoGlosa><ans:codigoGlosa>{refused}</ans:codigoGlosa></ans:codigoGlosa>"
    else:
        reasons = "".join(
            f"<ans:motivoNegativa><ans:codigoGlosa>{code}</ans:codigoGlosa></ans:motivoNegativa>" for code in denials
        )
        validity = f"<ans:validadeCarteira>{valid_until}</ans:validadeCarteira>" if valid_until else ""
        response = (
            "<ans:reciboElegibilidade>"
            f"<ans:registroANS>{ans}</ans:registroANS><ans:numeroCarteira>{card}</ans:numeroCarteira>"
            f"{validity}<ans:nomeBeneficiario>BENEFICIARIO DE TESTE</ans:nomeBeneficiario>"
            f"<ans:respostaSolicitacao>{'S' if eligible else 'N'}</ans:respostaSolicitacao>"
            + (f"<ans:motivosNegativa>{reasons}</ans:motivosNegativa>" if reasons else "")
            + "</ans:reciboElegibilidade>"
        )
    inner = f"{_header(ans, failure)}<ans:respostaElegibilidade>{response}</ans:respostaElegibilidade>"
    digest = hashlib.md5(b"x", usedforsecurity=False).hexdigest()
    body = f"<ans:respostaElegibilidadeWS>{inner}<ans:hash>{digest}</ans:hash></ans:respostaElegibilidadeWS>"
    return ENVELOPE.format(body=body).encode("iso-8859-1")


def fault(code: str = "LoginInvalido", *, soap: bool = True) -> bytes:
    """A ``tissFaultWS``, inside a SOAP fault (as HTTP 500) or alone in the body."""
    item = f"<ans:tissFaultWS><ans:tissFault>{code}</ans:tissFault></ans:tissFaultWS>"
    if soap:
        item = f"<soapenv:Fault><faultcode>soapenv:Client</faultcode><faultstring>TISS</faultstring><detail>{item}</detail></soapenv:Fault>"
    return ENVELOPE.format(body=item).encode("iso-8859-1")
