"""Pages of the Digital signature app: every read and write goes through SignatureService.

- **Configuração › Prontuário › Assinatura digital** (the administrator): the clinic's A1 for the NFS-e.
- **Assinatura digital**, in the account menu, under Você (each professional): their account at the PSC and the
  authorization of the session. The PSC's return comes back to ``psc/return/`` of the organization.

No page shows a key, a token, a code, a password or the holder's CPF or CNPJ.
"""

from __future__ import annotations

import base64
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable

from . import backends, forms
from .models import Authorization, Certificate
from .service_api import SignatureService

READER_PROFILES = ("med_patients.physician", "med_patients.health_professional")
# How often the waiting page looks again, in seconds.
REFRESH = 2

# Why an authorization did not work, as the professional reads it.
AUTHORIZATION_ERRORS = {
    "denied": gettext_lazy("Você não autorizou no provedor. Autorize de novo quando for assinar."),
    "not_configured": gettext_lazy("O provedor ainda não está configurado nesta plataforma. Fale com o suporte."),
    "not_a_person": gettext_lazy("O certificado autorizado não é de pessoa física. Escolha no provedor o seu e-CPF."),
    "holder_mismatch": gettext_lazy(
        "O certificado autorizado não é do mesmo CPF que autorizou. Entre no provedor com a sua própria conta."
    ),
    "certificate_expired": gettext_lazy("O certificado está vencido. Renove-o no provedor e autorize de novo."),
    "no_certificate": gettext_lazy(
        "O provedor não devolveu o certificado autorizado. Confira no provedor se ele está ativo e autorize de novo."
    ),
    "unauthorized": gettext_lazy("O provedor não aceitou a autorização. Autorize de novo."),
    "timed_out": gettext_lazy("A autorização não foi concluída a tempo. Autorize de novo."),
    "expired": gettext_lazy("A autorização venceu. Autorize de novo para assinar."),
    "replaced": gettext_lazy("Uma autorização mais nova substituiu esta."),
    "retired": gettext_lazy("A conta foi retirada. Ligue uma conta para assinar."),
}
# Said with every one of them (#230): a failed or ended authorization leaves unsigned what waited for it.
NOTHING_SIGNED = {
    Authorization.Status.FAILED: gettext_lazy("Nenhum documento foi assinado."),
    Authorization.Status.ENDED: gettext_lazy("O que faltava assinar continua sem assinatura."),
}
CONFLICTS = {
    "stale_revision": gettext_lazy("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
    "account_exists": gettext_lazy("Você já tem uma conta ligada neste provedor."),
    "certificate_retired": gettext_lazy("Esta conta foi retirada."),
}
STATUS = {
    # The five fixed tones of the base.
    "pending": "pending",
    "active": "active",
    "retired": "withdrawn",
}


def _service() -> SignatureService:
    return SignatureService()


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _conflict(error: Conflict) -> str:
    return str(CONFLICTS.get(error.code, gettext_lazy("A operação conflita com o estado atual.")))


def _provider_label(code: str) -> str:
    if code == "a1":
        return gettext("A1 da clínica")
    backend = backends.backend_for(code)
    return backend.label if backend is not None else code


def _row(item: Any) -> dict[str, Any]:
    labels = dict(Certificate.Status.choices)
    return {
        "item": item,
        "provider": _provider_label(item.provider),
        "status": STATUS.get(item.status, item.status),
        "status_label": labels.get(item.status, item.status),
    }


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Assinatura digital" of the clinic setup assistant: the vault, read by the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_signature.vault")
    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "setup_flow": flow}
    if service.is_set_up(actor=request.user):
        return render(request, "med_signature/setup.html", {**context, "done": True})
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
            except Conflict:
                form.add_error(None, gettext("A Assinatura digital já foi configurada nesta organização."))
            else:
                messages.success(request, gettext("Assinatura digital configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(request, "med_signature/setup.html", {**context, "form": form, "done": False}, status=status)


# ------------------------------------------------------------------------------------ settings: the clinic's A1


def _settings_context(request: HttpRequest, organization_id: UUID, form: Any = None) -> dict[str, Any]:
    service = _service()
    try:
        vault = service.vault(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not vault.writable:
        raise Http404
    rows = [_row(item) for item in service.certificates(actor=request.user) if item.kind == "company"]
    return {
        "organization_id": organization_id,
        "vault": vault,
        "rows": rows,
        "form": form or forms.CompanyCertificateForm(),
    }


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configuração › Prontuário › Assinatura digital: the clinic's A1, its validity, and sending a new one."""
    if request.method != "POST":
        return render(request, "med_signature/settings.html", _settings_context(request, organization_id))
    form = forms.CompanyCertificateForm(request.POST, request.FILES)
    if form.is_valid():
        data = form.cleaned_data["pfx"]
        try:
            with transaction.atomic():
                _service().register_company_certificate(
                    actor=request.user,
                    pfx_base64=base64.b64encode(data).decode("ascii"),
                    password=form.cleaned_data["password"],
                    idempotency_key=f"page-a1-{organization_id}",
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            for field, texts in error.errors.items():
                form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
        else:
            messages.success(request, gettext("Certificado A1 da clínica gravado."))
            return redirect("med_signature:settings", organization_id)
    context = _settings_context(request, organization_id, form=form)
    return render(request, "med_signature/settings.html", context, status=400)


@require_POST
@clinic_page()
def settings_retire(request: HttpRequest, organization_id: UUID, certificate_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().retire_certificate(
                actor=request.user, certificate_id=certificate_id, expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, gettext("Certificado retirado. A chave foi apagada do cofre."))
    return redirect("med_signature:settings", organization_id)


# ------------------------------------------------------------------------------------ the professional's page


def _providers() -> tuple[tuple[str, str], ...]:
    return tuple((code, _provider_label(code)) for code in backends.PROVIDERS)


def _mine_context(request: HttpRequest, organization_id: UUID, form: Any = None) -> dict[str, Any]:
    service = _service()
    try:
        service.vault(actor=request.user)
        rows = [_row(item) for item in service.certificates(actor=request.user) if item.kind == "cloud"]
    except NotFound:
        raise Http404 from None
    return {
        "organization_id": organization_id,
        "rows": rows,
        "link_form": form or forms.LinkAccountForm(providers=_providers()),
        "authorize_form": forms.AuthorizeForm(),
    }


@require_GET
@clinic_page()
def mine(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Assinatura digital: the professional's accounts at the PSC and the session of each one."""
    return render(request, "med_signature/mine.html", _mine_context(request, organization_id))


@require_POST
@clinic_page()
def mine_link(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    form = forms.LinkAccountForm(request.POST, providers=_providers())
    if form.is_valid():
        try:
            with transaction.atomic():
                _service().link_account(
                    actor=request.user,
                    provider=form.cleaned_data["provider"],
                    idempotency_key=f"page-link-{form.cleaned_data['provider']}",
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            form.add_error("provider", _errors(error))
        except Conflict as error:
            form.add_error(None, _conflict(error))
        else:
            messages.success(request, gettext("Conta ligada. Autorize o uso para trazer o certificado."))
            return redirect("med_signature:mine", organization_id)
    return render(request, "med_signature/mine.html", _mine_context(request, organization_id, form=form), status=400)


@require_POST
@clinic_page()
def mine_authorize(request: HttpRequest, organization_id: UUID, certificate_id: UUID) -> HttpResponse:
    form = forms.AuthorizeForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Escolha por quanto tempo autorizar."))
        return redirect("med_signature:mine", organization_id)
    try:
        with transaction.atomic():
            started = _service().authorize_url(
                actor=request.user,
                certificate_id=certificate_id,
                return_url=reverse("med_signature:mine", args=(organization_id,)),
                lifetime=form.cleaned_data["lifetime"],
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Unavailable:
        messages.error(
            request, gettext("A plataforma ainda não tem endereço público para o provedor voltar. Fale com o suporte.")
        )
        return redirect("med_signature:mine", organization_id)
    except Conflict as error:
        messages.error(request, _conflict(error))
        return redirect("med_signature:mine", organization_id)
    return redirect("med_signature:authorization", organization_id, started.sysid)


@require_POST
@clinic_page()
def mine_end(request: HttpRequest, organization_id: UUID, authorization_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().end_authorization(actor=request.user, authorization_id=authorization_id)
    except NotFound:
        raise Http404 from None
    messages.success(request, gettext("Sessão encerrada. Nada mais é assinado com ela."))
    return redirect("med_signature:mine", organization_id)


@require_POST
@clinic_page()
def mine_retire(request: HttpRequest, organization_id: UUID, certificate_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().retire_certificate(
                actor=request.user, certificate_id=certificate_id, expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, gettext("Conta retirada."))
    return redirect("med_signature:mine", organization_id)


@require_GET
@clinic_page()
def authorization(request: HttpRequest, organization_id: UUID, authorization_id: UUID) -> HttpResponse:
    """Follow one authorization: to the PSC when its address is ready, back to the page when it ends."""
    try:
        item = _service().authorization(actor=request.user, authorization_id=authorization_id)
    except NotFound:
        raise Http404 from None
    back = item.return_path or reverse("med_signature:mine", args=(organization_id,))
    if item.status == Authorization.Status.PENDING and item.authorize_url:
        return HttpResponseRedirect(item.authorize_url)
    if item.status == Authorization.Status.ACTIVE:
        messages.success(request, gettext("Assinatura autorizada no provedor."))
        return redirect(back)
    if item.status in (Authorization.Status.FAILED, Authorization.Status.ENDED):
        text = AUTHORIZATION_ERRORS.get(item.error, gettext_lazy("A autorização não foi concluída. Autorize de novo."))
        messages.error(request, f"{NOTHING_SIGNED[item.status]} {text}")
        return redirect(back)
    context = {"organization_id": organization_id, "item": item, "refresh": REFRESH}
    return render(request, "med_signature/authorization.html", context)


@require_GET
@clinic_page()
def psc_return(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The PSC's return (``redirect_uri``): the code and ``state`` in the query, as OAuth 2.0 sends them."""
    try:
        with transaction.atomic():
            item = _service().complete_authorization(
                actor=request.user,
                state=request.GET.get("state", ""),
                code=request.GET.get("code", ""),
                error=request.GET.get("error", "")[:40],
            )
    except NotFound:
        raise Http404 from None
    except InvalidInput:
        messages.error(
            request, gettext("Nenhum documento foi assinado. O provedor não devolveu o código. Autorize de novo.")
        )
        return redirect("med_signature:mine", organization_id)
    return redirect("med_signature:authorization", organization_id, item.sysid)


# ----------------------------------------------------------------- the records of the Prontuário (#160, #97)


def _sign_record(request: HttpRequest, kind: str, back: str, sign: Any) -> HttpResponse:
    """The author signs a sealed record from its panel; the job does the rest."""
    from .integration import RECORD_STATES

    try:
        with transaction.atomic():
            sign()
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        text = RECORD_STATES[kind].get(error.code) or CONFLICTS.get(error.code)
        messages.error(request, str(text) if text else _conflict(error))
        return HttpResponseRedirect(back)
    messages.success(
        request, gettext("Assinatura pedida. O PDF assinado aparece no painel quando o provedor responder.")
    )
    return HttpResponseRedirect(back)


@require_POST
@clinic_page()
def report_sign(request: HttpRequest, organization_id: UUID, report_id: UUID) -> HttpResponse:
    """The author signs the issued exam report from its panel (#160)."""
    back = reverse("med_records:report", args=(organization_id, report_id))
    return _sign_record(
        request, "report", back, lambda: _service().sign_report(actor=request.user, report_id=report_id)
    )


@require_POST
@clinic_page()
def encounter_sign(request: HttpRequest, organization_id: UUID, encounter_id: UUID) -> HttpResponse:
    """The author signs the signed encounter from its panel (#97)."""
    back = reverse("med_records:encounter", args=(organization_id, encounter_id))
    return _sign_record(
        request, "encounter", back, lambda: _service().sign_encounter(actor=request.user, encounter_id=encounter_id)
    )


@require_POST
@clinic_page()
def document_sign(request: HttpRequest, organization_id: UUID, document_id: UUID) -> HttpResponse:
    """The author signs the issued clinical document from its panel (#97)."""
    back = reverse("med_records:document", args=(organization_id, document_id))
    return _sign_record(
        request,
        "document",
        back,
        lambda: _service().sign_clinical_document(actor=request.user, document_id=document_id),
    )
