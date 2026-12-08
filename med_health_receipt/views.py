"""Pages of the Receita Saúde app: every read and write goes through HealthReceiptService and the other apps' services.

Names and CPFs show only on the pages of who reads the receipts; filters go by GET with codes and
``sysid``s only, and the batch and report files are named after their key and month, never a person.
"""

from __future__ import annotations

import csv
import io
from datetime import date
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
from .models import HealthReceipt, IssuerSettings
from .service_api import HealthReceiptService

OPEN_STATUSES = ("in_review", "pending", "sent", "rejected", "cancel_pending")
TABS = (
    ("open", gettext("A emitir"), OPEN_STATUSES),
    ("issued", gettext("Emitidos"), ("issued",)),
    ("closed", gettext("Cancelados e descartados"), ("cancelled", "discarded")),
)


def _service() -> HealthReceiptService:
    return HealthReceiptService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O recibo mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação do recibo não permite esta ação."),
        "nothing_to_send": gettext("Não há recibo pendente deste profissional no ano escolhido."),
        "settings_exist": gettext("Este profissional já tem configuração. Atualize a página e tente de novo."),
        "already_set_up": gettext("O Receita Saúde já foi configurado nesta organização."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _professionals(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().professionals(actor=request.user, active_only=False))
    except (NotFound, Forbidden):
        return []


def _mine(request: HttpRequest) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    return SchedulingService().my_professional(actor=request.user)


# ------------------------------------------------------------------------------------ routine


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Receita Saúde: the receipts to issue (or issued), the review of new payments and the batch file."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_health_receipt/empty.html", {"organization_id": organization_id})
    tab = request.GET.get("tab", "open")
    statuses = next((item[2] for item in TABS if item[0] == tab), OPEN_STATUSES)
    professionals = _professionals(request)
    mine = _mine(request)
    chosen = request.GET.get("professional", "")
    professional_id = None
    if chosen:
        professional_id = next((item.sysid for item in professionals if str(item.sysid) == chosen), None)
    elif mine is not None:
        professional_id = mine.sysid
    receipts = service.receipts(actor=request.user, statuses=statuses, professional_id=professional_id)
    labels = dict(HealthReceipt.Status.choices)
    names = {item.sysid: item.display_name for item in professionals}
    return render(
        request,
        "med_health_receipt/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "tab": tab,
            "tabs": [(key, label) for key, label, _statuses in TABS],
            "rows": [(row, labels[row.status], names.get(row.professional_id, "")) for row in receipts],
            "to_review": service.notices_to_review(actor=request.user),
            "professionals": professionals,
            "professional_id": professional_id,
            "year": timezone.localdate().year,
        },
    )


