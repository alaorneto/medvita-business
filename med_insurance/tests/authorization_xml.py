"""Operator answers to the prior authorization, as SOAP envelopes, for the tests (#241).

``answer`` writes the same ``ct_situacaoAutorizacao`` for both operations; ``guide_of`` reads the
clinic's guide number in a message, as an operator does. Only test data: the beneficiary's name and
the operator's free text are placeholders the app never keeps.
"""

from __future__ import annotations

import re

from .eligibility_xml import ENVELOPE

FREE_TEXT = "TEXTO LIVRE DA OPERADORA"
_NAMES = {
    "request": ("autorizacaoProcedimentoWS", "autorizacaoProcedimento", "RESPOSTA_SOLICITACAO"),
    "status": ("situacaoAutorizacaoWS", "situacaoAutorizacao", "STATUS_AUTORIZACAO"),
}


def _tag(name: str, value: str) -> str:
    return f"<ans:{name}>{value}</ans:{name}>" if value else ""


def guide_of(message: bytes) -> str:
    return re.search(rb"<ans:numeroGuiaPrestador>([^<]+)<", message).group(1).decode("ascii")


def answer(
    operation: str = "request",
    *,
    guide: str = "00000001",
    card: str = "0001234567890",
    ans: str = "123456",
    status: str = "1",
    code_given: str = "SENHA123",
    authorized_on: str = "2026-12-21",
    valid_until: str = "2027-03-31",
    operator_guide: str = "OP-778899",
    denials: tuple[str, ...] = (),
    code: str = "10101012",
    quantity: int | None = None,
    refused: str = "",
    failure: str = "",
) -> bytes:
    """The operator's answer: the situation of the guide, or ``refused`` (``mensagemErro``), or ``failure``."""
    outer, inner, transaction = _NAMES[operation]
    header = (
        "<ans:cabecalho><ans:identificacaoTransacao>"
        f"<ans:tipoTransacao>{transaction}</ans:tipoTransacao>"
        "<ans:sequencialTransacao>900002</ans:sequencialTransacao>"
        "<ans:dataRegistroTransacao>2026-12-21</ans:dataRegistroTransacao>"
        "<ans:horaRegistroTransacao>10:00:00</ans:horaRegistroTransacao>"
        f"</ans:identificacaoTransacao>{_tag('falhaNegocio', failure)}"
        f"<ans:origem><ans:registroANS>{ans}</ans:registroANS></ans:origem>"
        "<ans:destino><ans:identificacaoPrestador><ans:CNPJ>11444777000161</ans:CNPJ></ans:identificacaoPrestador>"
        "</ans:destino><ans:Padrao>4.03.00</ans:Padrao></ans:cabecalho>"
    )
    if refused:
        content = f"<ans:mensagemErro><ans:codigoGlosa>{refused}</ans:codigoGlosa></ans:mensagemErro>"
    else:
        reasons = "".join(_tag("codigoGlosa", item) for item in denials)
        services = ""
        if quantity is not None:
            services = (
                "<ans:servicosAutorizados><ans:servicoAutorizado><ans:sequencialItem>1</ans:sequencialItem>"
                f"<ans:procedimento><ans:codigoTabela>22</ans:codigoTabela>{_tag('codigoProcedimento', code)}"
                "<ans:descricaoProcedimento>PROCEDIMENTO</ans:descricaoProcedimento></ans:procedimento>"
                "<ans:quantidadeSolicitada>1</ans:quantidadeSolicitada>"
                f"<ans:quantidadeAutorizada>{quantity}</ans:quantidadeAutorizada>"
                "</ans:servicoAutorizado></ans:servicosAutorizados>"
            )
        content = (
            "<ans:autorizacaoServico><ans:dadosAutorizacao>"
            f"{_tag('numeroGuiaPrestador', guide)}{_tag('numeroGuiaOperadora', operator_guide)}"
            f"{_tag('dataAutorizacao', authorized_on)}{_tag('senha', code_given)}"
            f"{_tag('dataValidadeSenha', valid_until)}</ans:dadosAutorizacao>"
            "<ans:tipoEtapaAutorizacao>1</ans:tipoEtapaAutorizacao>"
            f"<ans:dadosBeneficiario>{_tag('numeroCarteira', card)}<ans:atendimentoRN>N</ans:atendimentoRN>"
            "</ans:dadosBeneficiario><ans:nomeBeneficiario>BENEFICIARIO DE TESTE</ans:nomeBeneficiario>"
            f"{_tag('statusSolicitacao', status)}{_tag('motivosNegativa', reasons)}{services}"
            f"{_tag('observacao', FREE_TEXT)}</ans:autorizacaoServico>"
        )
    body = f"<ans:{outer}>{header}<ans:{inner}>{content}</ans:{inner}><ans:hash>{'0' * 32}</ans:hash></ans:{outer}>"
    return ENVELOPE.format(body=body).encode("iso-8859-1")
