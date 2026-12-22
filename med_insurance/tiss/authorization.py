"""The prior authorization by the operator's TISS 04.03.00 webservice: request, situation, answer (#241, ADR 11).

Pure: ``request`` writes the ``solicitacaoProcedimentoWS`` of one procedure as an SP/SADT request
guide (``solicitacaoSP-SADT``), ``status_request`` the ``solicitacaoStatusAutorizacaoWS`` of the same
guide, and ``read`` takes either answer (both are a ``ct_situacaoAutorizacao``) as untrusted bytes.

The clinical indication is health data and optional in the schema: it is written only when the
caller gives one, which only the professional of the appointment can (ADR 11). Of the answer only
the situation, the operator's guide number, the ``senha`` with its dates and the codes of the denial
are kept: never the beneficiary's name nor the operator's free text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import domains, envelope
from .batch import ascii_text
from .envelope import Sender, Unreadable

REQUEST_ANSWER = "autorizacaoProcedimentoWS"
STATUS_ANSWER = "situacaoAutorizacaoWS"
_BODIES = {REQUEST_ANSWER: "autorizacaoProcedimento", STATUS_ANSWER: "situacaoAutorizacao"}

APPROVED = "approved"
ANALYSIS = "analysis"
JUSTIFICATION = "justification"
DOCUMENTS = "documents"
DENIED = "denied"
CANCELLED = "cancelled"
REFUSED = "refused"
# ``dm_statusSolicitacao``; "7" (partly authorized) depends on the procedure's own quantity.
_SITUATIONS = {
    "1": APPROVED,
    "2": ANALYSIS,
    "3": DENIED,
    "4": JUSTIFICATION,
    "5": DOCUMENTS,
    "6": CANCELLED,
}
_PARTLY = "7"
PRIOR = "1"  # dm_etapasAutorizacao: solicitação de autorização prévia
INDICATION_MAX = 500  # st_texto500


@dataclass(frozen=True, slots=True)
class GuideKey:
    """What names the request at the operator: the clinic's guide number and the card."""

    number: str
    card_number: str


@dataclass(frozen=True, slots=True)
class ProcedureRequest:
    """One procedure asked for, by whom, on which day."""

    guide: GuideKey
    provider_name: str
    professional_name: str
    council_code: str
    council_number: str
    council_uf: str  # IBGE code (dm_UF)
    cbos: str
    asked_on: date
    procedure_code: str
    procedure_term: str
    # Never in a repr: health data.
    indication: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class AuthorizationAnswer:
    """The operator's answer: the situation and, when authorized, the code (``senha``) and its dates."""

    status: str
    codes: tuple[str, ...] = ()
    operator_guide_number: str = ""
    authorization_code: str = ""
    authorized_on: date | None = None
    valid_until: date | None = None


def _beneficiary(parent, guide: GuideKey) -> None:
    node = envelope.add(parent, "dadosBeneficiario")
    envelope.add(node, "numeroCarteira", guide.card_number[:20])
    envelope.add(node, "atendimentoRN", "N")


def _identification(parent, name: str, sender: Sender, guide: GuideKey) -> None:
    node = envelope.add(parent, name)
    envelope.add(node, "registroANS", sender.operator_ans)
    envelope.add(node, "numeroGuiaPrestador", guide.number)


def request(sender: Sender, data: ProcedureRequest) -> bytes:
    """The SOAP envelope of the ``solicitacaoProcedimentoWS``, checked by the schema."""
    message = envelope.Message("solicitacaoProcedimentoWS", "SOLICITACAO_PROCEDIMENTOS", sender)
    guide = envelope.add(envelope.add(message.element, "solicitacaoProcedimento"), "solicitacaoSP-SADT")
    _identification(guide, "cabecalhoSolicitacao", sender, data.guide)
    envelope.add(guide, "tipoEtapaAutorizacao", PRIOR)
    _beneficiary(guide, data.guide)
    requester = envelope.add(guide, "dadosSolicitante")
    envelope.contracted(envelope.add(requester, "contratadoSolicitante"), sender)
    envelope.add(requester, "nomeContratadoSolicitante", data.provider_name[:70])
    professional = envelope.add(requester, "profissionalSolicitante")
    if data.professional_name:
        envelope.add(professional, "nomeProfissional", data.professional_name[:70])
    envelope.add(professional, "conselhoProfissional", data.council_code)
    envelope.add(professional, "numeroConselhoProfissional", data.council_number)
    envelope.add(professional, "UF", data.council_uf)
    envelope.add(professional, "CBOS", data.cbos)
    envelope.add(guide, "caraterAtendimento", domains.ELECTIVE)
    envelope.add(guide, "dataSolicitacao", data.asked_on.isoformat())
    indication = ascii_text(data.indication)[:INDICATION_MAX]
    if indication:
        envelope.add(guide, "indicacaoClinica", indication)
    asked = envelope.add(guide, "procedimentosSolicitados")
    procedure = envelope.add(asked, "procedimento")
    envelope.add(procedure, "codigoTabela", domains.TUSS_PROCEDURES_TABLE)
    envelope.add(procedure, "codigoProcedimento", data.procedure_code)
    envelope.add(procedure, "descricaoProcedimento", ascii_text(data.procedure_term)[:150])
    envelope.add(asked, "quantidadeSolicitada", "1")
    return message.finish()


