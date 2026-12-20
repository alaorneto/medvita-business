"""Pages of the Pré-consulta app: every read and write goes through IntakeService and the other apps' services.

Configurações › Pré-consulta is the administration's: the form builder, the published versions and
the form of each appointment type. A page the actor does not change is a 404, as for a missing form.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import definition as spec
from . import forms
from .integration import SETUP_STEP
from .service_api import IntakeService, QuestionInput

READER_PROFILES = ("med_patients.reception", "med_patients.physician", "med_patients.health_professional")
CONFLICTS = {
    "processing_restricted": gettext_lazy("O tratamento dos dados deste paciente está restrito. O cadastro não muda."),
    "anonymized": gettext_lazy("Paciente anonimizado. O cadastro é somente leitura."),
    "stale_revision": gettext_lazy("O formulário mudou desde que a página abriu. Atualize a página e tente de novo."),
    "form_exists": gettext_lazy("Já existe um formulário com este nome."),
    "nothing_to_publish": gettext_lazy("Nada mudou desde a última versão publicada."),
    "type_linked": gettext_lazy("Este tipo de consulta já tem formulário."),
    "already_set_up": gettext_lazy("A Pré-consulta já foi configurada nesta organização."),
    "request_exists": gettext_lazy("Este formulário já foi pedido para esta consulta. Use Gerar novo link na lista."),
    "request_closed": gettext_lazy("Este pedido já foi respondido ou cancelado."),
    "appointment_closed": gettext_lazy("A consulta já começou, foi cancelada ou concluída."),
    "no_birth_date": gettext_lazy(
        "O cadastro do paciente não tem data de nascimento, que o paciente confirma antes de responder. "
        "Complete o cadastro e tente de novo."
    ),
    "patient_unavailable": gettext_lazy(
        "O cadastro deste paciente não permite o pedido (falecido ou com o tratamento restrito)."
    ),
}
DESTINATIONS = {
    "patient": gettext_lazy("Cadastro"),
    "coverage": gettext_lazy("Convênio do cadastro"),
    "records.allergies": gettext_lazy("Alergias do prontuário"),
    "records.medications": gettext_lazy("Medicamentos do prontuário"),
}


def _service() -> IntakeService:
    return IntakeService()


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _conflict(error: Conflict) -> str:
    return str(CONFLICTS.get(error.code, gettext_lazy("A operação conflita com o estado atual.")))


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _add_errors(form: Any, error: InvalidInput, fields: dict[str, str] | None = None) -> None:
    for field, texts in error.errors.items():
        name = (fields or {}).get(field, field)
        form.add_error(name if name in form.fields else None, " ".join(str(text) for text in texts))


def _destination(code: str) -> str:
    if not code:
        return gettext("Atendimento")
    return str(DESTINATIONS.get(code) or DESTINATIONS.get(code.split(".", 1)[0], code))


def _sections(sections: Any) -> list[dict[str, Any]]:
    """The sections as the pages show them: each question with its type, condition and destination."""
    by_key = {question.key: question for section in sections for question in section.questions}
    result = []
    for section in sections:
        rows = []
        for index, question in enumerate(section.questions):
            target = by_key.get(question.condition_question)
            condition = ""
            if target is not None:
                answer = spec.value_label({"type": target.type}, question.condition_value)
                condition = gettext("Se “%(question)s” é %(answer)s") % {"question": target.label, "answer": answer}
            rows.append(
                {
                    "question": question,
                    "type": spec.type_label(question.type),
                    "condition": condition,
                    "destination": _destination(question.destination),
                    "first": index == 0,
                    "last": index == len(section.questions) - 1,
                }
            )
        result.append({"section": section, "rows": rows})
    for index, item in enumerate(result):
        item["first"], item["last"] = index == 0, index == len(result) - 1
    return result


def _definition(sections: Any) -> dict[str, Any]:
    """The draft back as a definition, for the conditions a question may take."""
    return {
        "sections": [
            {
                "key": section.key,
                "block": section.block,
                "questions": [
                    {
                        "key": question.key,
                        "type": question.type,
                        "label": question.label,
                        "choices": list(question.choices),
                        "condition": (
                            {"question": question.condition_question, "value": question.condition_value}
                            if question.condition_question
                            else None
                        ),
                    }
                    for question in section.questions
                ],
            }
            for section in sections
        ]
    }


def _kinds(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().appointment_types(actor=request.user, active_only=False))
    except (NotFound, Forbidden):
        return []


def _detail(request: HttpRequest, form_id: UUID) -> Any:
    """The form, for the administration only: anyone else gets the 404 of a missing form."""
    try:
        detail = _service().form(actor=request.user, form_id=form_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    if not detail.writable:
        raise Http404
    return detail


def _token(request: HttpRequest) -> str:
    """The key of a creation page: the one the page was drawn with, so a second submit gives the same form."""
    try:
        return str(UUID(request.POST.get("token", "")))
    except ValueError:
        return str(uuid.uuid4())


def _page(request: HttpRequest, organization_id: UUID, form: Any, **context: Any) -> HttpResponse:
    """A form page of the settings: one card, with the primary action and a way back."""
    return render(
        request,
        "med_intake/form_page.html",
        {"organization_id": organization_id, "form": form, **context},
        status=400 if request.method == "POST" else 200,
    )


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Pré-consulta" of the clinic setup assistant: the center, read by the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current=SETUP_STEP)
    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "setup_flow": flow}
    if service.is_set_up(actor=request.user):
        return render(request, "med_intake/setup.html", {**context, "done": True})
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in READER_PROFILES:
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial.append(str(group.sysid))
    form = forms.SetupForm(request.POST or None, groups=groups, initial={"reader_groups": initial})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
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
                messages.success(request, gettext("Pré-consulta configurada, com o formulário “Anamnese geral”."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(request, "med_intake/setup.html", {**context, "form": form, "done": False}, status=status)


# ------------------------------------------------------------------------------------ settings


def _settings_context(request: HttpRequest, organization_id: UUID, **given: Any) -> dict[str, Any]:
    service = _service()
    try:
        center = service.center(actor=request.user)
        rows = service.forms(actor=request.user)
        links = service.appointment_type_forms(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not center.writable:
        raise Http404
    kinds = _kinds(request)
    kind_names = {kind.sysid: kind.name for kind in kinds}
    form_names = {row.sysid: row.name for row in rows}
    linked = {link.appointment_type_id for link in links}
    unlinked = [kind for kind in kinds if kind.sysid not in linked]
    usable = [row for row in rows if row.is_active and row.published_version]
    return {
        "organization_id": organization_id,
        "center": center,
        "forms": rows,
        "usable_forms": usable,
        "unlinked_kinds": unlinked,
        "links": [
            {
                "row": link,
                "kind": kind_names.get(link.appointment_type_id, gettext("Tipo que você não lê")),
                "form": form_names.get(link.form_id, ""),
            }
            for link in links
        ],
        "link_form": given.get("link_form") or forms.TypeLinkForm(kinds=unlinked, forms_=usable),
        "can_link": bool(usable) and bool(unlinked),
    }


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Pré-consulta: the forms and the form of each appointment type."""
    if not _service().is_set_up(actor=request.user):
        return render(request, "med_intake/settings.html", {"organization_id": organization_id, "not_set_up": True})
    return render(request, "med_intake/settings.html", _settings_context(request, organization_id))


