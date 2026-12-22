"""Pages of the Prescription app: every read and write goes through PrescriptionService and the Medvita Core's services.

The prescription page has one form: every button saves what was typed first, as the encounter
editor of the Prontuário does. Another line for a medicine, or one taken out, never waits for the
rest to be right (#230): what cannot be saved yet stays on the page as typed. The catalog search goes
by POST, so the words searched never reach a URL or a log; the URLs carry only ``sysid``s.

A prescription written during an encounter goes back to it: from the draft, once issued and once sent.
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
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable

from . import forms, services
from .service_api import DOCUMENT_KIND, REFUSAL_LIMIT, PrescriptionHeader, PrescriptionInfo, PrescriptionService

# From how many days on a renewal request that waits is late, as the Prontuário counts its drafts.
LATE_DAYS = 3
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
    "already_replaced": gettext("Esta receita já foi substituída por outra: abra a que vale agora no prontuário."),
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
        count = min(int(request.POST.get("item_count", "0")), services.MAX_ITEMS + 1)
    except ValueError:
        count = 0
    return [{field: request.POST.get(f"items-{index}-{field}", "") for field in FIELDS} for index in range(count)]


def _rows(items: list[dict[str, str]], *, add: bool = False) -> list[dict[str, str]]:
    """The items of the form, with a blank one when there is none yet or ``add`` asks for it, up to the limit."""
    if (items and not add) or len(items) >= services.MAX_ITEMS:
        return items
    return [*items, {**dict.fromkeys(FIELDS, ""), "added": add}]


def _edit_url(organization_id: UUID, prescription_id: UUID) -> str:
    return reverse("med_prescription:edit", args=(organization_id, prescription_id))


def _encounter_url(request: HttpRequest, organization_id: UUID, header: Any) -> str:
    """The encounter the prescription was written in; empty without one, or once its draft was discarded.

    The Prontuário sends who does not write it, or finds it signed, to the signed encounter.
    """
    from applications.med_records.service_api import RecordsService

    if header.encounter_id is None:
        return ""
    page = RecordsService().encounters(actor=request.user, chart_id=header.chart_id)
    if not any(item.sysid == header.encounter_id for item in page.items):
        return ""
    return reverse("med_records:encounter_edit", args=(organization_id, header.encounter_id))


def _active_allergies(request: HttpRequest, chart_id: UUID) -> tuple[Any, ...]:
    """What the clinical strip of every page says the patient is allergic to, severe first."""
    from applications.med_records.service_api import RecordsService

    found = RecordsService().allergies(actor=request.user, chart_id=chart_id)
    return tuple(item for item in found if item.status == "active")


def _replaced_document(request: HttpRequest, header: Any) -> Any:
    """The issued document the draft takes the place of (its header), ``None`` for a prescription that replaces none."""
    from applications.med_records.service_api import RecordsService

    if header.document_id is None or header.status != "draft":
        return None
    records = RecordsService()
    draft = records.document_header(actor=request.user, document_id=header.document_id)
    if draft.replaces_id is None:
        return None
    return records.document_header(actor=request.user, document_id=draft.replaces_id)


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
    """An empty draft of the chart, by the actor: what the button of the chart's panel posted before #230."""
    key = request.POST.get("idempotency_key", "")[:120] or f"page-{chart_id}"
    try:
        with transaction.atomic():
            info = _service().start_prescription(actor=request.user, chart_id=chart_id, idempotency_key=key)
    except (NotFound, Forbidden, InvalidInput):
        raise Http404 from None
    return HttpResponseRedirect(_edit_url(organization_id, info.header.sysid))