def status_request(sender: Sender, guide: GuideKey) -> bytes:
    """The SOAP envelope of the ``solicitacaoStatusAutorizacaoWS`` of a guide already asked for."""
    message = envelope.Message("solicitacaoStatusAutorizacaoWS", "SOLICITA_STATUS_AUTORIZACAO", sender)
    asked = envelope.add(message.element, "solicitacaoStatusAutorizacao")
    _identification(asked, "identificacaoSolicitacao", sender, guide)
    _beneficiary(asked, guide)
    envelope.contracted(envelope.add(asked, "dadosContratado"), sender)
    return message.finish()


def read(content: bytes, name: str, *, operator_ans: str, guide: GuideKey, procedure_code: str) -> AuthorizationAnswer:
    """The operator's answer ``name`` about ``guide``; ``Unreadable`` when it is not one.

    A ``tissFault``, a ``falhaNegocio`` or a ``mensagemErro`` is a refusal with its code. The answer
    must come from the operator and be of the guide and card asked. "Partly authorized" is an
    approval only when the procedure itself has a quantity authorized.
    """
    try:
        answer = envelope.open_answer(content, name)
    except envelope.Refused as error:
        return AuthorizationAnswer(REFUSED, (error.code,))
    if envelope.text(answer, "ans:cabecalho/ans:origem/ans:registroANS") != operator_ans:
        raise Unreadable("other_operator")
    body = envelope.child(answer, _BODIES[name])
    refused = envelope.text(body, "ans:mensagemErro/ans:codigoGlosa")
    if refused:
        return AuthorizationAnswer(REFUSED, (refused,))
    service = envelope.child(body, "autorizacaoServico")
    if service is None:
        raise Unreadable("invalid_answer")
    data = envelope.child(service, "dadosAutorizacao")
    same_guide = envelope.text(data, "ans:numeroGuiaPrestador") == ascii_text(guide.number)
    if not same_guide or envelope.text(service, "ans:dadosBeneficiario/ans:numeroCarteira") != ascii_text(
        guide.card_number[:20]
    ):
        raise Unreadable("other_guide")
    situation = envelope.text(service, "ans:statusSolicitacao")
    codes = envelope.texts(service, "ans:motivosNegativa/ans:codigoGlosa") + envelope.texts(
        service,
        "ans:servicosAutorizados/ans:servicoAutorizado/ans:motivosNegativa/ans:motivoNegativa/ans:codigoGlosa",
    )
    codes = tuple(dict.fromkeys(codes))[:5]
    if situation == _PARTLY:
        status = APPROVED if _authorized_quantity(service, procedure_code) else DENIED
    else:
        status = _SITUATIONS[situation]
    approved = status == APPROVED
    return AuthorizationAnswer(
        status,
        () if approved else codes,
        envelope.text(data, "ans:numeroGuiaOperadora"),
        envelope.text(data, "ans:senha") if approved else "",
        envelope.day(envelope.text(data, "ans:dataAutorizacao")) if approved else None,
        envelope.day(envelope.text(data, "ans:dataValidadeSenha")) if approved else None,
    )


def _authorized_quantity(service, procedure_code: str) -> int:
    services = envelope.child(service, "servicosAutorizados")
    total = 0
    for item in services if services is not None else ():
        if envelope.text(item, "ans:procedimento/ans:codigoProcedimento") == procedure_code:
            total += int(envelope.text(item, "ans:quantidadeAutorizada") or 0)
    return total


__all__ = [
    "INDICATION_MAX",
    "REQUEST_ANSWER",
    "STATUS_ANSWER",
    "AuthorizationAnswer",
    "GuideKey",
    "ProcedureRequest",
    "read",
    "request",
    "status_request",
]