@clinic_page()
def form_new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A new form: the name and the description; the questions come on the form's page."""
    service = _service()
    try:
        if not service.center(actor=request.user).writable:
            raise Http404
    except NotFound:
        raise Http404 from None
    token = _token(request)
    form = forms.FormForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                created = service.create_form(
                    actor=request.user,
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data["description"],
                    idempotency_key=f"page-form-{token}",
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error)
        except Conflict as error:
            form.add_error("name" if error.code == "form_exists" else None, _conflict(error))
        else:
            messages.success(request, gettext("Formulário criado. Acrescente as seções e as perguntas."))
            return redirect("med_intake:form", organization_id, created.sysid)
    return _page(
        request,
        organization_id,
        form,
        token=token,
        heading=gettext("Novo formulário"),
        submit=gettext("Criar formulário"),
        back_url_name="med_intake:settings",
    )


@require_GET
@clinic_page()
def form_detail(request: HttpRequest, organization_id: UUID, form_id: UUID) -> HttpResponse:
    """The draft of a form, by section, with its versions and what the administration does with it."""
    detail = _detail(request, form_id)
    present = {section.block for section in detail.sections}
    missing = tuple(code for code in spec.BLOCKS if code not in present)
    return render(
        request,
        "med_intake/form_detail.html",
        {
            "organization_id": organization_id,
            "detail": detail,
            "form_row": detail.form,
            "next_version": detail.form.published_version + 1,
            "sections": _sections(detail.sections),
            "section_form": forms.SectionForm(),
            "block_form": forms.BlockForm(missing=missing) if missing else None,
        },
    )


