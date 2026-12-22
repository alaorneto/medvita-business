"""The XML of a TISS 04.03.00 batch of guides (``loteGuias``), from frozen data only (#108).

``build`` is pure: the same ``BatchData`` gives the same bytes, so the app keeps no copy of the file
and rebuilds it for each download, checking it against the SHA-256 recorded when the batch was
closed (ADR 7). The file is ISO-8859-1 with no indentation and no comments, and every text is folded
to plain ASCII (no accent, no ``&``, ``<`` nor ``>``): the escaped and the read text are the same, and
so is the hash, whether an operator reads the file as ISO-8859-1 or as UTF-8.

The hash (Componente Organizacional, item 148) is the MD5, in lowercase hex, of the texts of the leaf
elements concatenated in document order, the ``hash`` element itself excluded.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import date, time

from lxml import etree

from . import domains
from .validation import NAMESPACE, VERSION

MAX_GUIDES = 100
_ANS = f"{{{NAMESPACE}}}"


@dataclass(frozen=True, slots=True)
class GuideData:
    """What one guide of the batch writes: the guide's frozen copy and the professional's CBO-S."""

    number: str
    card_number: str
    performed_on: date
    procedure_code: str
    procedure_term: str
    amount: int  # centavos
    professional_name: str
    council_code: str
    council_number: str
    council_uf: str  # IBGE code (dm_UF)
    cbos: str
    # The operator's authorization (#241); empty, the guide writes nothing of it.
    operator_guide_number: str = ""
    authorized_on: date | None = None
    authorization_code: str = ""
    authorization_valid_until: date | None = None


@dataclass(frozen=True, slots=True)
class BatchData:
    """The batch's frozen header and its guides, all of one kind (``consultation`` or ``sadt``)."""

    number: str
    kind: str
    operator_ans: str
    provider_code: str  # codigoPrestadorNaOperadora; empty: the CNPJ identifies the provider
    provider_cnpj: str
    provider_name: str
    cnes: str
    transaction_date: date
    transaction_time: time
    consultation_type: str
    service_type: str
    guides: tuple[GuideData, ...]


