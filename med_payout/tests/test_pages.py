"""The Repasse e rateio pages: the rules, the closing, the professional's statement and the setup."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.test import Client
from django.urls import reverse

from .. import service_api
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.finance)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_payout:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_the_rules_page_adds_a_member_a_rule_and_a_group(scenario):
    client = page(scenario)
    text = client.get(url(scenario, "rules")).content.decode()
    assert "Nenhum profissional no repasse." in text and "Business" not in text
    response = client.post(
        url(scenario, "rules"),
        {
            "action": "member",
            "professional": str(scenario.professionals["ana"].sysid),
            "supplier": str(scenario.suppliers["ana"].sysid),
            "idempotency_key": "page-member",
        },
        follow=True,
    )
    assert "Profissional incluído no repasse." in response.content.decode()
    member = client.get(url(scenario, "rules")).context["members"][0]
    response = client.post(
        url(scenario, "rules"),
        {
            "action": "revenue",
            "professional": str(scenario.professionals["ana"].sysid),
            "item_code": "C1",
            "basis": "gross",
            "starts_on": "2026-01-01",
            "member_0": str(member.sysid),
            "kind_0": "percent",
            "value_0": "60",
            "idempotency_key": "page-rule",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Regra de receita cadastrada." in text and "60%" in text
    response = client.post(
        url(scenario, "rules"),
        {"action": "group", "name": "Sócios", "members": [str(member.sysid)], "idempotency_key": "page-group"},
        follow=True,
    )
    assert "Grupo de partilha criado." in response.content.decode()
    response = client.post(
        url(scenario, "rules"),
        {
            "action": "expense",
            "category": setup.RENT,
            "group": str(response.context["groups"][0]["group"].sysid),
            "method": "percent",
            "starts_on": "2026-01-01",
            "member_0": str(member.sysid),
            "percent_0": "90",
            "idempotency_key": "page-expense",
        },
        follow=True,
    )
    assert "Os percentuais somam exatamente 100%." in response.content.decode()


def test_the_professional_does_not_reach_the_managers_pages(scenario):
    client = page(scenario, scenario.users["ana"])
    text = client.get(url(scenario, "home")).content.decode()
    assert "O repasse ainda não foi configurado nesta organização, ou você não cuida dele." in text
    assert client.get(url(scenario, "rules")).status_code == 404
    assert "Nenhum demonstrativo ainda." in client.get(url(scenario, "mine")).content.decode()


def test_closing_from_the_page_and_reading_the_statement(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    today = scenario.today()
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "1 pagamento ou estorno espera o fechamento." in text
    with mock.patch.object(service_api, "_today", return_value=today + timedelta(days=1)):
        response = client.post(
            url(scenario, "close"),
            {
                "start": today.replace(day=1).isoformat(),
                "end": today.isoformat(),
                "due_date": (today + timedelta(days=5)).isoformat(),
                "idempotency_key": "page-close",
            },
            follow=True,
        )
    text = response.content.decode()
    assert "Período RP000001 fechado e selado." in text and "R$ 1.000,00" in text
    assert "Conta a pagar criada" in text
    doctor = page(scenario, scenario.users["ana"])
    statements = doctor.get(url(scenario, "mine")).context["statements"]
    text = doctor.get(url(scenario, "statement", statements[0].sysid)).content.decode()
    assert "Demonstrativo RP000001" in text and "Item C1" in text and "Gerar PDF" in text
    bruno = page(scenario, scenario.users["bruno"])
    assert bruno.get(url(scenario, "statement", statements[0].sysid)).status_code == 404


def test_the_setup_step_is_done_once_the_book_exists(scenario):
    client = page(scenario, scenario.side.admin)
    text = client.get(url(scenario, "setup")).content.decode()
    assert "O repasse está configurado." in text
