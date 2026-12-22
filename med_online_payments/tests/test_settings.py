"""The settings and the reconciliation as #231 draws them: the steps, one form, who only reads and the tabs."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import NotFound, Unavailable
from skeleton.service_api.access import AccessService

from ..service_api import OnlinePaymentsService
from . import scenario
from .scenario import mp_payment

ready = scenario.ready
FORM = {"action": "save", "link_hours": "48", "max_installments": "3", "prepay_hours": "12", "terminals": "0"}


def page(ready, user=None) -> Client:
    client = Client()
    client.force_login(user or ready.side.admin)
    return client


def url(ready, name: str, *args) -> str:
    return reverse(f"med_online_payments:{name}", args=(ready.clinic.org_a.pk, *args))


def account(ready):
    with ready.clinic.as_user(ready.side.admin) as admin:
        return OnlinePaymentsService().account(actor=admin)


def connection(ready):
    with ready.clinic.as_user(ready.side.admin) as admin:
        return OnlinePaymentsService().connection(actor=admin)


def test_the_connection_follows_the_answers_of_the_provider(ready, settings):
    assert (connection(ready).state, connection(ready).last_payment_at) == ("untested", None)
    text = page(ready).get(url(ready, "settings_account")).content.decode()
    assert "Falta ligar a conta" in text and "1. Crie a aplicação" in text and "Gravar as chaves" in text
    ready.connect(settings)
    ready.link(key="first", status=401, answer={"message": "invalid token"})
    assert connection(ready).state == "refused"
    assert "recusou as chaves" in page(ready).get(url(ready, "settings_account")).content.decode()
    link = ready.link(key="second")
    assert connection(ready).state == "connected"
    ready.notify("1234567890", answers=((200, mp_payment(link)),))
    assert connection(ready).last_payment_at is not None
    text = page(ready).get(url(ready, "settings_account")).content.decode()
    assert "Conta ligada" in text and "1. Crie a aplicação" not in text and "Trocar as chaves" in text
    assert "Último pagamento confirmado" in text


def test_who_does_not_read_the_account_does_not_see_its_connection(ready):
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.doctor) as actor:
        with pytest.raises(NotFound):
            service.connection(actor=actor)
        assert service.can_reconcile(actor=actor) is False
    with ready.clinic.as_user(ready.clinic.b.finance, ready.clinic.org_b) as actor, pytest.raises(Unavailable):
        service.connection(actor=actor)
    assert page(ready, ready.side.doctor).get(url(ready, "settings_account")).status_code == 404


def test_one_button_saves_the_links_the_prepayment_the_dunning_and_the_terminals(ready):
    before = account(ready)
    form = {
        **FORM,
        "expected_revision": before.revision,
        "dunning_1": "3",
        "dunning_2": "10",
        "terminals": "1",
        "terminal-0-name": "Recepção",
        "terminal-0-code": "NEWLAND_N950__A1B2C3D4",
    }
    client = page(ready)
    response = client.post(url(ready, "settings_account"), form, follow=True)
    assert "Configuração do pagamento online salva." in response.content.decode()
    saved = account(ready)
    assert (saved.link_hours, saved.max_installments, saved.prepay_hours) == (48, 3, 12)
    assert saved.dunning_days == (3, 10) and [item.name for item in saved.terminals] == ["Recepção"]
    stale = client.post(url(ready, "settings_account"), {**form, "link_hours": "24"})
    assert stale.status_code == 400 and account(ready).link_hours == 48
    # The days that do not increase are refused, and nothing of the form is kept.
    wrong = {**form, "expected_revision": saved.revision, "link_hours": "24", "dunning_1": "20"}
    assert client.post(url(ready, "settings_account"), wrong).status_code == 400
    assert (account(ready).link_hours, account(ready).dunning_days) == (48, (3, 10))


def test_a_terminal_is_added_and_removed_on_the_page_before_saving(ready):
    revision = account(ready).revision
    client = page(ready)
    form = {**FORM, "expected_revision": revision, "action": "add_terminal"}
    text = client.post(url(ready, "settings_account"), form).content.decode()
    assert "terminal-0-code" in text
    form = {
        **form,
        "terminals": "2",
        "terminal-0-name": "Primeira",
        "terminal-0-code": "X",
        "terminal-1-name": "Segunda",
        "terminal-1-code": "Y",
        "action": "remove_terminal-0",
    }
    text = client.post(url(ready, "settings_account"), form).content.decode()
    assert "Segunda" in text and "Primeira" not in text
    assert account(ready).revision == revision


def test_who_only_reads_sees_the_values_and_who_can_change_them(ready):
    with ready.clinic.as_user(ready.side.admin) as admin:
        access = AccessService()
        access.grant_member_table_access(actor=admin, table_key="med_online_payments.paymentaccount", actions=("read",))
        access.grant_record_access(
            actor=admin,
            table_key="med_online_payments.paymentaccount",
            record_id=OnlinePaymentsService().account(actor=admin).sysid,
            action="read",
            group_id=ready.side.groups["physicians"],
        )
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        assert OnlinePaymentsService().account(actor=doctor).writable is False
        assert OnlinePaymentsService().connection(actor=doctor).state == "untested"
    client = page(ready, ready.side.doctor)
    text = client.get(url(ready, "settings_account")).content.decode()
    assert "Você consulta. Para mudar, fale com" in text and "Salvar" not in text
    assert client.post(url(ready, "settings_account"), FORM).status_code == 404


def test_the_screen_of_the_menu_is_for_who_manages_and_leads_to_the_page(ready):
    response = page(ready).get(url(ready, "settings"))
    assert response.status_code == 302 and response["Location"] == url(ready, "settings_account")
    assert page(ready, ready.side.reception).get(url(ready, "settings")).status_code == 403
    assert page(ready, ready.side.reception).get(url(ready, "settings_account")).status_code == 200


def test_the_setup_says_the_next_step(clinic):
    built = scenario.build(clinic)
    text = page(built).get(url(built, "setup")).content.decode()
    assert "três passos" in text and "Copiar" in text


def test_the_reconciliation_is_for_who_reads_the_ledger(ready):
    from ..integration import reconciles

    with ready.clinic.as_user(ready.side.admin) as admin:
        assert reconciles(actor=admin) is True
    with ready.clinic.as_user(ready.side.reception) as reception:
        assert reconciles(actor=reception) is False
