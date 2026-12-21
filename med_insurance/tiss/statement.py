"""The operator's statement of account analysis (``demonstrativoAnaliseConta``, TISS 04.03.00), read (#109).

``parse`` takes the bytes the person uploaded, validates them against the official schema
(``validation.validate``: no DOCTYPE, no entity, size limit, error without the value) and returns
what the app keeps of each statement of the message (up to 30): its number, the operator, the
provider it is addressed to, the totals and, per guide, the situation, the values and the glosas,
each with its TISS reason (``dm_tipoGlosa``). It is pure: no database, no actor.

A guide's glosa comes per item (``relacaoGlosa`` of ``detalhesGuia``, with value and reason) or for
the whole guide (``motivoGlosaGuia``, reason only); both are kept, the item ones with their value.
The digest of each statement is the SHA-256 of its canonical XML (C14N): the same statement sent
again has the same digest, a changed one does not.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils.translation import gettext
from lxml import etree

from .validation import NAMESPACE, Issue, TissXmlError, validate

KIND = "DEMONSTRATIVO_ANALISE_CONTA"
_NS = {"ans": NAMESPACE}


@dataclass(frozen=True, slots=True)
class GlossData:
    """A glosa: ``item`` is the ``sequencialItem`` (0 for the whole guide), ``amount`` in centavos."""

    item: int
    procedure_code: str
    code: str
    amount: int


@dataclass(frozen=True, slots=True)
class GuideResult:
    number: str  # numeroGuiaPrestador: the guide's number in this app
    operator_number: str
    card_number: str
    protocol: str
    situation: str  # dm_statusProtocolo
    informed: int
    processed: int
    released: int
    glossed: int
    glosses: tuple[GlossData, ...]


@dataclass(frozen=True, slots=True)
class StatementData:
    number: str
    operator_ans: str
    operator_cnpj: str
    issued_on: date
    provider: str  # the provider it is addressed to: code at the operator, CPF or CNPJ
    informed: int
    processed: int
    released: int
    glossed: int
    guides: tuple[GuideResult, ...]
    digest: str


def _text(node: etree._Element, path: str) -> str:
    return (node.findtext(path, default="", namespaces=_NS) or "").strip()


def _centavos(value: str) -> int:
    try:
        amount = Decimal(value or "0")
    except InvalidOperation:
        return 0
    return int((amount * 100).to_integral_value())


def _date(value: str) -> date:
    return date.fromisoformat(value)


def _first_child_text(node: etree._Element | None) -> str:
    if node is None:
        return ""
    for child in node:
        if isinstance(child.tag, str):
            return (child.text or "").strip()
    return ""


def _guide(node: etree._Element, protocol: str) -> GuideResult:
    glosses: list[GlossData] = []
    for reason in node.findall("ans:motivoGlosaGuia", _NS):
        glosses.append(GlossData(0, "", _text(reason, "ans:codigoGlosa"), 0))
    for detail in node.findall("ans:detalhesGuia", _NS):
        item = int(_text(detail, "ans:sequencialItem") or 0)
        code = _text(detail, "ans:procedimento/ans:codigoProcedimento")
        for gloss in detail.findall("ans:relacaoGlosa", _NS):
            glosses.append(
                GlossData(item, code, _text(gloss, "ans:tipoGlosa"), _centavos(_text(gloss, "ans:valorGlosa")))
            )
    informed = _centavos(_text(node, "ans:valorInformadoGuia"))
    released = _centavos(_text(node, "ans:valorLiberadoGuia"))
    written = _text(node, "ans:valorGlosaGuia")
    glossed = _centavos(written) if written else sum(gloss.amount for gloss in glosses)
    return GuideResult(
        number=_text(node, "ans:numeroGuiaPrestador"),
        operator_number=_text(node, "ans:numeroGuiaOperadora"),
        card_number=_text(node, "ans:numeroCarteira"),
        protocol=protocol,
        situation=_text(node, "ans:situacaoGuia"),
        informed=informed,
        processed=_centavos(_text(node, "ans:valorProcessadoGuia")),
        released=released,
        glossed=glossed,
        glosses=tuple(glosses),
    )


def _statement(node: etree._Element, provider: str) -> StatementData:
    header = node.find("ans:cabecalhoDemonstrativo", _NS)
    guides: list[GuideResult] = []
    for protocol in node.findall("ans:dadosConta/ans:dadosProtocolo", _NS):
        number = _text(protocol, "ans:numeroProtocolo")
        guides.extend(_guide(item, number) for item in protocol.findall("ans:relacaoGuias", _NS))
    written = _text(node, "ans:valorGlosaGeral")
    return StatementData(
        number=_text(header, "ans:numeroDemonstrativo"),
        operator_ans=_text(header, "ans:registroANS"),
        operator_cnpj=_text(header, "ans:numeroCNPJ"),
        issued_on=_date(_text(header, "ans:dataEmissao")),
        provider=_first_child_text(node.find("ans:dadosPrestador/ans:dadosContratado", _NS)) or provider,
        informed=_centavos(_text(node, "ans:valorInformadoGeral")),
        processed=_centavos(_text(node, "ans:valorProcessadoGeral")),
        released=_centavos(_text(node, "ans:valorLiberadoGeral")),
        glossed=_centavos(written) if written else sum(guide.glossed for guide in guides),
        guides=tuple(guides),
        digest=hashlib.sha256(etree.tostring(node, method="c14n")).hexdigest(),
    )


def parse(content: bytes) -> tuple[StatementData, ...]:
    """The statements of account analysis of a TISS message; ``TissXmlError`` if it is not one."""
    root = validate(content).getroot()
    kind = _text(root, "ans:cabecalho/ans:identificacaoTransacao/ans:tipoTransacao")
    nodes = root.findall("ans:operadoraParaPrestador/ans:demonstrativosRetorno/ans:demonstrativoAnaliseConta", _NS)
    if kind != KIND or not nodes:
        raise TissXmlError((Issue(0, "tipoTransacao", gettext("não é um demonstrativo de análise de conta")),))
    provider = _first_child_text(root.find("ans:cabecalho/ans:destino/ans:identificacaoPrestador", _NS))
    return tuple(_statement(node, provider) for node in nodes)
