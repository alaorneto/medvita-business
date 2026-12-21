"""Pages of the NFS-e app: every read and write goes through NfseService and the other apps' services.

The payer's name and document show only on the pages of who reads the invoices; filters go by GET
with codes only, and the month's file is named after the clinic's CNPJ and the month, never a person.
"""

from __future__ import annotations

import base64
import uuid
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .models import Emitter
from .service_api import NfseService

STATUS_DOMAIN = "med_nfse.invoice"
OPEN_STATUSES = ("in_review", "queued", "rejected", "cancel_pending", "cancel_refused")
TABS = (
    ("open", gettext("A emitir")),
    ("issued", gettext("Emitidas")),
    ("closed", gettext("Canceladas, substituídas e descartadas")),
)
TAB_STATUSES = {
    "open": OPEN_STATUSES,
    "issued": ("issued",),
    "closed": ("cancelled", "replaced", "discarded"),
}


def _service() -> NfseService:
    return NfseService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("A nota mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação da nota não permite esta ação."),
        "emitter_exists": gettext("O emitente já foi cadastrado. Atualize a página e tente de novo."),
        "already_set_up": gettext("A NFS-e já foi configurada nesta organização."),
        "certificate_unusable": gettext("Escolha um certificado A1 ativo e válido do cofre da Assinatura digital."),
        "not_issued": gettext("A nota ainda não foi emitida."),
        "replacement_pending": gettext(
            "Já há uma nota substituta desta a caminho: acompanhe-a em A emitir, ou descarte-a para tentar outra."
        ),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def error_text(code: str) -> str:
    """The explanation of an invoice's error code; the issuer's code itself for the rest."""
    texts = {
        "municipality_not_adhered": gettext(
            "O município não usa o emissor nacional: emita esta nota no emissor do município."
        ),
        "certificate_missing": gettext("Escolha o certificado A1 da clínica no cadastro do emitente."),
        "certificate_unusable": gettext("O certificado A1 do cadastro não está ativo ou venceu."),
        "tls_certificate": gettext("O emissor não aceitou o certificado A1 da clínica."),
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


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _link(row: Any, numbers: dict[UUID, str]) -> str:
    """How an invoice is tied to its replacement (#204), by the NFS-e numbers: never a person."""
    if row.replaced_by_id:
        number = numbers.get(row.replaced_by_id, "")
        return gettext("Substituída pela NFS-e %(number)s") % {"number": number} if number else gettext("Substituída")
    if row.replaces_id:
        number = numbers.get(row.replaces_id, "")
        return gettext("Substitui a NFS-e %(number)s") % {"number": number} if number else gettext("Nota substituta")
    return ""


# ------------------------------------------------------------------------------------ routine


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """NFS-e: the invoices to send (or sent), the review of new payments and the actions of each one."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_nfse/empty.html", {"organization_id": organization_id})
    tab = request.GET.get("tab", "open")
    if tab not in TAB_STATUSES:
        tab = "open"
    invoices = service.invoices(actor=request.user)
    numbers = {row.sysid: row.nfse_number for row in invoices}
    rows = [row for row in invoices if row.status in TAB_STATUSES[tab]]
    return render(
        request,
        "med_nfse/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "emitter": service.emitter(actor=request.user),
            "tab": tab,
            "tabs": TABS,
            "rows": [(row, error_text(row.last_error) if row.last_error else "", _link(row, numbers)) for row in rows],
            "to_review": service.notices_to_review(actor=request.user),
            "status_domain": STATUS_DOMAIN,
            "month": timezone.localdate().strftime("%Y-%m"),
        },
    )


@require_POST
@clinic_page()
def review(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Conferir pagamentos": turn the new payments into invoices, as the person reads them."""
    try:
        with transaction.atomic():
            result = _service().review_payments(actor=request.user)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só lê a NFS-e."))
    else:
        messages.success(
            request,
            gettext("%(created)s nota(s) criada(s), %(skipped)s pagamento(s) sem nota.")
            % {"created": result.created, "skipped": result.skipped},
        )
        if result.unreadable:
            messages.info(
                request,
                gettext("%(count)s pagamento(s) de caixas que você não vê ficaram para quem os vê.")
                % {"count": result.unreadable},
            )
    return redirect("med_nfse:home", organization_id)


@require_POST
@clinic_page()
def invoice_action(request: HttpRequest, organization_id: UUID, invoice_id: UUID, action: str) -> HttpResponse:
    """Send, discard or try again the cancellation of one invoice, with CAS."""
    service = _service()
    calls = {
        "emit": (service.emit, gettext("Nota enviada para o emissor nacional.")),
        "discard": (service.discard, gettext("Nota descartada.")),
        "cancel": (service.retry_cancellation, gettext("Cancelamento pedido de novo.")),
    }
    if action not in calls:
        raise Http404
    call, text = calls[action]
    try:
        with transaction.atomic():
            call(actor=request.user, invoice_id=invoice_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só quem altera a NFS-e e o caixa da nota faz esta ação."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    else:
        messages.success(request, text)
    return redirect("med_nfse:home", organization_id)


@require_GET
@clinic_page()
def danfse(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """The DANFSe of an issued invoice (NT 008), to print or save as PDF."""
    try:
        found = _service().danfse(actor=request.user, invoice_id=invoice_id)
    except (NotFound, Conflict):
        raise Http404 from None
    return render(request, "med_nfse/danfse.html", {"organization_id": organization_id, "danfse": found})


def _token(request: HttpRequest) -> str:
    """The key of the replacement page: the one it was drawn with, so a second submit makes one note."""
    try:
        return str(UUID(request.POST.get("token", "")))
    except ValueError:
        return str(uuid.uuid4())


@clinic_page()
def replace(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """ "Substituir": a new NFS-e with the payer and the description corrected, and the layout's motive (#204)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        invoice = service.invoice(actor=request.user, invoice_id=invoice_id)
    except NotFound:
        raise Http404 from None
    if not book.writable:
        messages.error(request, gettext("Você só lê a NFS-e."))
        return redirect("med_nfse:home", organization_id)
    if invoice.status != "issued":
        messages.error(request, gettext("Só a nota emitida pode ser substituída."))
        return redirect("med_nfse:home", organization_id)
    initial = {
        "payer_document": invoice.payer_document,
        "payer_name": invoice.payer_name,
        "description": invoice.description,
    }
    form = forms.ReplaceForm(request.POST or None, initial=initial)
    token = _token(request)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.replace(
                        actor=request.user,
                        invoice_id=invoice_id,
                        expected_revision=_revision(request),
                        reason=values["reason"],
                        reason_text=values["reason_text"],
                        payer_document=values["payer_document"],
                        payer_name=values["payer_name"],
                        description=values["description"],
                        idempotency_key=f"page-replace-{token}",
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem altera a NFS-e e o caixa da nota faz esta ação."))
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(
                    request,
                    gettext("Nota substituta enviada para o emissor nacional. A antiga fica emitida até ela sair."),
                )
                return redirect("med_nfse:home", organization_id)
    return render(
        request,
        "med_nfse/replace.html",
        {
            "organization_id": organization_id,
            "invoice": invoice,
            "form": form,
            "token": token,
            "status_domain": STATUS_DOMAIN,
        },
        status=status,
    )


@require_GET
@clinic_page()
def report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month's report for the accountant (#16): the totals, and the ZIP with the XMLs and the CSV."""
    text = request.GET.get("month", "") or timezone.localdate().strftime("%Y-%m")
    try:
        year, month = (int(part) for part in text.split("-", 1))
        found = _service().month_report(actor=request.user, year=year, month=month)
    except NotFound:
        raise Http404 from None
    except (ValueError, InvalidInput):
        messages.error(request, gettext("Escolha um mês válido."))
        return redirect("med_nfse:home", organization_id)
    if request.GET.get("download") == "zip":
        response = HttpResponse(base64.b64decode(found.zip_base64), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{found.filename}"'
        response["Cache-Control"] = "no-store"
        return response
    return render(
        request,
        "med_nfse/report.html",
        {"organization_id": organization_id, "report": found, "month": f"{year:04d}-{month:02d}"},
    )


# ------------------------------------------------------------------------------------ setup


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_nfse.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "NFS-e" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_nfse/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    group = AccessService().profile_group(actor=request.user, profile_id="med_finance.finance")
    initial = [str(group.sysid)] if group is not None else []
    form = forms.SetupForm(request.POST or None, groups=groups, initial={"writer_groups": initial})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        writer_group_ids=tuple(UUID(value) for value in form.cleaned_data["writer_groups"]),
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("NFS-e configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_nfse/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )


def _certificates(request: HttpRequest) -> list[Any]:
    """The clinic's active A1 certificates in the vault, as the person reads them."""
    from applications.med_signature.service_api import SignatureService

    try:
        rows = SignatureService().certificates(actor=request.user)
    except (NotFound, Forbidden):
        return []
    return [item for item in rows if item.kind == "company" and item.status == "active"]


def _percent(value: int | None) -> Decimal | None:
    return Decimal(value) / 100 if value is not None else None


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › NFS-e: the practice's registration as the emitter (#11)."""
    service = _service()
    try:
        current = service.emitter(actor=request.user)
    except NotFound:
        raise Http404 from None
    if current is not None:
        initial = {
            "enabled": current.enabled,
            "mode": current.mode,
            "environment": current.environment,
            "cnpj": current.cnpj,
            "municipal_registration": current.municipal_registration,
            "municipality": current.municipality,
            "simples": current.simples,
            "simples_regime": current.simples_regime,
            "simples_rate": _percent(current.simples_rate),
            "special_regime": current.special_regime,
            "service_code": current.service_code,
            "municipal_service_code": current.municipal_service_code,
            "nbs": current.nbs,
            "iss_rate": _percent(current.iss_rate),
            "ibs_cst": current.ibs_cst,
            "ibs_class": current.ibs_class,
            "operation_code": current.operation_code,
            "series": current.series,
            "certificate": str(current.certificate_id or ""),
            "default_description": current.default_description,
            "starts_on": current.starts_on,
        }
    else:
        initial = {
            "mode": Emitter.Mode.REVIEW,
            "environment": Emitter.Environment.RESTRICTED,
            "simples": Emitter.Simples.NONE,
            "special_regime": "0",
            "service_code": "040101",
            "nbs": "123012200",
            "ibs_cst": "200",
            "ibs_class": "200029",
            "operation_code": "030101",
            "series": "1",
            "starts_on": timezone.localdate(),
        }
    form = forms.EmitterForm(request.POST or None, initial=initial, certificates=_certificates(request))
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.configure_emitter(
                        actor=request.user,
                        enabled=values["enabled"],
                        mode=values["mode"],
                        environment=values["environment"],
                        cnpj=values["cnpj"],
                        municipality=values["municipality"],
                        starts_on=values["starts_on"],
                        simples=values["simples"],
                        simples_regime=values["simples_regime"],
                        special_regime=values["special_regime"],
                        municipal_registration=values["municipal_registration"],
                        service_code=values["service_code"],
                        municipal_service_code=values["municipal_service_code"],
                        nbs=values["nbs"],
                        iss_rate=forms.hundredths(values["iss_rate"]),
                        simples_rate=forms.hundredths(values["simples_rate"]),
                        ibs_cst=values["ibs_cst"],
                        ibs_class=values["ibs_class"],
                        operation_code=values["operation_code"],
                        series=values["series"],
                        certificate_id=UUID(values["certificate"]) if values["certificate"] else None,
                        default_description=values["default_description"],
                        expected_revision=current.revision if current else None,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Você só lê a NFS-e."))
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    name = "certificate" if field == "certificate_id" else field
                    form.add_error(name if name in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Cadastro do emitente salvo."))
                return redirect("med_nfse:settings", organization_id)
    return render(
        request,
        "med_nfse/settings.html",
        {"organization_id": organization_id, "form": form, "emitter": current},
        status=status,
    )