@clinic_page()
def form_edit(request: HttpRequest, organization_id: UUID, form_id: UUID) -> HttpResponse:
    """The name and the description of a form."""
    current = _detail(request, form_id).form
    form = forms.FormForm(request.POST or None, initial={"name": current.name, "description": current.description})
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                _service().rename_form(
                    actor=request.user,
                    form_id=form_id,
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data["description"],
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error)
        except Conflict as error:
            form.add_error("name" if error.code == "form_exists" else None, _conflict(error))
        else:
            messages.success(request, gettext("Formulário salvo."))
            return redirect("med_intake:form", organization_id, form_id)
    return _page(
        request,
        organization_id,
        form,
        form_row=current,
        revision=current.revision,
        heading=current.name,
        submit=gettext("Salvar"),
    )


def _offset(request: HttpRequest) -> int:
    return -1 if request.POST.get("direction") == "up" else 1


@require_POST
@clinic_page()
def form_change(request: HttpRequest, organization_id: UUID, form_id: UUID) -> HttpResponse:
    """The buttons of the form's page: publish, turn off or on, and add, move or remove sections and questions."""
    service = _service()
    user, revision, op = request.user, _revision(request), request.POST.get("op", "")
    section, question = request.POST.get("section", ""), request.POST.get("question", "")
    actions: dict[str, tuple[Any, str]] = {
        "publish": (
            lambda: service.publish_form(actor=user, form_id=form_id, expected_revision=revision),
            gettext("Versão publicada. Os próximos pedidos usam esta versão."),
        ),
        "deactivate": (
            lambda: service.set_form_active(actor=user, form_id=form_id, is_active=False, expected_revision=revision),
            gettext("Formulário desativado. Nada foi apagado, e ele pode voltar quando quiser."),
        ),
        "activate": (
            lambda: service.set_form_active(actor=user, form_id=form_id, is_active=True, expected_revision=revision),
            gettext("Formulário reativado."),
        ),
        "add_section": (
            lambda: service.add_section(
                actor=user, form_id=form_id, title=request.POST.get("title", ""), expected_revision=revision
            ),
            gettext("Seção acrescentada."),
        ),
        "add_block": (
            lambda: service.add_block(
                actor=user, form_id=form_id, block=request.POST.get("block", ""), expected_revision=revision
            ),
            gettext("Bloco pronto acrescentado."),
        ),
        "move_section": (
            lambda: service.move_section(
                actor=user, form_id=form_id, section_key=section, offset=_offset(request), expected_revision=revision
            ),
            gettext("Seção movida."),
        ),
        "remove_section": (
            lambda: service.remove_section(
                actor=user, form_id=form_id, section_key=section, expected_revision=revision
            ),
            gettext("Seção removida do rascunho. As versões publicadas continuam como eram."),
        ),
        "move_question": (
            lambda: service.move_question(
                actor=user, form_id=form_id, question_key=question, offset=_offset(request), expected_revision=revision
            ),
            gettext("Pergunta movida."),
        ),
        "remove_question": (
            lambda: service.remove_question(
                actor=user, form_id=form_id, question_key=question, expected_revision=revision
            ),
            gettext("Pergunta removida do rascunho. As versões publicadas continuam como eram."),
        ),
    }
    if op not in actions:
        raise Http404
    action, done = actions[op]
    try:
        with transaction.atomic():
            action()
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, done)
    return redirect("med_intake:form", organization_id, form_id)


