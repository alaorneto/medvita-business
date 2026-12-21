"""Pages of the Prescription app: every read and write goes through PrescriptionService and the Medvita Core's services.

The prescription page has one form: every button saves what was typed first, as the encounter
editor of the Prontuário does. The catalog search goes by POST, so the words searched never reach a
URL or a log; the URLs carry only ``sysid``s.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms, services
from .service_api import PrescriptionService

BLANK_ROWS = 2
FIELDS = ("medication", "product_ref", "presentation", "quantity", "route", "dosage")
CONFLICTS = {
    "stale_revision": gettext("A receita mudou desde que a página abriu. Atualize a página e tente de novo."),
    "issued": gettext("A receita já foi emitida e não muda."),
    "allergy": gettext("A receita cita substância de alergia ativa do paciente: confirme o aviso para emitir."),
    "professional_required": gettext("Para emitir, cadastre a sua ficha de profissional com o conselho."),
    "limit_unconfirmed": gettext("Confirme que cada item com limite de adendo está dentro dele para emitir."),
    "already_set_up": gettext("A Prescrição já foi configurada nesta organização."),
    "not_issued": gettext("Só a receita emitida vai ao paciente."),
    "pdf_pending": gettext("O PDF da receita está sendo gerado. Envie de novo em instantes."),
    "link_unavailable": gettext("A organização não tem endereço público para o link. Fale com o suporte."),
}
# Why the link did not go (#104, #183): the reasons of ``send_notice`` of Medvita Core, and a failed send.
NOT_SENT = {
    "anonymized": gettext("O cadastro do paciente foi anonimizado."),
    "deceased": gettext("O paciente consta como falecido no cadastro."),
    "restricted": gettext("O tratamento dos dados do paciente está restrito."),
    "no_consent": gettext("O paciente não consentiu com o contato da clínica."),
    "guardian_required": gettext("O paciente é menor e não tem responsável legal com contato no cadastro."),
    "no_channel": gettext("O cadastro do paciente não tem contato para o canal preferido."),
    "no_sender": gettext("A clínica não tem envio automático pelo canal preferido do paciente."),
    "send_failed": gettext("O envio automático falhou agora. Tente de novo em instantes."),
}


def _service() -> PrescriptionService:
    return PrescriptionService()


# Refusals whose detail the service writes for the page (item numbers, never a substance).
DETAILED = frozenset({"notification_required", "proscribed", "address_required"})


def _conflict(error: Conflict) -> str:
    if error.code in DETAILED:
        return str(error)
    return str(CONFLICTS.get(error.code, gettext("A operação conflita com o estado atual.")))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _posted_items(request: HttpRequest) -> list[dict[str, str]]:
    try:
        count = min(int(request.POST.get("item_count", "0")), services.MAX_ITEMS + BLANK_ROWS)
    except ValueError:
        count = 0
    return [{field: request.POST.get(f"items-{index}-{field}", "") for field in FIELDS} for index in range(count)]


def _rows(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """The items and the blank rows of the form, up to the limit."""
    blank = dict.fromkeys(FIELDS, "")
    room = max(0, services.MAX_ITEMS - len(items))
    return [*items, *([blank] * min(BLANK_ROWS, room))]


def _item_dict(item: Any) -> dict[str, str]:
    return {field: getattr(item, field) for field in FIELDS}


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Prescrição" of the clinic setup assistant: the pad, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_prescription.pad")
    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "setup_flow": flow}
    if service.is_set_up(actor=request.user):
        return render(request, "med_prescription/setup.html", {**context, "done": True})
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    writers, readers = [], []
    for profile, bucket in (("med_patients.physician", writers), ("med_patients.health_professional", readers)):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            bucket.append(str(group.sysid))
    form = forms.SetupForm(
        request.POST or None, groups=groups, initial={"writer_groups": writers, "reader_groups": readers}
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        writer_group_ids=tuple(UUID(value) for value in form.cleaned_data["writer_groups"]),
                        reader_group_ids=tuple(UUID(value) for value in form.cleaned_data["reader_groups"]),
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                if flow is not None and flow.next_url:
                    return HttpResponseRedirect(flow.next_url)
                return render(request, "med_prescription/setup.html", {**context, "done": True})
    return render(request, "med_prescription/setup.html", {**context, "form": form}, status=status)


# ------------------------------------------------------------------------------ prescription


@require_POST
@clinic_page()
def start(request: HttpRequest, organization_id: UUID, chart_id: UUID) -> HttpResponse:
    """The button "Nova receita" of the chart's panel: an empty draft of the chart, by the actor."""
    key = request.POST.get("idempotency_key", "")[:120] or f"page-{chart_id}"
    try:
        with transaction.atomic():
            info = _service().start_prescription(actor=request.user, chart_id=chart_id, idempotency_key=key)
    except (NotFound, Forbidden, InvalidInput):
        raise Http404 from None
    return HttpResponseRedirect(reverse("med_prescription:edit", args=(organization_id, info.header.sysid)))