def ascii_text(value: str) -> str:
    """Plain ASCII: accents folded, ``&`` as "e", ``<`` and ``>`` and any other character as a space."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(char for char in text if not unicodedata.combining(char)).replace("&", "e")
    text = "".join(char if 32 <= ord(char) < 127 and char not in "<>" else " " for char in text)
    return " ".join(text.split())


def money(centavos: int) -> str:
    return f"{centavos // 100}.{centavos % 100:02d}"


def _add(parent: etree._Element, name: str, text: str | None = None) -> etree._Element:
    child = etree.SubElement(parent, _ANS + name)
    if text is not None:
        child.text = ascii_text(text)
    return child


def _provider(parent: etree._Element, batch: BatchData, *, code: str, cnpj: str) -> None:
    """``ct_contratadoDados`` (or ``ct_prestadorIdentificacao``): the code at the operator, else the CNPJ."""
    if batch.provider_code:
        _add(parent, code, batch.provider_code)
    else:
        _add(parent, cnpj, batch.provider_cnpj)


def _professional(parent: etree._Element, name: str, guide: GuideData) -> None:
    node = _add(parent, name)
    if guide.professional_name:
        _add(node, "nomeProfissional", guide.professional_name[:70])
    _add(node, "conselhoProfissional", guide.council_code)
    _add(node, "numeroConselhoProfissional", guide.council_number)
    _add(node, "UF", guide.council_uf)
    _add(node, "CBOS", guide.cbos)


def _beneficiary(parent: etree._Element, guide: GuideData) -> None:
    node = _add(parent, "dadosBeneficiario")
    _add(node, "numeroCarteira", guide.card_number)
    _add(node, "atendimentoRN", "N")


def _consultation(parent: etree._Element, batch: BatchData, guide: GuideData) -> None:
    node = _add(parent, "guiaConsulta")
    header = _add(node, "cabecalhoConsulta")
    _add(header, "registroANS", batch.operator_ans)
    _add(header, "numeroGuiaPrestador", guide.number)
    # The consultation guide has the operator's number and no place for the password.
    if guide.operator_guide_number:
        _add(node, "numeroGuiaOperadora", guide.operator_guide_number)
    _beneficiary(node, guide)
    executor = _add(node, "contratadoExecutante")
    _provider(executor, batch, code="codigoPrestadorNaOperadora", cnpj="cnpjContratado")
    _add(executor, "CNES", batch.cnes)
    _professional(node, "profissionalExecutante", guide)
    _add(node, "indicacaoAcidente", domains.NOT_ACCIDENT)
    care = _add(node, "dadosAtendimento")
    _add(care, "regimeAtendimento", domains.OUTPATIENT)
    _add(care, "dataAtendimento", guide.performed_on.isoformat())
    _add(care, "tipoConsulta", batch.consultation_type)
    procedure = _add(care, "procedimento")
    _add(procedure, "codigoTabela", domains.TUSS_PROCEDURES_TABLE)
    _add(procedure, "codigoProcedimento", guide.procedure_code)
    _add(procedure, "valorProcedimento", money(guide.amount))


def _sadt(parent: etree._Element, batch: BatchData, guide: GuideData) -> None:
    node = _add(parent, "guiaSP-SADT")
    header = _add(node, "cabecalhoGuia")
    _add(header, "registroANS", batch.operator_ans)
    _add(header, "numeroGuiaPrestador", guide.number)
    if guide.authorized_on is not None:
        approval = _add(node, "dadosAutorizacao")
        if guide.operator_guide_number:
            _add(approval, "numeroGuiaOperadora", guide.operator_guide_number)
        _add(approval, "dataAutorizacao", guide.authorized_on.isoformat())
        if guide.authorization_code:
            _add(approval, "senha", guide.authorization_code)
        if guide.authorization_valid_until is not None:
            _add(approval, "dataValidadeSenha", guide.authorization_valid_until.isoformat())
    _beneficiary(node, guide)
    requester = _add(node, "dadosSolicitante")
    contracted = _add(requester, "contratadoSolicitante")
    _provider(contracted, batch, code="codigoPrestadorNaOperadora", cnpj="cnpjContratado")
    _add(requester, "nomeContratadoSolicitante", batch.provider_name[:70])
    _professional(requester, "profissionalSolicitante", guide)
    request = _add(node, "dadosSolicitacao")
    _add(request, "caraterAtendimento", domains.ELECTIVE)
    executor = _add(node, "dadosExecutante")
    contracted = _add(executor, "contratadoExecutante")
    _provider(contracted, batch, code="codigoPrestadorNaOperadora", cnpj="cnpjContratado")
    _add(executor, "CNES", batch.cnes)
    care = _add(node, "dadosAtendimento")
    _add(care, "tipoAtendimento", batch.service_type)
    _add(care, "indicacaoAcidente", domains.NOT_ACCIDENT)
    _add(care, "regimeAtendimento", domains.OUTPATIENT)
    done = _add(_add(node, "procedimentosExecutados"), "procedimentoExecutado")
    _add(done, "sequencialItem", "1")
    _add(done, "dataExecucao", guide.performed_on.isoformat())
    procedure = _add(done, "procedimento")
    _add(procedure, "codigoTabela", domains.TUSS_PROCEDURES_TABLE)
    _add(procedure, "codigoProcedimento", guide.procedure_code)
    _add(procedure, "descricaoProcedimento", ascii_text(guide.procedure_term)[:150])
    _add(done, "quantidadeExecutada", "1")
    _add(done, "reducaoAcrescimo", "1.00")
    _add(done, "valorUnitario", money(guide.amount))
    _add(done, "valorTotal", money(guide.amount))
    total = _add(node, "valorTotal")
    _add(total, "valorProcedimentos", money(guide.amount))
    _add(total, "valorTotalGeral", money(guide.amount))


def leaf_text(root: etree._Element) -> str:
    """The texts of the leaf elements in document order, the ``hash`` excluded: what the hash digests."""
    return "".join(node.text or "" for node in root.iter(etree.Element) if len(node) == 0 and node.tag != _ANS + "hash")


def build(batch: BatchData) -> bytes:
    """The ``mensagemTISS`` of the batch, with its hash, in ISO-8859-1."""
    if batch.kind not in ("consultation", "sadt") or not 1 <= len(batch.guides) <= MAX_GUIDES:
        raise ValueError("A batch has 1 to 100 guides of one kind.")
    root = etree.Element(_ANS + "mensagemTISS", nsmap={"ans": NAMESPACE})
    header = _add(root, "cabecalho")
    transaction = _add(header, "identificacaoTransacao")
    _add(transaction, "tipoTransacao", "ENVIO_LOTE_GUIAS")
    _add(transaction, "sequencialTransacao", batch.number)
    _add(transaction, "dataRegistroTransacao", batch.transaction_date.isoformat())
    _add(transaction, "horaRegistroTransacao", batch.transaction_time.replace(microsecond=0).isoformat())
    origin = _add(_add(header, "origem"), "identificacaoPrestador")
    _provider(origin, batch, code="codigoPrestadorNaOperadora", cnpj="CNPJ")
    _add(_add(header, "destino"), "registroANS", batch.operator_ans)
    _add(header, "Padrao", VERSION)
    lot = _add(_add(root, "prestadorParaOperadora"), "loteGuias")
    _add(lot, "numeroLote", batch.number)
    guides = _add(lot, "guiasTISS")
    for guide in batch.guides:
        (_consultation if batch.kind == "consultation" else _sadt)(guides, batch, guide)
    digest = _add(_add(root, "epilogo"), "hash")
    digest.text = hashlib.md5(leaf_text(root).encode("ascii"), usedforsecurity=False).hexdigest()
    return etree.tostring(root, xml_declaration=True, encoding="ISO-8859-1")