@clinic_page()
def section_edit(request: HttpRequest, organization_id: UUID, form_id: UUID, section_key: str) -> HttpResponse:
    """The title of a section."""
    detail = _detail(request, form_id)
    section = next((item for item in detail.sections if item.key == section_key), None)
    if section is None:
        raise Http404
    form = forms.SectionForm(request.POST or None, initial={"title": section.title})
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                _service().edit_section(
                    actor=request.user,
                    form_id=form_id,
                    section_key=section_key,
                    title=form.cleaned_data["title"],
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error)
        except Conflict as error:
            form.add_error(None, _conflict(error))
        else:
            messages.success(request, gettext("Seção salva."))
            return redirect("med_intake:form", organization_id, form_id)
    return _page(
        request,
        organization_id,
        form,
        form_row=detail.form,
        revision=detail.form.revision,
        heading=section.title,
        submit=gettext("Salvar"),
    )


@clinic_page()
def question(
    request: HttpRequest, organization_id: UUID, form_id: UUID, section_key: str = "", question_key: str = ""
) -> HttpResponse:
    """A new question at the end of ``section_key``, or the question ``question_key`` of the draft."""
    detail = _detail(request, form_id)
    current = next(
        (item for section in detail.sections for item in section.questions if item.key == question_key), None
    )
    draft = _definition(detail.sections)
    if question_key:
        if current is None or current.locked:
            raise Http404
        conditions = spec.condition_options(draft, before=question_key)
    else:
        keys = [section.key for section in detail.sections]
        if section_key not in keys or detail.sections[keys.index(section_key)].block:
            raise Http404
        # A new question goes at the end of its section: what comes before it is that section and the earlier ones.
        conditions = spec.condition_options({"sections": draft["sections"][: keys.index(section_key) + 1]})
    initial: dict[str, Any] = {"type": "short_text"}
    if current is not None:
        initial = {
            "label": current.label,
            "type": current.type,
            "required": current.required,
            "help": current.help,
            "unit": current.unit,
            "min_value": current.min_value,
            "max_value": current.max_value,
            "choices": "\n".join(current.choices),
            "condition": f"{current.condition_question}={current.condition_value}"
            if current.condition_question
            else "",
        }
    form = forms.QuestionForm(request.POST or None, initial=initial, conditions=conditions)
    if request.method == "POST" and form.is_valid():
        values = QuestionInput(**form.question_values())
        try:
            with transaction.atomic():
                if current is None:
                    _service().add_question(
                        actor=request.user,
                        form_id=form_id,
                        section_key=section_key,
                        question=values,
                        expected_revision=_revision(request),
                    )
                else:
                    _service().edit_question(
                        actor=request.user,
                        form_id=form_id,
                        question_key=question_key,
                        question=values,
                        expected_revision=_revision(request),
                    )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error, {"question": "label", "section": "label"})
        except Conflict as error:
            form.add_error(None, _conflict(error))
        else:
            messages.success(request, gettext("Pergunta salva no rascunho."))
            return redirect("med_intake:form", organization_id, form_id)
    return _page(
        request,
        organization_id,
        form,
        form_row=detail.form,
        revision=detail.form.revision,
        heading=current.label if current is not None else gettext("Nova pergunta"),
        submit=gettext("Salvar pergunta"),
    )


@require_GET
@clinic_page()
def version(request: HttpRequest, organization_id: UUID, form_id: UUID, version_id: UUID) -> HttpResponse:
    """A published version, read only: what the patients who got it answered."""
    detail = _detail(request, form_id)
    try:
        published = _service().form_version(actor=request.user, version_id=version_id)
    except NotFound:
        raise Http404 from None
    if published.version.form_id != form_id:
        raise Http404
    return render(
        request,
        "med_intake/version.html",
        {
            "organization_id": organization_id,
            "form_row": detail.form,
            "published": published,
            "sections": _sections(published.sections),
        },
    )