@clinic_page()
def new(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID | None = None
) -> HttpResponse:
    """ "Nova receita", from the chart or from inside an encounter (#230): nothing is kept until something is saved.

    The first button pressed starts the draft, once per page opened, and goes on as the draft's own page.
    """
    from django.utils import timezone

    from applications.med_records.service_api import RecordsService

    service, actor = _service(), request.user
    try:
        chart = RecordsService().chart(actor=actor, chart_id=chart_id)
        if chart.patient_id != patient_id or not chart.writable or not service.pad(actor=actor).writable:
            raise Http404
        if request.method == "POST":
            with transaction.atomic():
                info = service.start_prescription(
                    actor=actor,
                    chart_id=chart_id,
                    encounter_id=encounter_id,
                    idempotency_key=request.POST.get("idempotency_key", "")[:120] or uuid.uuid4().hex,
                )
            return _write(request, organization_id, info)
    except (NotFound, Forbidden, InvalidInput):
        raise Http404 from None
    header = PrescriptionHeader(
        sysid=None,  # type: ignore[arg-type]  # The draft that does not exist yet.
        chart_id=chart_id,
        status="draft",
        kind="common",
        author_id=actor.pk,
        item_count=0,
        document_id=None,
        issued_at=None,
        created_at=timezone.now(),
        encounter_id=encounter_id,
    )
    blank = PrescriptionInfo(
        header=header,
        patient_id=patient_id,
        items=(),
        writable=True,
        revision=1,
        kind="common",
        controls=(),
        justification="",
    )
    context = _page(request, organization_id, blank, idempotency_key=uuid.uuid4().hex, form_url=request.path)
    if encounter_id is not None and not context["encounter_url"]:
        raise Http404
    return render(request, "med_prescription/edit.html", context)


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
    rows = [dict(row) for row in (_rows(items, add=extra.pop("add", False)) if info.writable else items)]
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
    allergies = _active_allergies(request, info.header.chart_id)
    controls = {control.number: control for control in info.controls}
    saved = [item.medication for item in info.items]
    for number, row in enumerate(rows, start=1):
        # What the lists and the chart say is of the items as saved: never beside another medicine typed over them.
        if number > len(saved) or row["medication"].strip() != saved[number - 1]:
            continue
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
        "included": {alert.medication_id for alert in info.duplicates},
        "encounter_url": _encounter_url(request, organization_id, info.header),
        "replaces": _replaced_document(request, info.header),
        "form_url": _edit_url(organization_id, info.header.sysid) if info.header.sysid else "",
        "can_add": sum(1 for row in rows if row["medication"]) < services.MAX_ITEMS,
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
def document_editor(request: HttpRequest, organization_id: UUID, document_id: UUID) -> HttpResponse:
    """The editor of the documents "Receita" (medvita-core#477): every common page of the Prontuário leads here.

    A draft goes on in the prescription that writes it. An issued one is replaced from here, by POST, with a
    new prescription that goes through the review and the issue. A draft no prescription writes (made in the
    common editor before) is only read: it was never checked against the controlled lists.
    """
    from applications.med_records.service_api import RecordsService

    service, records, actor = _service(), RecordsService(), request.user
    try:
        header = records.document_header(actor=actor, document_id=document_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    if header.kind != DOCUMENT_KIND:
        raise Http404
    try:
        prescribes = service.pad(actor=actor).writable
        draft = service.draft_for_document(actor=actor, document_id=document_id)
    except (NotFound, Forbidden):
        prescribes, draft = False, None
    if draft is not None:
        return HttpResponseRedirect(_edit_url(organization_id, draft.sysid))
    if not header.issued and header.author_id != actor.pk:
        return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, document_id)))
    error, status = "", 200
    if request.method == "POST":
        try:
            with transaction.atomic():
                info = service.replace_prescription(actor=actor, document_id=document_id)
        except (NotFound, Forbidden):
            raise Http404 from None
        except Conflict as refusal:
            error, status = _conflict(refusal) if header.issued else "", 409
        else:
            return HttpResponseRedirect(_edit_url(organization_id, info.header.sysid))
    info = records.document(actor=actor, document_id=document_id)
    chart = records.chart(actor=actor, chart_id=header.chart_id)
    starts = gettext("Abre um rascunho com os mesmos medicamentos, para você corrigir, revisar e emitir.")
    if header.issued:
        try:
            service.prescription_for_document(actor=actor, document_id=document_id)
        except NotFound:  # Written in the common editor: only the text, no medicine to bring.
            starts = gettext("Abre uma receita em branco: escreva nela os medicamentos deste texto, revise e emita.")
    encounter_url = _encounter_url(request, organization_id, header)
    new_args = [organization_id, header.patient_id, header.chart_id]
    if encounter_url:
        new_args.append(header.encounter_id)
    context = {
        "organization_id": organization_id,
        "header": info.header,
        "document": info,
        "patient": PatientService().header(actor=actor, patient_id=header.patient_id),
        "strip_allergies": _active_allergies(request, header.chart_id),
        "error": error,
        "consequences": [
            starts,
            gettext("Esta receita continua valendo até a nova ser emitida."),
            gettext(
                "Com a nova emitida, esta consta como substituída, e o link dela enviado ao paciente deixa de funcionar."
            ),
        ],
        "prescribes": prescribes and chart.writable,
        "encounter_url": encounter_url,
        "new_url": reverse(f"med_prescription:{'new_in_encounter' if encounter_url else 'new'}", args=new_args),
        "document_url": reverse("med_records:document", args=(organization_id, document_id)),
    }
    return render(request, "med_prescription/document_editor.html", context, status=status)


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
    return _write(request, organization_id, info)


