"""Clinic pages of the patient portal: every read and write goes through PortalService and the other apps' services.

The invitation and the revocation post from the panel of the patient page and come back to it. No
personal data goes to a URL: the routes carry the ``sysid`` of the patient or of the link, and the
email is the registry's, read by the service.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_POST, require_safe

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .service_api import PortalService


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("O Portal do paciente já foi configurado nesta organização."),
        "already_active": gettext("Este destinatário já tem acesso ao portal."),
        "term_exists": gettext("Esta finalidade já tem um termo. Abra o termo para mudar o texto."),
        "not_live": gettext("Esta ligação já foi revogada."),
        "recipient_changed": gettext("O convite aberto é de outro tipo. Cancele-o antes de convidar de novo."),
        "scopes_changed": gettext("O convite aberto tem outros escopos. Cancele-o antes de convidar de novo."),
        "external_disabled": gettext(
            "O portal da organização está desligado. Peça a quem gerencia pessoas externas que o ligue em "
            "Administração › Pessoas externas."
        ),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


@require_safe
@clinic_page()
def settings_view(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The app's one screen in Configurações › Mensagens e portal: it only leads to the first tab.

    The core guards this route with ``apps.manage`` (the screen of the manifest); each tab keeps its
    own authorization.
    """
    return redirect("med_portal:settings_portal", organization_id)


