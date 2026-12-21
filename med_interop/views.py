"""Pages of the Interoperabilidade app: every read and write goes through InteropService and the other apps' services.

The doses are health data: they show only to who reads the chart, and each one shown goes to the
chart's read trail (by the service). The patient's CPF or CNS and the professional's CNS never show
here: the page says only what is missing. Filters go by GET with codes only.
"""

from __future__ import annotations

import uuid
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

from . import codes, forms
from .inbound import WEBHOOK_CODE
from .integration import RECEIVED_DOMAIN, SOURCE_DOMAIN, STATUS_DOMAIN, TAB_CODE
from .service_api import InteropService

TABS = (
    ("open", gettext("A resolver")),
    ("sent", gettext("Enviados")),
)
TAB_STATUSES = {
    "open": ("pending", "sending", "refused"),
    "sent": ("sent", "replaced"),
}
LABELS = {
    "dose": dict(codes.DOSES),
    "route": dict(codes.ROUTES),
    "site": dict(codes.SITES),
}


def _service() -> InteropService:
    return InteropService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação do registro não permite esta ação."),
        "settings_exist": gettext("A configuração já foi feita. Atualize a página e tente de novo."),
        "already_set_up": gettext("A Interoperabilidade já foi configurada nesta organização."),
        "certificate_unusable": gettext("Escolha um certificado A1 ativo e válido do cofre da Assinatura digital."),
        "production_unavailable": gettext("A produção abre depois da homologação do estabelecimento na RNDS."),
        "vaccine_exists": gettext("Já há uma vacina com este nome."),
        "not_sent": gettext("Só o registro enviado à RNDS pode ser corrigido."),
        "no_rnds_id": gettext("A RNDS não devolveu o identificador deste registro: a correção não pode citá-lo."),
        "correction_pending": gettext("Já há uma correção deste registro a caminho."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


MISSING_TEXTS = {
    "settings": gettext("Falta a configuração da RNDS (CNES e identificador do solicitante)."),
    "certificate": gettext("Falta o certificado A1 da clínica na configuração da RNDS."),
    "patient_document": gettext("O cadastro do paciente não tem CPF nem CNS válido."),
    "professional_cns": gettext("O profissional que aplicou não tem CNS válido no cadastro da agenda."),
    "vaccine_codes": gettext("A vacina não tem os códigos das tabelas da RNDS."),
}


def code_text(row: Any) -> str:
    """The explanation of a dose's code, in fixed words: never the RNDS's text."""
    code = row.code
    if not code:
        return ""
    if code == "EHR-ERR866":
        if row.status == "sent":
            return gettext("A RNDS já tinha este registro e não devolveu o identificador.")
        return gettext("A RNDS recusou a correção: o identificador do documento já foi usado (EHR-ERR866).")
    texts = {
        "EHR-ERR924": gettext("A RNDS recusou o documento por não estar finalizado (EHR-ERR924)."),
        "EHR-ERR881": gettext("O solicitante não está autorizado na RNDS para este estabelecimento (EHR-ERR881)."),
        "EHR-ERR906": gettext(
            "O profissional não está lotado no estabelecimento com um CBO autorizado na RNDS (EHR-ERR906)."
        ),
        "EHR-ERR882": gettext("O acesso à RNDS venceu antes do envio (EHR-ERR882)."),
        "practitioner_unknown": gettext("A RNDS não conhece o CNS do profissional que aplicou."),
        "tls_certificate": gettext("A RNDS não aceitou o certificado A1 da clínica."),
        "certificate_missing": gettext("Falta o certificado A1 da clínica na configuração da RNDS."),
        "certificate_unusable": gettext("O certificado A1 da configuração não está ativo ou venceu."),
        "replaced_without_id": gettext("O registro corrigido não tem o identificador da RNDS."),
    }
    if code in texts:
        return texts[code]
    if code.startswith("token_http_"):
        return gettext("A RNDS não deu acesso com o certificado A1 da clínica.")
    if code.startswith("outbound:"):
        return gettext("O endereço da RNDS deste ambiente não está liberado para a app.")
    return gettext("A RNDS recusou o registro (código %(code)s).") % {"code": code}


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _token(request: HttpRequest) -> str:
    """The key of a form: the one it was drawn with, so a second submit makes one record."""
    try:
        return str(UUID(request.POST.get("token", "")))
    except ValueError:
        return str(uuid.uuid4())


def _apply_errors(form: Any, error: InvalidInput, names: dict[str, str]) -> None:
    for field, texts in error.errors.items():
        name = names.get(field, field)
        form.add_error(name if name in form.fields else None, " ".join(str(text) for text in texts))


def _row(item: Any, professionals: dict[UUID, str]) -> dict[str, Any]:
    return {
        "record": item,
        "dose": LABELS["dose"].get(item.dose, item.dose),
        "route": LABELS["route"].get(item.route, item.route),
        "site": LABELS["site"].get(item.site, item.site),
        "professional": professionals.get(item.professional_id, ""),
        "missing": [MISSING_TEXTS[code] for code in item.missing if code in MISSING_TEXTS],
        "code": code_text(item),
    }


def _professionals(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().professionals(actor=request.user))
    except (NotFound, Forbidden):
        return []


# ------------------------------------------------------------------------------------ routine


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Interoperabilidade: the doses to resolve (or sent) of the charts the person reads."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_interop/empty.html", {"organization_id": organization_id})
    tab = request.GET.get("tab", "open")
    if tab not in TAB_STATUSES:
        tab = "open"
    rows = service.records(actor=request.user, statuses=TAB_STATUSES[tab])
    names = {}
    if rows:
        summaries = PatientService().summaries(actor=request.user, patient_ids=tuple({row.patient_id for row in rows}))
        names = {item.sysid: item.display_name for item in summaries}
    professionals = {item.sysid: item.display_name for item in _professionals(request)}
    return render(
        request,
        "med_interop/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "settings": service.settings(actor=request.user),
            "tab": tab,
            "tabs": TABS,
            "rows": [{**_row(row, professionals), "patient": names.get(row.patient_id, "")} for row in rows],
            "status_domain": STATUS_DOMAIN,
            "section": "home",
        },
    )