def _line_action(items: list[dict[str, str]], action: str) -> bool:
    """Another line for a medicine, or one taken out (``remove_row:<index>``): whether the button asked for it."""
    if action == "add_row":
        return True
    if not action.startswith("remove_row:"):
        return False
    index = action.partition(":")[2]
    if index.isdigit() and int(index) < len(items):
        items[int(index)] = dict.fromkeys(FIELDS, "")
    return True


def _write(request: HttpRequest, organization_id: UUID, info: Any) -> HttpResponse:
    """A button of the prescription's form: what was typed is saved, then the button does its part."""
    service = _service()
    prescription_id = info.header.sysid
    edit_url = _edit_url(organization_id, prescription_id)
    action = request.POST.get("action", "save")
    kind = request.POST.get("kind") if request.POST.get("kind") in ("common", "special") else None
    justification = request.POST.get("justification")
    justification = justification[:600] if isinstance(justification, str) else None
    posted = _posted_items(request)
    lines = _line_action(posted, action)
    items = [item for item in posted if any(item[field] for field in FIELDS if field != "product_ref")]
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
            # A line asked for while the others are not finished is not a mistake to point at.
            errors=None if lines else error.errors,
            kind=kind,
            justification=justification,
            add=action == "add_row",
        )
        return render(request, "med_prescription/edit.html", context, status=200 if lines else 400)
    except Conflict as error:
        messages.error(request, _conflict(error))
        return HttpResponseRedirect(edit_url)
    if lines:
        context = _page(request, organization_id, info, query=query, add=action == "add_row")
        return render(request, "med_prescription/edit.html", context)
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
            return HttpResponseRedirect(edit_url)
        return _review_page(request, organization_id, review)
    if action.startswith("apply_favorite"):
        try:
            with transaction.atomic():
                service.apply_favorite(
                    actor=request.user,
                    prescription_id=prescription_id,
                    favorite_id=action.partition(":")[2] or request.POST.get("favorite_id", ""),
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
        return HttpResponseRedirect(edit_url)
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
        return HttpResponseRedirect(edit_url)
    if action == "save":
        messages.success(request, gettext("Rascunho da receita salvo."))
        return HttpResponseRedirect(edit_url)
    return render(request, "med_prescription/edit.html", _page(request, organization_id, info, query=query))


def _review_page(request: HttpRequest, organization_id: UUID, review: Any, status: int = 200) -> HttpResponse:
    from applications.med_records.service_api import RecordsService

    info = review.prescription
    records = RecordsService()
    document = records.document(actor=request.user, document_id=info.header.document_id)
    replaces = _replaced_document(request, info.header)
    wanted = set(review.allergy_ids)
    active = _active_allergies(request, info.header.chart_id)
    allergies = [item for item in active if item.sysid in wanted]
    context = {
        "organization_id": organization_id,
        "info": info,
        "header": info.header,
        "patient": PatientService().header(actor=request.user, patient_id=info.patient_id),
        "document": document,
        "allergies": allergies,
        # Every active one, cited or not: without them the clinical strip says that there is none.
        "strip_allergies": active,
        "encounter_url": _encounter_url(request, organization_id, info.header),
        "consequences": [
            gettext("A receita é selada e não muda mais."),
            gettext("A correção é substituir o documento."),
            *(
                [
                    gettext(
                        "O documento %(code)s passa a constar como substituído, e o link dele enviado ao "
                        "paciente deixa de funcionar."
                    )
                    % {"code": replaces.code}
                ]
                if replaces is not None
                else []
            ),
            *([gettext("A confirmação da alergia fica registrada no documento.")] if allergies else []),
        ],
        "limits": [control for control in info.controls if control.rule == "limit"],
        "control_domain": "med_prescription.control",
        "kind_domain": "med_prescription.kind",
    }
    return render(request, "med_prescription/review.html", context, status=status)


@require_POST
@clinic_page()
def issue(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """ "Emitir" of the review: the clinical document of the chart is issued, sealed.

    Back to the encounter it was written in, where it is printed and sent; else to the document's page.
    """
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
    _ask_pdf(request, info)
    encounter_url = _encounter_url(request, organization_id, info.header)
    if encounter_url:
        messages.success(request, gettext("Receita emitida. Imprima ou envie ao paciente ao lado do rascunho."))
        return HttpResponseRedirect(encounter_url)
    messages.success(request, gettext("Receita emitida. Nesta página você imprime, assina e envia ao paciente."))
    return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, info.header.document_id)))