# ------------------------------------------------------------------------------------ appointment types


@require_POST
@clinic_page()
def type_link_add(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Give an appointment type a form, from the settings page."""
    context = _settings_context(request, organization_id)
    form = forms.TypeLinkForm(request.POST, kinds=context["unlinked_kinds"], forms_=context["usable_forms"])
    if form.is_valid():
        values = form.cleaned_data
        try:
            with transaction.atomic():
                _service().link_appointment_type(
                    actor=request.user,
                    appointment_type_id=UUID(values["appointment_type"]),
                    form_id=UUID(values["form"]),
                    days_before=values["days_before"],
                    idempotency_key=f"page-type-{values['appointment_type']}",
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error, {"appointment_type_id": "appointment_type", "form_id": "form"})
        except Conflict as error:
            form.add_error("appointment_type" if error.code == "type_linked" else None, _conflict(error))
        else:
            messages.success(request, gettext("Tipo de consulta ligado ao formulário."))
            return redirect("med_intake:settings", organization_id)
    context = _settings_context(request, organization_id, link_form=form)
    return render(request, "med_intake/settings.html", context, status=400)


@clinic_page()
def type_link(request: HttpRequest, organization_id: UUID, link_id: UUID) -> HttpResponse:
    """The form and the days of an appointment type, and whether its sending is on."""
    context = _settings_context(request, organization_id)
    item = next((item for item in context["links"] if item["row"].sysid == link_id), None)
    if item is None:
        raise Http404
    link = item["row"]
    usable = [row for row in context["forms"] if (row.is_active and row.published_version) or row.sysid == link.form_id]
    form = forms.TypeLinkEditForm(
        request.POST or None,
        forms_=usable,
        initial={"form": str(link.form_id), "days_before": link.days_before, "is_active": link.is_active},
    )
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        try:
            with transaction.atomic():
                _service().update_appointment_type_form(
                    actor=request.user,
                    link_id=link_id,
                    form_id=UUID(values["form"]),
                    days_before=values["days_before"],
                    is_active=values["is_active"],
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            _add_errors(form, error, {"form_id": "form"})
        except Conflict as error:
            form.add_error(None, _conflict(error))
        else:
            messages.success(request, gettext("Tipo de consulta salvo."))
            return redirect("med_intake:settings", organization_id)
    return _page(
        request,
        organization_id,
        form,
        revision=link.revision,
        heading=item["kind"],
        submit=gettext("Salvar"),
        back_url_name="med_intake:settings",
    )


# ------------------------------------------------------------------- send for an appointment (#173)


@never_cache
@clinic_page()
def send(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Enviar pré-consulta" of the appointment page: ask for a form and give the link, or a new one.

    The link is shown once, in the answer to the POST (never in a redirect, an address or a log):
    whoever closes the page asks for a new one, which revokes the old.
    """
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        appointment = SchedulingService().appointment(actor=request.user, appointment_id=appointment_id).appointment
        requests = service.appointment_requests(actor=request.user, appointment_id=appointment_id)
        sendable = service.sendable_forms(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    asked = {row.form_id for row in requests}
    choices = [(str(row.sysid), row.name) for row in sendable if row.sysid not in asked]
    form = forms.SendForm(request.POST if request.POST.get("op") == "request" else None, choices=choices)
    issued, error, status = None, "", 200
    if request.method == "POST":
        status = 400
        try:
            with transaction.atomic():
                if request.POST.get("op") == "resend":
                    issued = service.resend(
                        actor=request.user,
                        request_id=UUID(request.POST.get("request_id", "")),
                        expected_revision=_revision(request),
                    )
                elif form.is_valid():
                    issued = service.request_form(
                        actor=request.user,
                        appointment_id=appointment_id,
                        form_id=UUID(form.cleaned_data["form"]),
                        idempotency_key=f"page-request-{_token(request)}",
                    )
        except (NotFound, Forbidden, ValueError):
            raise Http404 from None
        except InvalidInput as invalid:
            _add_errors(form, invalid, {"form_id": "form"})
        except Conflict as conflict:
            error = _conflict(conflict)
        if issued is not None:
            status = 200
            requests = service.appointment_requests(actor=request.user, appointment_id=appointment_id)
            asked = {row.form_id for row in requests}
            choices = [(str(row.sysid), row.name) for row in sendable if row.sysid not in asked]
            form = forms.SendForm(choices=choices)
    return render(
        request,
        "med_intake/send.html",
        {
            "organization_id": organization_id,
            "appointment": appointment,
            "requests": requests,
            "form": form,
            "has_choices": bool(choices),
            "issued": issued,
            "error": error,
            "token": str(uuid.uuid4()),
        },
        status=status,
    )


@never_cache
@require_GET
@clinic_page()
def pending(request, organization_id, patient_id=None):
    try:
        rows = _service().pending(actor=request.user, patient_id=patient_id)
    except (Forbidden, NotFound):
        raise Http404 from None
    return render(
        request, "med_intake/review.html", {"organization_id": organization_id, "pending": rows, "queue": True}
    )


@never_cache
@clinic_page()
def registration(request, organization_id, request_id):
    try:
        if request.method == "POST":
            op = request.POST.get("op")
            selected = tuple(request.POST.getlist("selected"))
            if op not in ("apply", "dismiss") or (op == "apply" and not selected):
                raise InvalidInput({"selected": [gettext("Escolha o que aplicar ou dispense a revisão.")]})
            _service().review_registration(
                actor=request.user,
                request_id=request_id,
                expected_revision=_revision(request),
                coverage_token=request.POST.get("coverage", ""),
                selected=selected if op == "apply" else (),
            )
            messages.success(request, gettext("Cadastro revisado."))
            return redirect("med_intake:pending", organization_id)
        review = _service().registration(actor=request.user, request_id=request_id)
    except (Forbidden, NotFound):
        raise Http404 from None
    except (InvalidInput, Conflict) as exc:
        if isinstance(exc, Conflict) and exc.code == "stale_revision":
            messages.error(
                request, gettext("O cadastro mudou desde que a página abriu. Confira os dados antes de aplicar.")
            )
        else:
            messages.error(request, _errors(exc) if isinstance(exc, InvalidInput) else _conflict(exc))
        return redirect("med_intake:pending", organization_id)
    return render(request, "med_intake/review.html", {"organization_id": organization_id, "review": review})


@never_cache
@clinic_page()
def clinical(request, organization_id, patient_id, chart_id=None, encounter_id=None):
    try:
        if request.method == "POST" and encounter_id:
            _service().import_answer(
                actor=request.user,
                encounter_id=encounter_id,
                request_id=request.POST.get("answer"),
                selected=tuple(request.POST.getlist("selected")),
            )
            return redirect("med_records:encounter_edit", organization_id, encounter_id)
        from django.urls import NoReverseMatch, reverse

        patients = PatientService()
        header = patients.header(actor=request.user, patient_id=patient_id)
        tabs = []
        for tab in patients.page_tabs(actor=request.user, patient_id=patient_id):
            try:
                url = reverse(tab.url_name, args=(organization_id, patient_id))
            except NoReverseMatch:
                continue
            tabs.append(
                {"url": url, "current": tab.url_name == "med_intake:clinical", "icon": tab.icon, "label": tab.label}
            )
        answers = _service().clinical_answers(actor=request.user, patient_id=patient_id, encounter_id=encounter_id)
    except (Forbidden, NotFound):
        raise Http404 from None
    except (InvalidInput, Conflict) as exc:
        messages.error(request, _errors(exc) if isinstance(exc, InvalidInput) else _conflict(exc))
        return redirect("med_intake:clinical", organization_id, patient_id)
    return render(
        request,
        "med_intake/review.html",
        {
            "organization_id": organization_id,
            "answers": answers,
            "encounter_id": encounter_id,
            "patient": header,
            "patient_header": header,
            "tabs": tabs,
        },
    )