@clinic_page()
def vaccines(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The vaccines of the clinic and their codes in the RNDS tables; a new one by the form."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        rows = service.vaccines(actor=request.user)
    except NotFound:
        raise Http404 from None
    form = forms.VaccineForm(request.POST or None)
    token = _token(request)
    status = 200
    if request.method == "POST":
        status = 400
        if not book.writable:
            raise Http404
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.add_vaccine(
                        actor=request.user,
                        name=values["name"],
                        immunobiological_code=values["immunobiological_code"],
                        manufacturer_code=values["manufacturer_code"],
                        idempotency_key=f"page-vaccine-{token}",
                    )
            except Forbidden:
                form.add_error(None, gettext("Você só lê a Interoperabilidade."))
            except InvalidInput as error:
                _apply_errors(form, error, {})
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Vacina salva."))
                return redirect("med_interop:vaccines", organization_id)
    return render(
        request,
        "med_interop/vaccines.html",
        {
            "organization_id": organization_id,
            "book": book,
            "rows": rows,
            "form": form,
            "token": token,
            "section": "vaccines",
        },
        status=status,
    )


@clinic_page()
def vaccine(request: HttpRequest, organization_id: UUID, vaccine_id: UUID) -> HttpResponse:
    """One vaccine: its name, its codes and whether it is offered."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        found = next((item for item in service.vaccines(actor=request.user) if item.sysid == vaccine_id), None)
    except NotFound:
        raise Http404 from None
    if found is None or not book.writable:
        raise Http404
    initial = {
        "name": found.name,
        "immunobiological_code": found.immunobiological_code,
        "manufacturer_code": found.manufacturer_code,
        "active": found.active,
    }
    form = forms.VaccineForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.update_vaccine(
                        actor=request.user,
                        vaccine_id=vaccine_id,
                        name=values["name"],
                        immunobiological_code=values["immunobiological_code"],
                        manufacturer_code=values["manufacturer_code"],
                        active=values["active"],
                        expected_revision=_revision(request),
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _apply_errors(form, error, {})
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Vacina salva."))
                return redirect("med_interop:vaccines", organization_id)
    return render(
        request,
        "med_interop/vaccine.html",
        {"organization_id": organization_id, "vaccine": found, "form": form},
        status=status,
    )


def _tabs(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> list[dict[str, Any]]:
    """The tabs of the patient page, this one marked as the current."""
    from django.urls import NoReverseMatch, reverse

    navigation = []
    for tab in PatientService().page_tabs(actor=request.user, patient_id=patient_id):
        try:
            url = reverse(tab.url_name, args=(organization_id, patient_id))
        except NoReverseMatch:
            continue
        navigation.append({"label": tab.label, "icon": tab.icon, "url": url, "current": tab.code == TAB_CODE})
    return navigation


def _dose_form(request: HttpRequest, data: Any, *, initial: dict[str, Any] | None = None) -> forms.DoseForm:
    from applications.med_scheduling.service_api import SchedulingService

    professionals = [item for item in _professionals(request) if item.is_active]
    start = {
        "applied_at": timezone.localtime().replace(second=0, microsecond=0),
        "strategy": codes.DEFAULT_STRATEGY,
        "group": codes.DEFAULT_GROUP,
        "maternal": codes.DEFAULT_MATERNAL,
    }
    try:
        mine = SchedulingService().my_professional(actor=request.user)
    except (NotFound, Forbidden):
        mine = None
    if mine is not None:
        start["professional"] = str(mine.sysid)
    start.update(initial or {})
    return forms.DoseForm(
        data,
        initial=start,
        vaccines=_service().vaccines(actor=request.user, active_only=True),
        professionals=professionals,
    )


def _dose_arguments(form: forms.DoseForm) -> dict[str, Any]:
    values = form.cleaned_data
    return {
        "professional_id": UUID(values["professional"]),
        "vaccine_id": UUID(values["vaccine"]),
        "lot": values["lot"],
        "applied_at": values["applied_at"],
        "expiry": values["expiry"],
        "dose": values["dose"],
        "route": values["route"],
        "site": values["site"],
        "strategy": values["strategy"],
        "group": values["group"],
        "maternal": values["maternal"],
        "leprosy_contact": form.contact(),
    }


FIELD_NAMES = {"vaccine_id": "vaccine", "professional_id": "professional"}


def _sent_text(found: Any) -> str:
    if found.status == "sending":
        return gettext("Dose registrada; o envio à RNDS sai em instantes.")
    return gettext("Dose registrada. Ela fica a enviar até completar o que falta.")


@clinic_page()
def patient(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """The "Vacinas" tab of the patient page: the doses, their situation at the RNDS and a new dose."""
    from applications.med_records.service_api import RecordsService

    service = _service()
    try:
        book = service.book(actor=request.user)
        header = PatientService().header(actor=request.user, patient_id=patient_id)
        records = RecordsService()
        charts = records.charts_for_patient(actor=request.user, patient_id=patient_id)
        archives = records.archives(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    names = {archive.sysid: archive.name for archive in archives}
    # The first dose opens the patient's chart in the archive the person writes.
    writable = book.writable and any(archive.writable for archive in archives)
    if not charts and not writable:
        raise Http404
    form = _dose_form(request, request.POST or None) if writable else None
    token = _token(request)
    status = 200
    if request.method == "POST":
        if form is None:
            raise Http404
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    found = service.register_dose(
                        actor=request.user,
                        patient_id=patient_id,
                        idempotency_key=f"page-dose-{token}",
                        **_dose_arguments(form),
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem escreve no prontuário do paciente registra a dose."))
            except InvalidInput as error:
                _apply_errors(form, error, FIELD_NAMES)
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, _sent_text(found))
                return redirect("med_interop:patient", organization_id, patient_id)
    professionals = {item.sysid: item.display_name for item in _professionals(request)}
    rows = service.patient_records(actor=request.user, patient_id=patient_id)
    return render(
        request,
        "med_interop/patient.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "patient_header": header,
            "tabs": _tabs(request, organization_id, patient_id),
            "book": book,
            "writable": writable,
            "rows": [_row(row, professionals) for row in rows],
            "form": form,
            "token": token,
            "status_domain": STATUS_DOMAIN,
            "has_vaccines": bool(form is not None and form.fields["vaccine"].choices),
            # The FHIR export (#41): one Bundle per chart the person reads, named by its archive.
            "exports": [{"chart": chart, "archive": names.get(chart.archive_id, "")} for chart in charts],
        },
        status=status,
    )


@require_POST
@clinic_page()
def send(request: HttpRequest, organization_id: UUID, record_id: UUID) -> HttpResponse:
    """ "Enviar de novo": the dose back to the queue, once what was missing or refused is solved."""
    service = _service()
    try:
        current = service.record(actor=request.user, record_id=record_id)
    except NotFound:
        raise Http404 from None
    try:
        with transaction.atomic():
            found = service.send(actor=request.user, record_id=record_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só quem escreve no prontuário do paciente envia a dose."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        if found.status == "sending":
            messages.success(request, gettext("Dose enviada de novo à RNDS."))
        else:
            messages.error(request, gettext("A dose ainda não pode ser enviada: veja o que falta."))
    if request.POST.get("next") == "home":
        return redirect("med_interop:home", organization_id)
    return redirect("med_interop:patient", organization_id, current.patient_id)


@clinic_page()
def correct(request: HttpRequest, organization_id: UUID, record_id: UUID) -> HttpResponse:
    """ "Corrigir": a new RIA-R that replaces the dose sent, with the fields corrected."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        original = service.record(actor=request.user, record_id=record_id)
        header = PatientService().header(actor=request.user, patient_id=original.patient_id)
    except NotFound:
        raise Http404 from None
    if not book.writable or original.status != "sent":
        raise Http404
    initial = {
        "vaccine": str(original.vaccine_id),
        "professional": str(original.professional_id),
        "applied_at": timezone.localtime(original.applied_at).replace(second=0, microsecond=0),
        "lot": original.lot,
        "expiry": original.expiry,
        "dose": original.dose,
        "route": original.route,
        "site": original.site,
        "strategy": original.strategy,
        "group": original.group,
        "maternal": original.maternal,
        "leprosy_contact": forms.contact_value(original.leprosy_contact),
    }
    form = _dose_form(request, request.POST or None, initial=initial)
    token = _token(request)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.correct(
                        actor=request.user,
                        record_id=record_id,
                        expected_revision=_revision(request),
                        idempotency_key=f"page-correct-{token}",
                        **_dose_arguments(form),
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem escreve no prontuário do paciente corrige a dose."))
            except InvalidInput as error:
                _apply_errors(form, error, FIELD_NAMES)
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(
                    request, gettext("Correção registrada. A dose anterior fica enviada até a correção sair.")
                )
                return redirect("med_interop:patient", organization_id, original.patient_id)
    return render(
        request,
        "med_interop/correct.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "record": original,
            "form": form,
            "token": token,
            "status_domain": STATUS_DOMAIN,
        },
        status=status,
    )


@require_POST
@clinic_page()
def export_chart(request: HttpRequest, organization_id: UUID, chart_id: UUID) -> HttpResponse:
    """The chart's FHIR Bundle (button "Exportar o prontuário"), built now for this person and sent as a download.

    A POST, authorized again on every request; nothing is stored and the response is never cached.
    The file's name is the chart's ``sysid``, never the patient's name.
    """
    try:
        found = _service().export_chart(actor=request.user, chart_id=chart_id)
    except NotFound:
        raise Http404 from None
    response = HttpResponse(found.content, content_type="application/fhir+json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{found.filename}"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


# ------------------------------------------------------------------- lab results received (#42)

RESULT_TABS = (
    ("waiting", gettext("A conferir")),
    ("decided", gettext("Decididos")),
)
REASON_TEXTS = {
    "patient_unknown": gettext("O CPF e a data de nascimento não acharam um paciente só no cadastro."),
    "order_unknown": gettext("O pedido citado pelo laboratório não foi achado entre os pedidos emitidos."),
    "order_other_patient": gettext("O pedido citado pelo laboratório é de outro paciente: ele não é usado."),
}
PROBLEM_TEXTS = {
    "unknown_marker": gettext("Nenhum marcador do arquivo tem este LOINC."),
    "unit_differs": gettext("O marcador com este LOINC tem outra unidade."),
    "many_markers": gettext("Mais de um marcador tem este LOINC e esta unidade."),
}
RESULT_CONFLICTS = {
    "not_waiting": gettext("Este resultado já foi decidido."),
    "patient_unknown": gettext("Vincule o resultado a um paciente antes de lançar."),
    "already_linked": gettext("O resultado já foi vinculado a um paciente."),
    "stale_revision": gettext("O resultado mudou desde que a página abriu. Atualize a página e tente de novo."),
    "source_exists": gettext("Já há um laboratório com este nome."),
}


def _result_conflict(error: Conflict) -> str:
    return RESULT_CONFLICTS.get(error.code, conflict_text(error))


@require_GET
@clinic_page()
def results(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Resultados recebidos: what the laboratories sent and the person may read, waiting or decided."""
    service = _service()
    try:
        service.book(actor=request.user)
    except NotFound:
        return render(request, "med_interop/empty.html", {"organization_id": organization_id})
    tab = request.GET.get("tab", "waiting")
    if tab not in dict(RESULT_TABS):
        tab = "waiting"
    rows = service.received_results(actor=request.user, waiting=tab == "waiting")
    names = {}
    known = tuple({row.patient_id for row in rows if row.patient_id is not None})
    if known:
        names = {
            item.sysid: item.display_name for item in PatientService().summaries(actor=request.user, patient_ids=known)
        }
    return render(
        request,
        "med_interop/results.html",
        {
            "organization_id": organization_id,
            "tab": tab,
            "tabs": RESULT_TABS,
            "rows": [
                {
                    "result": row,
                    "patient": names.get(row.patient_id, "") if row.patient_id else "",
                    "reasons": [REASON_TEXTS[code] for code in row.reasons if code in REASON_TEXTS],
                }
                for row in rows
            ],
            "status_domain": RECEIVED_DOMAIN,
            "section": "results",
        },
    )


def _chart_choice(request: HttpRequest) -> UUID | None:
    try:
        return UUID(request.POST.get("chart") or request.GET.get("chart") or "")
    except ValueError:
        return None


def _marker_choices(request: HttpRequest, count: int) -> tuple[tuple[int, str], ...]:
    found = []
    for index in range(count):
        value = request.POST.get(f"marker_{index}", "")
        if value == "skip":
            found.append((index, ""))
        elif value:
            found.append((index, value))
    return tuple(found)


@clinic_page()
def result(request: HttpRequest, organization_id: UUID, result_id: UUID) -> HttpResponse:
    """Conferir o resultado: the patient, the order and the marker of each value; the POST confirms it."""
    service = _service()
    try:
        review = service.received_result(actor=request.user, result_id=result_id, chart_id=_chart_choice(request))
    except NotFound:
        raise Http404 from None
    except InvalidInput:
        review = service.received_result(actor=request.user, result_id=result_id)
    form = forms.ConfirmResultForm(request.POST or None)
    chosen = {line.index: line.marker_ref for line in review.lines}
    status = 200
    if request.method == "POST":
        status = 400
        picked = _marker_choices(request, len(review.lines))
        chosen.update({index: ref or "skip" for index, ref in picked})
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.confirm_received_result(
                        actor=request.user,
                        result_id=result_id,
                        markers=picked,
                        chart_id=_chart_choice(request),
                        expected_revision=form.cleaned_data["expected_revision"],
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem escreve o prontuário do paciente lança o resultado."))
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, _result_conflict(error))
            else:
                messages.success(request, gettext("Resultado lançado no prontuário."))
                return redirect("med_interop:results", organization_id)
    patient = None
    if review.result.patient_id is not None:
        try:
            patient = PatientService().get(actor=request.user, patient_id=review.result.patient_id)
        except (NotFound, Forbidden):
            patient = None
    lines = [
        {
            "index": line.index,
            "loinc": line.loinc,
            "name": line.name,
            "value": line.value,
            "unit": line.unit,
            "value_text": line.value_text,
            "chosen": chosen.get(line.index, ""),
            "problem_text": PROBLEM_TEXTS.get(line.problem, ""),
        }
        for line in review.lines
    ]
    return render(
        request,
        "med_interop/result.html",
        {
            "organization_id": organization_id,
            "review": review,
            "patient": patient,
            "lines": lines,
            "markers": review.markers,
            "reasons": [REASON_TEXTS[code] for code in review.result.reasons if code in REASON_TEXTS],
            "form": form,
            "link_form": forms.LinkResultForm(),
            "status_domain": RECEIVED_DOMAIN,
        },
        status=status,
    )


@require_GET
@clinic_page()
def result_pdf(request: HttpRequest, organization_id: UUID, result_id: UUID) -> HttpResponse:
    """The laboratory's PDF of a waiting result, authorized on every request and never cached."""
    try:
        content = _service().received_pdf(actor=request.user, result_id=result_id)
    except NotFound:
        raise Http404 from None
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="laudo.pdf"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
@clinic_page()
def result_link(request: HttpRequest, organization_id: UUID, result_id: UUID) -> HttpResponse:
    """Tie a result whose patient was not recognized to the patient whose code the person typed."""
    form = forms.LinkResultForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Informe o código do paciente, P e números."))
        return redirect("med_interop:result", organization_id, result_id)
    found = PatientService().search(actor=request.user, query=form.cleaned_data["patient_code"], page_size=2).items
    if len(found) != 1:
        messages.error(request, gettext("Nenhum paciente com este código."))
        return redirect("med_interop:result", organization_id, result_id)
    try:
        with transaction.atomic():
            _service().link_received_result(
                actor=request.user,
                result_id=result_id,
                patient_id=found[0].sysid,
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só quem altera a Interoperabilidade vincula o resultado."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, _result_conflict(error))
    else:
        messages.success(request, gettext("Resultado vinculado ao paciente."))
    return redirect("med_interop:result", organization_id, result_id)


@require_POST
@clinic_page()
def result_dismiss(request: HttpRequest, organization_id: UUID, result_id: UUID) -> HttpResponse:
    """Discard a result that is not of this clinic: its data is erased and nothing goes to the chart."""
    try:
        with transaction.atomic():
            _service().dismiss_received_result(
                actor=request.user, result_id=result_id, expected_revision=_revision(request)
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só quem altera a Interoperabilidade descarta o resultado."))
        return redirect("med_interop:result", organization_id, result_id)
    except (InvalidInput, Conflict) as error:
        messages.error(request, _result_conflict(error) if isinstance(error, Conflict) else _errors(error))
        return redirect("med_interop:result", organization_id, result_id)
    messages.success(request, gettext("Resultado descartado."))
    return redirect("med_interop:results", organization_id)


def _labs_page(
    request: HttpRequest, organization_id: UUID, *, form: Any, secret: Any = None, status: int = 200
) -> HttpResponse:
    sources = _service().lab_sources(actor=request.user)
    hook = f"/hooks/{organization_id}/med_interop/{WEBHOOK_CODE}/"
    response = render(
        request,
        "med_interop/labs.html",
        {
            "organization_id": organization_id,
            "sources": sources,
            "secret": secret,
            "form": form,
            "token": str(uuid.uuid4()),
            "hook_url": request.build_absolute_uri(hook),
            "source_domain": SOURCE_DOMAIN,
        },
        status=status,
    )
    response["Cache-Control"] = "no-store"
    return response


def _source_admin(request: HttpRequest) -> None:
    from skeleton.service_api.access import AccessService

    if "access.manage" not in AccessService().capabilities(actor=request.user):
        raise Http404


@clinic_page()
def labs(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Interoperabilidade › Laboratórios: who sends results, and a new one (its secret shown once)."""
    _source_admin(request)
    form = forms.LabSourceForm(request.POST or None)
    try:
        if request.method == "POST":
            if form.is_valid():
                try:
                    with transaction.atomic():
                        made = _service().add_lab_source(
                            actor=request.user, name=form.cleaned_data["name"], idempotency_key=_token(request)
                        )
                except InvalidInput as error:
                    _apply_errors(form, error, {})
                except Conflict as error:
                    form.add_error(None, _result_conflict(error))
                else:
                    return _labs_page(
                        request, organization_id, form=forms.LabSourceForm(), secret=made if made.secret else None
                    )
            return _labs_page(request, organization_id, form=form, status=400)
        return _labs_page(request, organization_id, form=form)
    except (NotFound, Forbidden):
        raise Http404 from None


@require_POST
@clinic_page()
def lab_rotate(request: HttpRequest, organization_id: UUID, source_id: UUID) -> HttpResponse:
    """A new secret for the laboratory, shown once in this answer."""
    _source_admin(request)
    try:
        with transaction.atomic():
            made = _service().rotate_lab_secret(
                actor=request.user, source_id=source_id, expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except (InvalidInput, Conflict):
        messages.error(request, RESULT_CONFLICTS["stale_revision"])
        return redirect("med_interop:labs", organization_id)
    return _labs_page(request, organization_id, form=forms.LabSourceForm(), secret=made)


@require_POST
@clinic_page()
def lab_active(request: HttpRequest, organization_id: UUID, source_id: UUID) -> HttpResponse:
    """Turn the laboratory off (its calls are refused) or on again."""
    _source_admin(request)
    try:
        with transaction.atomic():
            _service().set_lab_source_active(
                actor=request.user,
                source_id=source_id,
                active=request.POST.get("active") == "1",
                expected_revision=_revision(request),
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except (InvalidInput, Conflict):
        messages.error(request, RESULT_CONFLICTS["stale_revision"])
    else:
        messages.success(request, gettext("Laboratório atualizado."))
    return redirect("med_interop:labs", organization_id)


# ------------------------------------------------------------------------------------ setup


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_interop.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Interoperabilidade" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_interop/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = [
        str(group.sysid)
        for profile in ("med_patients.physician", "med_patients.health_professional")
        if (group := access.profile_group(actor=request.user, profile_id=profile)) is not None
    ]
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
                messages.success(request, gettext("Interoperabilidade configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_interop/setup.html",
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


def _practice_uf(request: HttpRequest) -> str:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        state = SchedulingService().practice(actor=request.user).state
    except (NotFound, Forbidden):
        return ""
    return state if state in codes.UFS else ""


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Interoperabilidade: the establishment at the RNDS, for the organization's administration."""
    from skeleton.service_api.access import AccessService

    if "access.manage" not in AccessService().capabilities(actor=request.user):
        raise Http404
    service = _service()
    try:
        current = service.settings(actor=request.user)
    except NotFound:
        raise Http404 from None
    if current is not None:
        initial = {
            "cnes": current.cnes,
            "requester_id": current.requester_id,
            "environment": current.environment,
            "uf": current.uf,
            "certificate": str(current.certificate_id or ""),
        }
    else:
        initial = {"environment": "homologation", "uf": _practice_uf(request)}
    form = forms.SettingsForm(request.POST or None, initial=initial, certificates=_certificates(request))
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.configure(
                        actor=request.user,
                        cnes=values["cnes"],
                        requester_id=values["requester_id"],
                        environment=values["environment"],
                        uf=values["uf"],
                        certificate_id=UUID(values["certificate"]) if values["certificate"] else None,
                        expected_revision=current.revision if current else None,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só a administração da clínica altera a configuração da RNDS."))
            except InvalidInput as error:
                _apply_errors(form, error, {"certificate_id": "certificate"})
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Configuração da RNDS salva."))
                return redirect("med_interop:settings", organization_id)
    return render(
        request,
        "med_interop/settings.html",
        {"organization_id": organization_id, "form": form, "current": current},
        status=status,
    )