def _ask_pdf(request: HttpRequest, info: Any) -> None:
    """Ask for the PDF as soon as the prescription is issued, so that "Enviar ao paciente" finds it ready.

    The same key the sending uses: it is never asked for twice. A refusal changes nothing here: the sending asks again.
    """
    from applications.med_records.service_api import RecordsService

    try:
        with transaction.atomic():
            RecordsService().issue_document_pdf(
                actor=request.user,
                document_id=info.header.document_id,
                idempotency_key=f"med_prescription:{info.header.sysid}",
            )
    except (Conflict, Forbidden, InvalidInput, NotFound, Unavailable):
        return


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
        return _after_refusal(request, organization_id, prescription_id)
    response = render(
        request,
        "med_prescription/shared.html",
        {
            "organization_id": organization_id,
            "info": info,
            "encounter_url": _encounter_url(request, organization_id, info.header),
            "shared": shared,
            "not_sent": NOT_SENT.get(shared.reason, ""),
            "channel_label": services.CHANNELS.get(shared.channel, ""),
        },
    )
    # The page carries the link: it is neither cached nor kept by the browser.
    response["Cache-Control"] = "no-store"
    return response


def _after_refusal(request: HttpRequest, organization_id: UUID, prescription_id: UUID) -> HttpResponse:
    """Back to where "Enviar ao paciente" was pressed: the encounter (``from``) or the document's page."""
    try:
        header = _service().prescription(actor=request.user, prescription_id=prescription_id).header
    except (NotFound, Forbidden):
        raise Http404 from None
    encounter_url = _encounter_url(request, organization_id, header) if request.POST.get("from") == "encounter" else ""
    if encounter_url:
        return HttpResponseRedirect(encounter_url)
    if header.document_id is None:
        return HttpResponseRedirect(_edit_url(organization_id, prescription_id))
    return HttpResponseRedirect(reverse("med_records:document", args=(organization_id, header.document_id)))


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
    """ "Receitas favoritas", beside the other templates of the Prontuário (#134, #230): the doctor's own only."""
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


def _since(actor: Any, moment: Any) -> tuple[str, str]:
    """How long a request waits, in days of the clinic's calendar, and the tone of its badge."""
    from applications.med_patients.service_api import clinic_local, clinic_today

    days = max(0, (clinic_today(actor=actor) - clinic_local(moment, actor=actor).date()).days)
    if days == 0:
        return gettext("Hoje"), "neutral"
    tone = "danger" if days >= LATE_DAYS else "warning"
    if days == 1:
        return gettext("Desde ontem"), tone
    return gettext("Há %(days)d dias") % {"days": days}, tone


@clinic_page()
def renewals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Renovações de receita", a tab of the Prontuário (#131, #230): what the patients asked in the portal.

    "Aprovar e abrir" makes the new draft, to check and issue; the refusal has its own page.
    """
    service = _service()
    if request.method == "POST":
        try:
            with transaction.atomic():
                renewed = service.approve_renewal(
                    actor=request.user,
                    request_id=request.POST.get("request_id", ""),
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden, InvalidInput):
            raise Http404 from None
        except Conflict as conflict:
            messages.error(request, RENEWAL_CONFLICTS.get(conflict.code, gettext("Não foi possível responder.")))
            return HttpResponseRedirect(request.path)
        messages.success(request, gettext("Receita nova aberta com os remédios da anterior. Confira e emita."))
        return HttpResponseRedirect(_edit_url(organization_id, renewed.header.sysid))
    try:
        requests = service.renewal_requests(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    rows = []
    for item in requests:
        wait, tone = _since(request.user, item.created_at)
        rows.append({"request": item, "wait": wait, "tone": tone})
    return render(request, "med_prescription/renewals.html", {"organization_id": organization_id, "rows": rows})


@clinic_page()
def renewal_refuse(request: HttpRequest, organization_id: UUID, request_id: UUID) -> HttpResponse:
    """The refusal of a renewal (#230): the reason is written for the patient, who reads it in the portal."""
    service = _service()
    list_url = reverse("med_prescription:renewals", args=(organization_id,))
    error = ""
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.refuse_renewal(
                    actor=request.user,
                    request_id=request_id,
                    reason=request.POST.get("reason", ""),
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as refused:
            error = _errors(refused)
        except Conflict as conflict:
            messages.error(request, RENEWAL_CONFLICTS.get(conflict.code, gettext("Não foi possível responder.")))
            return HttpResponseRedirect(list_url)
        else:
            messages.success(request, gettext("Pedido recusado. O paciente lê o motivo no portal."))
            return HttpResponseRedirect(list_url)
    try:
        item = service.renewal_request(actor=request.user, request_id=request_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    context = {
        "organization_id": organization_id,
        "item": item,
        "list_url": list_url,
        "error": error,
        "reason": request.POST.get("reason", "")[:REFUSAL_LIMIT],
        "limit": REFUSAL_LIMIT,
    }
    return render(request, "med_prescription/renewal_refuse.html", context, status=400 if error else 200)