@require_POST
@clinic_page()
def review(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Conferir pagamentos": turn the new payments into receipts, as the person reads them."""
    try:
        with transaction.atomic():
            result = _service().review_payments(actor=request.user)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só lê o Receita Saúde."))
    else:
        messages.success(
            request,
            gettext("%(created)s recibo(s) criado(s), %(skipped)s pagamento(s) sem recibo.")
            % {"created": result.created, "skipped": result.skipped},
        )
        if result.unreadable:
            messages.info(
                request,
                gettext("%(count)s pagamento(s) de caixas que você não vê ficaram para quem os vê.")
                % {"count": result.unreadable},
            )
    return redirect("med_health_receipt:home", organization_id)


@require_POST
@clinic_page()
def receipt_action(request: HttpRequest, organization_id: UUID, receipt_id: UUID, action: str) -> HttpResponse:
    """Approve, register the issuance (with the number) or register the cancellation of one receipt, with CAS."""
    service = _service()
    try:
        with transaction.atomic():
            if action == "approve":
                service.approve(actor=request.user, receipt_id=receipt_id, expected_revision=_revision(request))
                messages.success(request, gettext("Recibo aprovado para a emissão."))
            elif action == "issue":
                service.register_issuance(
                    actor=request.user,
                    receipt_id=receipt_id,
                    protocol=request.POST.get("protocol", ""),
                    expected_revision=_revision(request),
                )
                messages.success(request, gettext("Emissão registrada."))
            elif action == "cancel":
                service.register_cancellation(
                    actor=request.user, receipt_id=receipt_id, expected_revision=_revision(request)
                )
                messages.success(request, gettext("Cancelamento registrado."))
            else:
                raise Http404
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só o profissional do recibo ou quem altera um caixa faz esta ação."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    return redirect("med_health_receipt:home", organization_id)


@require_POST
@clinic_page()
def batch(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The Carnê-Leão Web batch file of the chosen professional and year (ADR 2), downloaded at once."""
    try:
        professional_id = UUID(request.POST.get("professional", ""))
        year = int(request.POST.get("year", ""))
    except ValueError:
        messages.error(request, gettext("Escolha o profissional e o ano."))
        return redirect("med_health_receipt:home", organization_id)
    try:
        with transaction.atomic():
            made = _service().export_batch(actor=request.user, professional_id=professional_id, year=year)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só o profissional ou quem altera um caixa gera o lote."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        response = HttpResponse(made.content.encode("utf-8"), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{made.filename}"'
        response["Cache-Control"] = "no-store"
        return response
    return redirect("med_health_receipt:home", organization_id)


@require_POST
@clinic_page()
def batch_undo(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Desfazer o lote": the receipts of a batch not imported go back to pending."""
    try:
        professional_id = UUID(request.POST.get("professional", ""))
    except ValueError:
        raise Http404 from None
    try:
        with transaction.atomic():
            count = _service().undo_batch(
                actor=request.user, professional_id=professional_id, batch_key=request.POST.get("batch_key", "")
            )
    except NotFound:
        raise Http404 from None
    except (Forbidden, InvalidInput):
        messages.error(request, gettext("Não foi possível desfazer o lote."))
    else:
        messages.success(request, gettext("%(count)s recibo(s) voltaram a pendente.") % {"count": count})
    return redirect("med_health_receipt:home", organization_id)


def _report_request(request: HttpRequest) -> tuple[UUID | None, int, int, list[Any]]:
    today = timezone.localdate()
    professionals = _professionals(request)
    mine = _mine(request)
    chosen = request.GET.get("professional", "")
    professional_id = next((item.sysid for item in professionals if str(item.sysid) == chosen), None)
    if professional_id is None and mine is not None:
        professional_id = mine.sysid
    if professional_id is None and professionals:
        professional_id = professionals[0].sysid
    try:
        year, month = (int(part) for part in request.GET.get("month", "").split("-"))
        date(year, month, 1)
    except ValueError:
        year, month = today.year, today.month
    return professional_id, year, month, professionals


@require_GET
@clinic_page()
def report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month of one professional (#83): counts by situation, issued total and received from individuals."""
    professional_id, year, month, professionals = _report_request(request)
    found = None
    if professional_id is not None:
        try:
            found = _service().monthly_report(
                actor=request.user, professional_id=professional_id, year=year, month=month
            )
        except NotFound:
            raise Http404 from None
    labels = dict(HealthReceipt.Status.choices)
    return render(
        request,
        "med_health_receipt/report.html",
        {
            "organization_id": organization_id,
            "report": found,
            "counts": [(labels[status], count) for status, count in found.counts] if found else [],
            "professionals": professionals,
            "professional_id": professional_id,
            "month": f"{year:04d}-{month:02d}",
        },
    )


@require_GET
@clinic_page()
def report_csv(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month as CSV, for the professional's check against the Carnê-Leão; named after the month only."""
    professional_id, year, month, _professionals_ = _report_request(request)
    if professional_id is None:
        raise Http404
    try:
        found = _service().monthly_report(actor=request.user, professional_id=professional_id, year=year, month=month)
    except NotFound:
        raise Http404 from None
    labels = dict(HealthReceipt.Status.choices)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(
        [
            gettext("Data"),
            gettext("Pagador"),
            gettext("CPF do pagador"),
            gettext("Valor"),
            gettext("Situação"),
            gettext("Número"),
        ]
    )
    for row in found.receipts:
        writer.writerow(
            [
                timezone.localtime(row.paid_at).strftime("%d/%m/%Y"),
                row.payer_name,
                row.payer_cpf,
                f"{row.amount // 100},{row.amount % 100:02d}",
                labels[row.status],
                row.protocol,
            ]
        )
    response = HttpResponse(buffer.getvalue().encode("utf-8"), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="receita-saude-{year:04d}-{month:02d}.csv"'
    response["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------------------------ setup and settings


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_health_receipt.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Receita Saúde" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request,
            "med_health_receipt/setup.html",
            {"organization_id": organization_id, "setup_flow": flow, "done": True},
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in ("med_finance.finance", "med_patients.physician", "med_patients.health_professional"):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial.append(str(group.sysid))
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
                messages.success(request, gettext("Receita Saúde configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_health_receipt/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Receita Saúde: leads to the professionals' settings."""
    return redirect("med_health_receipt:settings_professionals", organization_id)


@require_GET
@clinic_page()
def settings_professionals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The professionals and how each one's receipts are issued; "Configurar" opens each one's page."""
    try:
        configured = {row.professional_id: row for row in _service().issuer_settings(actor=request.user)}
    except NotFound:
        raise Http404 from None
    modes = dict(IssuerSettings.Mode.choices)
    rows = [(item, configured.get(item.sysid), modes) for item in _professionals(request)]
    return render(
        request,
        "med_health_receipt/settings_professionals.html",
        {"organization_id": organization_id, "rows": rows, "modes": modes},
    )


@clinic_page()
def settings_professional(request: HttpRequest, organization_id: UUID, professional_id: UUID) -> HttpResponse:
    """The issuance settings of one professional (#78): on, mode, start, description and occupation."""
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        professional = SchedulingService().professional(actor=request.user, professional_id=professional_id)
        current = next(
            (row for row in service.issuer_settings(actor=request.user) if row.professional_id == professional_id), None
        )
    except NotFound:
        raise Http404 from None
    initial = (
        {
            "enabled": current.enabled,
            "mode": current.mode,
            "starts_on": current.starts_on,
            "default_description": current.default_description,
            "occupation": current.occupation,
        }
        if current
        else {"starts_on": timezone.localdate(), "mode": IssuerSettings.Mode.REVIEW}
    )
    form = forms.IssuerForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.configure(
                        actor=request.user,
                        professional_id=professional_id,
                        enabled=values["enabled"],
                        mode=values["mode"],
                        starts_on=values["starts_on"],
                        default_description=values["default_description"],
                        occupation=values["occupation"],
                        expected_revision=current.revision if current else None,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(
                    None, gettext("Só o próprio profissional ou quem altera um caixa muda esta configuração.")
                )
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Configuração salva."))
                return redirect("med_health_receipt:settings_professionals", organization_id)
    return render(
        request,
        "med_health_receipt/settings_professional.html",
        {"organization_id": organization_id, "professional": professional, "form": form},
        status=status,
    )
