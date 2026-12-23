"""Configurações › Mensagens e portal, the part of this app (#228): turning on, the tabs and the WhatsApp steps."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Forbidden, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import deliveries
from ..models import MessageCenter
from ..service_api import InboxService, MessagesService
from . import scenario
from .test_deliveries import NUMBER

ready = scenario.ready
whatsapp = scenario.whatsapp


def client_of(user):
    client = Client()
    client.force_login(user)
    return client


def page_of(client, ready, route, *args, **options):
    return client.get(reverse(f"med_messages:{route}", args=(ready.clinic.org_a.pk, *args)), **options)


def token_state(ready):
    with ready.clinic.as_system():
        return MessageCenter.objects.get().whatsapp_token_state


@pytest.fixture
def secret(monkeypatch):
    """The clinic's token as the check finds it: ``secret["value"]``, ``None`` when it was never stored."""
    from skeleton.service_api.app_secrets import AppSecretService

    kept = {"value": None}
    monkeypatch.setattr(AppSecretService, "get", lambda self, **_asked: kept["value"])
    return kept


def test_the_tabs_of_the_area(ready, subtests):
    admin = client_of(ready.side.admin)
    for route, words in (
        ("settings_reminders", "Saem pelo canal preferido do paciente"),
        ("settings_surveys", "NPS por profissional"),
        ("settings_templates", "Cadastrar modelo"),
        ("settings_whatsapp", "Passos para ligar"),
        ("settings_usage", "Uso das mensagens"),
        ("settings_rule_add", "Criar lembrete"),
        ("settings_survey_add", "Ligar pesquisa"),
        ("settings_template_new", "Novo modelo"),
    ):
        with subtests.test(route):
            html = page_of(admin, ready, route).content.decode()
            assert words in html
            for tab in ("Lembretes", "Pesquisa", "Modelos", "WhatsApp"):
                assert f">{tab}</a>" in html or f"{tab}</a>" in html
            assert html.count('aria-current="page"') >= 1


def test_turning_a_reminder_off_and_on(ready):
    admin = client_of(ready.side.admin)
    url = reverse("med_messages:settings_rule", args=(ready.clinic.org_a.pk, ready.rule.sysid))
    done = admin.post(url, {"is_active": "0", "expected_revision": ready.rule.revision}, follow=True)
    assert "Lembrete atualizado." in done.content.decode() and "Desligado" in done.content.decode()
    stale = admin.post(url, {"is_active": "1", "expected_revision": ready.rule.revision}, follow=True)
    assert "Lembrete atualizado." not in stale.content.decode() and "Desligado" in stale.content.decode()
    assert client_of(ready.side.reception).post(url, {"is_active": "1"}).status_code in (403, 404)


def test_the_steps_of_the_whatsapp(ready, secret):
    """Acceptance (#228): the step that is next, from the numbers and from whether a token is stored."""
    admin = client_of(ready.side.admin)
    reminders = page_of(admin, ready, "settings_reminders").content.decode()
    assert "O WhatsApp não está ligado" in reminders
    first = page_of(admin, ready, "settings_whatsapp").content.decode()
    assert "Passo 1 de 3" in first and "A Meta cobra as mensagens direto da clínica" in first
    with ready.clinic.as_user(ready.side.admin) as actor:
        revision = MessagesService().center(actor=actor).revision
    saved = admin.post(
        reverse("med_messages:settings_whatsapp", args=(ready.clinic.org_a.pk,)),
        {"phone_number_id": NUMBER, "business_account_id": "987654321", "expected_revision": revision},
    )
    assert saved.status_code == 302
    run_pending_jobs()
    assert token_state(ready) == "missing"
    second = page_of(admin, ready, "settings_whatsapp").content.decode()
    assert "Passo 2 de 3" in second and "Falta gravar o token" in second
    assert reverse("application-admin", args=(ready.clinic.org_a.pk, "med_messages")) in second
    secret["value"] = "token-de-teste"
    check = reverse("med_messages:settings_whatsapp_check", args=(ready.clinic.org_a.pk,))
    assert "Conferência pedida." in admin.post(check, follow=True).content.decode()
    run_pending_jobs()
    assert token_state(ready) == "stored"
    ready_page = page_of(admin, ready, "settings_whatsapp").content.decode()
    assert "de 3" not in ready_page and "Gravado" in ready_page and "token-de-teste" not in ready_page
    assert "O WhatsApp não está ligado" not in page_of(admin, ready, "settings_reminders").content.decode()
    assert client_of(ready.side.reception).post(check).status_code in (403, 404)


def test_the_check_belongs_to_who_changes_the_center(ready, secret):
    with ready.clinic.as_user(ready.side.reception) as actor, pytest.raises((Forbidden, NotFound)):
        MessagesService().check_whatsapp(actor=actor)
    with ready.clinic.as_user(ready.clinic.b.admin, ready.clinic.org_b) as actor, pytest.raises((Forbidden, NotFound)):
        MessagesService().check_whatsapp(actor=actor)
    with ready.clinic.as_system():
        assert deliveries.check_job() == "missing"
        before = MessageCenter.objects.get().revision
        assert deliveries.check_job() == "missing"
        assert MessageCenter.objects.get().revision == before  # Nothing changed, nothing written.


def test_the_inbox_is_turned_on_in_the_settings(ready):
    admin, reception = client_of(ready.side.admin), client_of(ready.side.reception)
    off = page_of(admin, ready, "inbox").content.decode()
    assert "As conversas ainda não estão ligadas." in off and "Criar caixa" in off
    assert page_of(reception, ready, "inbox").status_code == 404
    assert page_of(reception, ready, "settings_inbox").status_code == 404
    assert page_of(admin, ready, "inbox_setup").url == reverse(
        "med_messages:settings_inbox", args=(ready.clinic.org_a.pk,)
    )
    page = page_of(admin, ready, "settings_inbox")
    html = page.content.decode()
    assert "Ligue quando quiser. Não é preciso para começar a atender." in html and "Agora não" in html
    done = admin.post(
        reverse("med_messages:settings_inbox", args=(ready.clinic.org_a.pk,)),
        {"writer_groups": page.context["form"].initial["writer_groups"]},
        follow=True,
    )
    assert "Caixa criada." in done.content.decode()
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert InboxService().inbox(actor=actor).writable


def test_before_the_center_the_tabs_lead_to_creating_it(clinic):
    clinic.activate("med_messages")
    org = clinic.org_a.pk
    admin = client_of(clinic.a.admin)
    start = reverse("med_messages:settings_start", args=(org,))
    for route in (
        "settings_reminders",
        "settings_surveys",
        "settings_templates",
        "settings_whatsapp",
        "settings_usage",
    ):
        assert admin.get(reverse(f"med_messages:{route}", args=(org,))).url == start
    assert admin.get(reverse("med_messages:setup", args=(org,))).url == start
    assert "Criar central" in admin.get(start).content.decode()
    done = admin.post(start, {"reader_groups": []}, follow=True)
    assert "Central criada." in done.content.decode()
    assert client_of(clinic.a.reception).get(start).status_code == 404
