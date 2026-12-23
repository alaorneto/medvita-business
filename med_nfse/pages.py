"""What the NFS-e pages say in words, and the pager of their lists; no read and no write here."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.utils.translation import gettext, ngettext

from skeleton.service_api import Conflict

from .templatetags.med_nfse_format import reais

# What is fixed on the emitter's registration; the rest is fixed on the invoice itself.
EMITTER_CODES = frozenset(
    {
        "emission_off",
        "emitter_cnpj_missing",
        "municipality_missing",
        "service_code_missing",
        "certificate_missing",
        "certificate_unusable",
        "tls_certificate",
    }
)


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("A nota mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação da nota não permite esta ação."),
        "emitter_exists": gettext("O emitente já foi cadastrado. Atualize a página e tente de novo."),
        "emitter_incomplete": gettext("Falta algo no cadastro do emitente: complete-o antes de enviar a nota."),
        "already_set_up": gettext("A NFS-e já foi configurada nesta organização."),
        "certificate_unusable": gettext("Escolha um certificado A1 ativo e válido do cofre da Assinatura digital."),
        "not_issued": gettext("A nota ainda não foi emitida."),
        "replacement_pending": gettext(
            "Já há uma nota substituta desta a caminho: acompanhe-a em A emitir, ou descarte-a para tentar outra."
        ),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def error_text(code: str) -> str:
    """The explanation of an invoice's error code and the way to fix it; the issuer's code itself for the rest."""
    texts = {
        "municipality_not_adhered": gettext(
            "O município não usa o emissor nacional: emita esta nota no emissor do município."
        ),
        "certificate_missing": gettext("Escolha o certificado A1 da clínica no cadastro do emitente."),
        "certificate_unusable": gettext("O certificado A1 do cadastro não está ativo ou venceu."),
        "tls_certificate": gettext("O emissor não aceitou o certificado A1 da clínica."),
        "rejected": gettext("O emissor nacional recusou a nota sem dizer o código."),
    }
    if code in texts:
        return texts[code]
    if code.startswith("dps_invalid"):
        return gettext("O cadastro do emitente tem um campo que a nota não aceita (%(field)s).") % {
            "field": code.partition(":")[2] or "?"
        }
    if code.startswith("rejected:"):
        return gettext("O emissor nacional recusou a nota (código %(code)s).") % {"code": code.partition(":")[2]}
    return code


def fixed_on_emitter(code: str) -> bool:
    """Whether the refusal is fixed on the emitter's registration, and not on the invoice."""
    return code in EMITTER_CODES or code.startswith("dps_invalid")


def problem_text(code: str) -> str:
    """What the check before sending found, and what to do (#231)."""
    texts = {
        "emission_off": gettext("A emissão está desligada no cadastro do emitente."),
        "emitter_cnpj_missing": gettext("Falta o CNPJ do consultório."),
        "municipality_missing": gettext("Falta o código IBGE do município."),
        "service_code_missing": gettext("Falta o código do serviço (tributação nacional)."),
        "certificate_missing": gettext("Falta o certificado A1 da clínica."),
        "payer_document_missing": gettext("Falta o CPF ou CNPJ do tomador."),
        "payer_document_invalid": gettext("O CPF ou CNPJ do tomador não é válido."),
        "payer_name_missing": gettext("Falta o nome do tomador."),
        "description_missing": gettext("Falta a discriminação do serviço."),
        "desk_not_writable": gettext("A nota é de um caixa que você só consulta."),
        "already_sent": gettext("A nota já tinha sido enviada."),
        "stale_revision": gettext("A nota mudou enquanto a página estava aberta: confira e envie de novo."),
        "not_found": gettext("A nota não está mais disponível."),
    }
    return texts.get(code, gettext("A nota não pôde ser enviada."))


def pending_text(pending: Any) -> str:
    """ "3 notas por enviar e 1 recusada, R$ 1.120,00." """
    parts = []
    if pending.to_send:
        parts.append(
            ngettext("%(count)d nota por enviar", "%(count)d notas por enviar", pending.to_send)
            % {"count": pending.to_send}
        )
    if pending.rejected:
        text = (
            ngettext("%(count)d recusada", "%(count)d recusadas", pending.rejected)
            if parts
            else ngettext("%(count)d nota recusada", "%(count)d notas recusadas", pending.rejected)
        )
        parts.append(text % {"count": pending.rejected})
    if not parts:
        return gettext("Nenhuma nota por enviar.")
    total = reais(pending.to_send_total + pending.rejected_total)
    return gettext("%(what)s, %(total)s.") % {"what": gettext(" e ").join(parts), "total": total}


def pager(found: Any, *, size: int, query: str = "") -> Any:
    """The page of ``InvoicePage`` in the shape the core's pagination components read; ``query`` never has a term."""

    def url(number: int) -> str:
        return f"?{query}{'&' if query else ''}page={number}"

    return SimpleNamespace(
        paginator=SimpleNamespace(count=found.total, num_pages=found.pages),
        number=found.page,
        start_index=(found.page - 1) * size + 1 if found.total else 0,
        end_index=(found.page - 1) * size + len(found.items),
        has_previous=found.page > 1,
        has_next=found.page < found.pages,
        previous_page_number=found.page - 1,
        next_page_number=found.page + 1,
        previous_url=url(found.page - 1),
        next_url=url(found.page + 1),
    )
