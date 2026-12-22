"""A statement of account analysis as an operator would send it (TISS 04.03.00), for the tests (#109).

Built here, by the schema's order, and not by the app's parser: the tests read it back with the app.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

from lxml import etree

NS = "http://www.ans.gov.br/padroes/tiss/schemas"


@dataclass
class Line:
    """A guide of the statement: its number, card, informed and released values and its glosas
    (``(item, value, reason)``; item 0 is a reason for the whole guide, with no value)."""

    number: str
    card: str = "0001234567890"
    informed: int = 15_000
    released: int = 15_000
    glosses: list[tuple[int, int, str]] = field(default_factory=list)
    situation: str = "3"
    performed_on: date = date(2026, 12, 7)
    procedure: str = "10101012"


def money(centavos: int) -> str:
    return f"{centavos // 100}.{centavos % 100:02d}"


def _add(parent, name, text=None):
    child = etree.SubElement(parent, f"{{{NS}}}{name}")
    if text is not None:
        child.text = text
    return child


def statement(
    lines: list[Line],
    *,
    number: str = "DEM-0001",
    ans: str = "123456",
    cnpj: str = "11222333000181",
    provider_cnpj: str = "11444777000161",
    batch: str = "000001",
    issued_on: date = date(2026, 12, 20),
    extra: int = 0,
) -> bytes:
    """The bytes of a ``DEMONSTRATIVO_ANALISE_CONTA`` message with one statement and one protocol.

    ``extra`` shifts the observation of the statement: the same number with other content.
    """
    root = etree.Element(f"{{{NS}}}mensagemTISS", nsmap={"ans": NS})
    head = _add(root, "cabecalho")
    ident = _add(head, "identificacaoTransacao")
    _add(ident, "tipoTransacao", "DEMONSTRATIVO_ANALISE_CONTA")
    _add(ident, "sequencialTransacao", "77")
    _add(ident, "dataRegistroTransacao", issued_on.isoformat())
    _add(ident, "horaRegistroTransacao", "09:00:00")
    _add(_add(head, "origem"), "registroANS", ans)
    _add(_add(_add(head, "destino"), "identificacaoPrestador"), "CNPJ", provider_cnpj)
    _add(head, "Padrao", "4.03.00")
    body = _add(_add(_add(root, "operadoraParaPrestador"), "demonstrativosRetorno"), "demonstrativoAnaliseConta")
    header = _add(body, "cabecalhoDemonstrativo")
    _add(header, "registroANS", ans)
    _add(header, "numeroDemonstrativo", number)
    _add(header, "nomeOperadora", "Saude Boa")
    _add(header, "numeroCNPJ", cnpj)
    _add(header, "dataEmissao", issued_on.isoformat())
    provider = _add(body, "dadosPrestador")
    _add(_add(provider, "dadosContratado"), "cnpjContratado", provider_cnpj)
    _add(provider, "CNES", "1234567")
    protocol = _add(_add(body, "dadosConta"), "dadosProtocolo")
    _add(protocol, "numeroLotePrestador", batch)
    _add(protocol, "numeroProtocolo", "P-1")
    _add(protocol, "dataProtocolo", issued_on.isoformat())
    _add(protocol, "situacaoProtocolo", "3")
    for line in lines:
        guide = _add(protocol, "relacaoGuias")
        _add(guide, "numeroGuiaPrestador", line.number)
        _add(guide, "numeroGuiaOperadora", f"OP{line.number}")
        _add(guide, "numeroCarteira", line.card)
        _add(guide, "dataInicioFat", line.performed_on.isoformat())
        for item, _, reason in line.glosses:
            if item == 0:
                _add(_add(guide, "motivoGlosaGuia"), "codigoGlosa", reason)
        _add(guide, "situacaoGuia", line.situation)
        detail = _add(guide, "detalhesGuia")
        _add(detail, "sequencialItem", "1")
        _add(detail, "dataRealizacao", line.performed_on.isoformat())
        procedure = _add(detail, "procedimento")
        _add(procedure, "codigoTabela", "22")
        _add(procedure, "codigoProcedimento", line.procedure)
        _add(procedure, "descricaoProcedimento", "Consulta")
        _add(detail, "valorInformado", money(line.informed))
        _add(detail, "qtdExecutada", "1.0000")
        _add(detail, "valorProcessado", money(line.informed))
        _add(detail, "valorLiberado", money(line.released))
        for item, value, reason in line.glosses:
            if item:
                gloss = _add(detail, "relacaoGlosa")
                _add(gloss, "valorGlosa", money(value))
                _add(gloss, "tipoGlosa", reason)
        _add(guide, "valorInformadoGuia", money(line.informed))
        _add(guide, "valorProcessadoGuia", money(line.informed))
        _add(guide, "valorLiberadoGuia", money(line.released))
        _add(guide, "valorGlosaGuia", money(line.informed - line.released))
    informed = sum(line.informed for line in lines)
    released = sum(line.released for line in lines)
    _add(protocol, "valorInformadoProtocolo", money(informed))
    _add(protocol, "valorProcessadoProtocolo", money(informed))
    _add(protocol, "valorLiberadoProtocolo", money(released))
    _add(protocol, "valorGlosaProtocolo", money(informed - released))
    _add(body, "valorInformadoGeral", money(informed))
    _add(body, "valorProcessadoGeral", money(informed))
    _add(body, "valorLiberadoGeral", money(released))
    _add(body, "valorGlosaGeral", money(informed - released))
    if extra:
        _add(body, "observacao", f"Reanalise {extra}")
    leaves = "".join(node.text or "" for node in root.iter() if len(node) == 0)
    _add(_add(root, "epilogo"), "hash", hashlib.md5(leaves.encode("iso-8859-1"), usedforsecurity=False).hexdigest())
    return etree.tostring(root, xml_declaration=True, encoding="ISO-8859-1")