@require_safe
@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The old address of the setup step (before #227): the portal is a tab of the settings now."""
    return redirect("med_portal:settings_portal", organization_id)


@clinic_page()
def settings_portal(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Mensagens e portal › Portal: the portal, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    service = PortalService()
    context: dict[str, Any] = {
        "organization_id": organization_id,
        "settings_section": "portal",
        "can_open_external": "external.manage" in AccessService().capabilities(actor=request.user),
    }
    if service.is_set_up(actor=request.user):
        return render(request, "med_portal/settings_portal.html", {**context, "done": True})
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {}
    for field, profile in (
        ("writer_groups", "med_patients.reception"),
        ("reader_groups", "med_patients.health_professional"),
    ):
        group = access.profile_group(actor=request.user, profile_id=profile)
        initial[field] = [str(group.sysid)] if group is not None else []
    form = forms.SetupForm(request.POST or None, groups=groups, initial=initial)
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
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Portal do paciente configurado."))
                return redirect("med_portal:settings_portal", organization_id)
    return render(request, "med_portal/settings_portal.html", {**context, "form": form, "done": False}, status=status)


@require_safe
@clinic_page()
def patient_access(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """The way of a notice in another app to the panel with the invitations, on the patient's page (#227)."""
    return redirect("med_patients:detail", organization_id, patient_id)


@require_POST
@clinic_page()
def invite(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """ "Convidar" in the patient's panel: the invitation to the registry's email; back to the patient."""
    try:
        with transaction.atomic():
            PortalService().invite(
                actor=request.user,
                patient_id=patient_id,
                recipient=request.POST.get("recipient", "")[:40],
                idempotency_key=f"page-invite-{request.POST.get('nonce', '')[:40]}",
                scopes=tuple(request.POST.getlist("scopes")[:3]),
                channel=request.POST.get("channel", "email")[:8],
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        if request.POST.get("channel") == "phone":
            messages.success(request, gettext("Convite enviado pelo WhatsApp ao telefone do cadastro."))
        else:
            messages.success(request, gettext("Convite enviado ao e-mail do cadastro."))
    return redirect("med_patients:detail", organization_id, patient_id)


@require_POST
@clinic_page()
def revoke(request: HttpRequest, organization_id: UUID, link_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            link = PortalService().revoke(actor=request.user, link_id=link_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
        try:
            return redirect("med_patients:detail", organization_id, UUID(request.POST.get("patient_id", "")))
        except ValueError:
            raise Http404 from None
    messages.success(request, gettext("Acesso ao portal revogado para este paciente."))
    return redirect("med_patients:detail", organization_id, link.patient_id)


def _free_purposes(request: HttpRequest, rows: tuple[Any, ...]) -> list[Any]:
    """The consent purposes without a term yet: each one takes only one."""
    taken = {row.purpose for row in rows}
    return [item for item in PatientService().consent_purposes(actor=request.user) if item.code not in taken]


@require_safe
@clinic_page()
def settings_terms(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Mensagens e portal › Termos (#132): the terms, and "Novo termo"."""
    service = PortalService()
    context: dict[str, Any] = {"organization_id": organization_id, "settings_section": "terms"}
    try:
        portal = service.portal(actor=request.user)
        rows = service.terms(actor=request.user)
    except NotFound:
        return render(request, "med_portal/settings_terms.html", {**context, "not_set_up": True})
    can_add = portal.writable and bool(_free_purposes(request, rows))
    context |= {"terms": rows, "writable": portal.writable, "can_add": can_add}
    return render(request, "med_portal/settings_terms.html", context)


@clinic_page()
def settings_term_new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A new term, for a purpose that has none."""
    service = PortalService()
    try:
        portal = service.portal(actor=request.user)
        purposes = _free_purposes(request, service.terms(actor=request.user))
    except NotFound:
        raise Http404 from None
    if not portal.writable:
        raise Http404
    form = forms.TermForm(request.POST or None, purposes=purposes)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.create_term(
                        actor=request.user,
                        purpose=form.cleaned_data["purpose"],
                        title=form.cleaned_data["title"],
                        body=form.cleaned_data["body"],
                        idempotency_key=f"page-term-{request.POST.get('nonce', '')[:40]}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Termo publicado no portal."))
                return redirect("med_portal:settings_terms", organization_id)
    context = {
        "organization_id": organization_id,
        "settings_section": "terms",
        "form": form,
        "nonce": request.POST.get("nonce") or uuid4().hex,
    }
    return render(request, "med_portal/settings_term_new.html", context, status=status)


@clinic_page()
def settings_term(request: HttpRequest, organization_id: UUID, term_id: UUID) -> HttpResponse:
    """A term: a new version of the text, or turn it off and on."""
    service = PortalService()
    try:
        portal = service.portal(actor=request.user)
        found = next((row for row in service.terms(actor=request.user) if row.sysid == term_id), None)
    except NotFound:
        raise Http404 from None
    if found is None:
        raise Http404
    form = forms.TermForm(
        request.POST if request.method == "POST" and "toggle" not in request.POST else None,
        editing=True,
        initial={"title": found.title, "body": found.body},
    )
    status = 200
    if request.method == "POST":
        if not portal.writable:
            raise Http404
        status = 400
        try:
            with transaction.atomic():
                if "toggle" in request.POST:
                    service.set_term_active(
                        actor=request.user,
                        term_id=term_id,
                        is_active=not found.is_active,
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Situação do termo alterada."))
                    return redirect("med_portal:settings_term", organization_id, term_id)
                if form.is_valid():
                    changed = service.publish_term_version(
                        actor=request.user,
                        term_id=term_id,
                        title=form.cleaned_data["title"],
                        body=form.cleaned_data["body"],
                        expected_revision=_revision(request),
                    )
                    if changed.version == found.version:
                        messages.info(request, gettext("O texto não mudou; a versão continua a mesma."))
                    else:
                        messages.success(request, gettext("Versão nova publicada; o portal pede o aceite de novo."))
                    return redirect("med_portal:settings_term", organization_id, term_id)
        except (NotFound, Forbidden):
            raise Http404 from None
        except (InvalidInput, Conflict) as error:
            text = conflict_text(error) if isinstance(error, Conflict) else _errors(error)
            if "toggle" in request.POST:
                # The button has no form to show the refusal in: the page comes back as the term is now.
                messages.error(request, text)
                return redirect("med_portal:settings_term", organization_id, term_id)
            form.add_error(None, text)
    context = {
        "organization_id": organization_id,
        "settings_section": "terms",
        "term": found,
        "form": form,
        "writable": portal.writable,
    }
    return render(request, "med_portal/settings_term.html", context, status=status)