def _favorites(request: HttpRequest) -> tuple[Any, ...]:
    try:
        return _service().favorites(actor=request.user)
    except (NotFound, Forbidden):
        return ()


def _page(request: HttpRequest, organization_id: UUID, info: Any, **extra: Any) -> dict[str, Any]:
    from applications.med_records.service_api import RecordsService

    records = RecordsService()
    medications = ()
    if info.writable:
        medications = tuple(
            item
            for item in records.medications(actor=request.user, chart_id=info.header.chart_id)
            if item.status == "active"
        )
    patient = PatientService().header(actor=request.user, patient_id=info.patient_id)
    items = extra.pop("items", None)
    if items is None:
        items = [_item_dict(item) for item in info.items]
    rows = [dict(row) for row in (_rows(items) if info.writable else items)]
    general: list[str] = []
    justification_errors: list[str] = []
    for key, texts in (extra.pop("errors", None) or {}).items():
        parts = key.split(".")
        if key == "justification":
            justification_errors.extend(str(text) for text in texts)
        elif len(parts) == 3 and parts[1].isdigit() and 0 < int(parts[1]) <= len(rows):
            rows[int(parts[1]) - 1].setdefault("errors", []).extend(str(text) for text in texts)
        else:
            general.extend(str(text) for text in texts)
    allergies = tuple(
        item for item in records.allergies(actor=request.user, chart_id=info.header.chart_id) if item.status == "active"
    )
    controls = {control.number: control for control in info.controls}
    for number, row in enumerate(rows, start=1):
        if number in controls and controls[number].matches:
            row["control"] = controls[number]
        row["duplicates"] = [alert for alert in info.duplicates if alert.number == number]
    kind = extra.pop("kind", None) or ("special" if info.kind == "special" else "common")
    justification = extra.pop("justification", None)
    if justification is None:
        justification = info.justification
    return {
        "organization_id": organization_id,
        "info": info,
        "header": info.header,
        "patient": patient,
        "rows": rows,
        "item_errors": any(row.get("errors") for row in rows) or bool(justification_errors),
        "general_errors": general,
        "strip_allergies": allergies,
        "medications": medications,
        "favorites": _favorites(request) if info.writable else (),
        "routes": services.ROUTES,
        "catalog_version": _service().catalog_version(actor=request.user),
        "status_domain": "med_prescription.prescription",
        "control_domain": "med_prescription.control",
        "kind_domain": "med_prescription.kind",
        "kind": kind,
        "justification": justification,
        "justification_errors": justification_errors,
        "forced_special": any(control.rule in ("special", "limit") for control in info.controls),
        **extra,
    }


def _from_medication(request: HttpRequest, info: Any, medication_id: str) -> dict[str, str] | None:
    from applications.med_records.service_api import RecordsService

    for item in RecordsService().medications(actor=request.user, chart_id=info.header.chart_id):
        if str(item.sysid) == medication_id and item.status == "active":
            return {
                "medication": item.name,
                "product_ref": "",
                "presentation": item.dose,
                "quantity": "",
                "route": item.route,
                "dosage": item.frequency,
            }
    return None


def _from_product(request: HttpRequest, product_id: str, query: str) -> dict[str, str] | None:
    if len(query.strip()) < 2:
        return None
    for option in _service().search_medications(actor=request.user, query=query, limit=50):
        if str(option.sysid) == product_id:
            name = option.product
            if option.active_ingredient and services.fold(option.active_ingredient) != services.fold(option.product):
                name = f"{option.product} ({option.active_ingredient})"
            return {
                "medication": name[:200],
                "product_ref": str(option.sysid),
                "presentation": option.forms[0] if len(option.forms) == 1 else "",
                "quantity": "",
                "route": "",
                "dosage": "",
            }
    return None


@clinic_page()
def edit(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """The prescription: the items, the chart's medicines in use and the catalog search; issued, read only."""
    service = _service()
    try:
        info = service.prescription(actor=request.user, prescription_id=prescription_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    if request.method != "POST":
        return render(request, "med_prescription/edit.html", _page(request, organization_id, info))
    if not info.writable:
        raise Http404
    action = request.POST.get("action", "save")
    kind = request.POST.get("kind") if request.POST.get("kind") in ("common", "special") else None
    justification = request.POST.get("justification")
    justification = justification[:600] if isinstance(justification, str) else None
    items = [item for item in _posted_items(request) if any(item[field] for field in FIELDS if field != "product_ref")]
    query = request.POST.get("query", "")[:100]
    results: tuple[Any, ...] = ()
    if action.startswith("add_medication:"):
        added = _from_medication(request, info, action.partition(":")[2])
        if added is not None:
            items.append(added)
    elif action.startswith("add_product:"):
        added = _from_product(request, action.partition(":")[2], query)
        if added is not None:
            items.append(added)
            query = ""
    try:
        with transaction.atomic():
            info = service.update_prescription(
                actor=request.user,
                prescription_id=prescription_id,
                items=tuple(items),
                expected_revision=_revision(request),
                kind=kind,
                justification=justification,
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        context = _page(
            request,
            organization_id,
            info,
            items=items,
            query=query,
            errors=error.errors,
            kind=kind,
            justification=justification,
        )
        return render(request, "med_prescription/edit.html", context, status=400)
    except Conflict as error:
        messages.error(request, _conflict(error))
        return HttpResponseRedirect(request.path)
    if action == "search":
        try:
            results = service.search_medications(actor=request.user, query=query) if query.strip() else ()
        except InvalidInput as error:
            messages.error(request, _errors(error))
        return render(
            request,
            "med_prescription/edit.html",
            _page(request, organization_id, info, query=query, results=results, searched=True),
        )
    if action == "review":
        try:
            with transaction.atomic():
                review = service.review_prescription(
                    actor=request.user, prescription_id=prescription_id, expected_revision=info.revision
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            context = _page(request, organization_id, info, errors=error.errors)
            return render(request, "med_prescription/edit.html", context, status=400)
        except Conflict as error:
            messages.error(request, _conflict(error))
            return HttpResponseRedirect(request.path)
        return _review_page(request, organization_id, review)
    if action == "apply_favorite":
        try:
            with transaction.atomic():
                service.apply_favorite(
                    actor=request.user,
                    prescription_id=prescription_id,
                    favorite_id=request.POST.get("favorite_id", ""),
                    expected_revision=info.revision,
                )
        except (NotFound, Forbidden):
            messages.error(request, gettext("Escolha um dos seus favoritos."))
        except InvalidInput as error:
            messages.error(request, _errors(error))
        except Conflict as error:
            messages.error(request, _conflict(error))
        else:
            messages.success(request, gettext("Favorito aplicado: confira a quantidade e a posologia."))
        return HttpResponseRedirect(request.path)
    if action == "save_favorite":
        try:
            with transaction.atomic():
                saved = service.save_favorite(
                    actor=request.user,
                    name=request.POST.get("favorite_name", "")[:200],
                    items=tuple(_item_dict(item) for item in info.items),
                    idempotency_key=str(uuid.uuid4()),
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            messages.error(request, _errors(error))
        else:
            messages.success(
                request,
                gettext("Favorito “%(name)s” salvo com %(count)s item(ns).")
                % {"name": saved.name, "count": len(saved.items)},
            )
        return HttpResponseRedirect(request.path)
    if action == "save":
        messages.success(request, gettext("Rascunho da receita salvo."))
        return HttpResponseRedirect(request.path)
    return render(request, "med_prescription/edit.html", _page(request, organization_id, info, query=query))


def _review_page(request: HttpRequest, organization_id: UUID, review: Any, status: int = 200) -> HttpResponse:
    from applications.med_records.service_api import RecordsService

    info = review.prescription
    records = RecordsService()
    document = records.document(actor=request.user, document_id=info.header.document_id)
    wanted = set(review.allergy_ids)
    allergies = [
        item for item in records.allergies(actor=request.user, chart_id=info.header.chart_id) if item.sysid in wanted
    ]
    context = {
        "organization_id": organization_id,
        "info": info,
        "header": info.header,
        "patient": PatientService().header(actor=request.user, patient_id=info.patient_id),
        "document": document,
        "allergies": allergies,
        "limits": [control for control in info.controls if control.rule == "limit"],
        "control_domain": "med_prescription.control",
        "kind_domain": "med_prescription.kind",
    }
    return render(request, "med_prescription/review.html", context, status=status)


@require_POST
@clinic_page()
def issue(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """ "Emitir" of the review: the clinical document of the chart is issued; its page has the PDF and the signature."""
    service = _service()
    confirmed = []
    for value in request.POST.getlist("confirmed_allergy")[:50]:
        try:
            confirmed.append(UUID(value))
        except ValueError:
            continue
    try:
        with transaction.atomic():
            info = service.issue_prescription(
                actor=request.user,
                prescription_id=prescription_id,
                expected_revision=_revision(request),
                confirmed_allergy_ids=tuple(confirmed),
                limits_confirmed=request.POST.get("limits_confirmed") == "1",
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
        return HttpResponseRedirect(reverse("med_prescription:edit", args=(organization_id, prescription_id)))
    except Conflict as error:
        messages.error(request, _conflict(error))
        if error.code in ("allergy", "limit_unconfirmed"):
            try:
                with transaction.atomic():
                    review = service.review_prescription(
                        actor=request.user, prescription_id=prescription_id, expected_revision=_revision(request)
                    )
            except (Conflict, InvalidInput):
                review = None
            if review is not None:
                return _review_page(request, organization_id, review, status=409)
        return HttpResponseRedirect(reverse("med_prescription:edit", args=(organization_id, prescription_id)))
    messages.success(request, gettext("Receita emitida. Gere o PDF e assine com ICP-Brasil no painel do documento."))
    return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, info.header.document_id)))


@require_POST
@clinic_page()
def share(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """ "Enviar ao paciente" of the document panel (#104): the link goes by e-mail or is shown here, once."""
    try:
        with transaction.atomic():
            info = _service().prescription(actor=request.user, prescription_id=prescription_id)
            shared = _service().share_prescription(actor=request.user, prescription_id=prescription_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
        document_id = None
        try:
            document_id = (
                _service().prescription(actor=request.user, prescription_id=prescription_id).header.document_id
            )
        except (NotFound, Forbidden):
            pass
        if document_id is None:
            return HttpResponseRedirect(reverse("med_prescription:edit", args=(organization_id, prescription_id)))
        return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, document_id)))
    response = render(
        request,
        "med_prescription/shared.html",
        {
            "organization_id": organization_id,
            "info": info,
            "shared": shared,
            "not_sent": NOT_SENT.get(shared.reason, ""),
            "channel_label": services.CHANNELS.get(shared.channel, ""),
        },
    )
    # The page carries the link: it is neither cached nor kept by the browser.
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@clinic_page()
def revoke_link(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """ "Revogar o link" of the document panel (#104)."""
    try:
        with transaction.atomic():
            info = _service().revoke_link(actor=request.user, prescription_id=prescription_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    messages.success(request, gettext("Link revogado. Ele não entrega mais a receita."))
    return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, info.header.document_id)))


@clinic_page()
def favorite_list(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The doctor's own favorites and protocols (#134); "Arquivar" takes one out of the list."""
    service = _service()
    if request.method == "POST":
        try:
            revision = int(request.POST.get("expected_revision", ""))
        except ValueError:
            revision = 0
        try:
            with transaction.atomic():
                retired = service.retire_favorite(
                    actor=request.user, favorite_id=request.POST.get("favorite_id", ""), expected_revision=revision
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except (InvalidInput, Conflict):
            messages.error(request, gettext("O favorito mudou desde que a página abriu. Tente de novo."))
        else:
            messages.success(request, gettext("Favorito “%(name)s” arquivado.") % {"name": retired.name})
        return HttpResponseRedirect(request.path)
    try:
        rows = service.favorites(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    return render(request, "med_prescription/favorites.html", {"organization_id": organization_id, "favorites": rows})


RENEWAL_CONFLICTS = {
    "renewal_decided": gettext("O pedido já foi respondido."),
    "stale_revision": gettext("O pedido mudou desde que a página abriu. Tente de novo."),
}


def renewals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The author's queue of renewal requests from the portal (#131): approve opens the new draft, refuse tells why."""
    service = _service()
    if request.method == "POST":
        try:
            revision = int(request.POST.get("expected_revision", ""))
        except ValueError:
            revision = 0
        request_id = request.POST.get("request_id", "")
        try:
            with transaction.atomic():
                if request.POST.get("decision") == "approve":
                    renewed = service.approve_renewal(
                        actor=request.user, request_id=request_id, expected_revision=revision
                    )
                else:
                    service.refuse_renewal(
                        actor=request.user,
                        request_id=request_id,
                        reason=request.POST.get("reason", ""),
                        expected_revision=revision,
                    )
                    renewed = None
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput:
            messages.error(request, gettext("Escreva o motivo da recusa (até 200 caracteres)."))
        except Conflict as conflict:
            messages.error(request, RENEWAL_CONFLICTS.get(conflict.code, gettext("Não foi possível responder.")))
        else:
            if renewed is not None:
                messages.success(request, gettext("Receita nova aberta com os itens da anterior. Confira e emita."))
                return HttpResponseRedirect(
                    reverse("med_prescription:edit", args=(organization_id, renewed.header.sysid))
                )
            messages.success(request, gettext("Pedido recusado. O paciente vê o motivo no portal."))
        return HttpResponseRedirect(request.path)
    try:
        rows = service.renewal_requests(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    return render(request, "med_prescription/renewals.html", {"organization_id": organization_id, "requests": rows})
