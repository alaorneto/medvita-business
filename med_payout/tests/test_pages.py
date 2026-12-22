"""The Repasse e rateio pages: the rules, the closing, the professional's statement and the setup."""

from __future__ import annotations

from datetime import date, timedelta
from unittest import mock

from django.test import Client
from django.urls import reverse

from .. import service_api
from ..integration import home_rows
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.finance)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_payout:{name}", args=(scenario.clinic.org_a.pk, *args))


def preview(client, scenario, start, end, due) -> dict:
    """The check of the page: the fields of its form, as a browser would send them back."""
    response = client.get(url(scenario, "close_preview", start.isoformat(), end.isoformat(), due.isoformat()))
    assert response.status_code == 200
    found = response.context["preview"]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "due_date": due.isoformat(),
        "digest": found.digest,
        "idempotency_key": response.context["idempotency_key"],
    }


def tomorrow(scenario):
    return mock.patch.object(service_api, "_today", return_value=scenario.today() + timedelta(days=1))


def test_each_part_of_the_rules_has_its_own_button_and_saves(scenario):
    client = page(scenario)
    people, groups, expense = (f"{url(scenario, 'rules')}?part={part}" for part in ("people", "groups", "expense"))
    text = client.get(url(scenario, "rules")).content.decode()
    assert "Inclua um profissional primeiro." in text and "Business" not in text
    text = client.get(people).content.decode()
    assert "Nenhum profissional no repasse." in text and text.count("btn-primary") == 1
    response = client.post(
        people,
        {
            "professional": str(scenario.professionals["ana"].sysid),
            "supplier": str(scenario.suppliers["ana"].sysid),
            "idempotency_key": "page-member",
        },
        follow=True,
    )
    assert "Profissional incluído no repasse." in response.content.decode()
    member = response.context["members"][0]
    rule = {
        "professional": str(scenario.professionals["ana"].sysid),
        "item_code": "C1",
        "basis": "gross",
        "starts_on": "2026-01-01",
        "rows": "1",
        "member_0": str(member.sysid),
        "kind_0": "percent",
        "value_0": "60",
        "idempotency_key": "page-rule",
    }
    text = client.post(url(scenario, "rules"), rule | {"add_row": "1", "value_0": "abc"}).content.decode()
    assert 'name="member_1"' in text and "errorlist" not in text and 'value="abc"' in text
    response = client.post(url(scenario, "rules"), rule | {"value_0": "abc"})
    assert response.status_code == 400 and "Use um número como 1.234,56." in response.content.decode()
    text = client.post(url(scenario, "rules"), rule, follow=True).content.decode()
    assert "Regra de receita criada." in text and "60% do valor pago" in text and "sem fim" in text
    assert text.count("btn-primary") == 1
    response = client.post(
        groups, {"name": "Sócios", "members": [str(member.sysid)], "idempotency_key": "page-group"}, follow=True
    )
    text = response.content.decode()
    assert "Grupo criado." in text and text.count("btn-primary") == 1
    response = client.post(
        expense,
        {
            "category": setup.RENT,
            "group": str(response.context["groups"][0]["group"].sysid),
            "method": "percent",
            "starts_on": "2026-01-01",
            "member_0": str(member.sysid),
            "percent_0": "90",
            "idempotency_key": "page-expense",
        },
    )
    assert response.status_code == 400 and "Os percentuais somam exatamente 100%." in response.content.decode()


def test_ending_a_rule_asks_first_and_keeps_it_until_today(scenario):
    scenario.join("ana")
    current = scenario.revenue_rule("ana", ("ana", "percent", 6000))
    future = scenario.revenue_rule("ana", ("ana", "percent", 5000), item_code="C9", starts_on=date(2099, 1, 1))
    client = page(scenario)
    address = url(scenario, "end_rule", current.sysid)
    text = client.get(address).content.decode()
    assert "A regra vale até hoje." in text and "Os períodos já fechados não mudam." in text
    assert "Dr. Ana · todos os itens · 60%" in text and ">Repasse</a>" in text
    stale = client.post(address, {"expected_revision": current.revision + 1}, follow=True).content.decode()
    assert "O registro mudou" in stale
    text = client.post(address, {"expected_revision": current.revision}, follow=True).content.decode()
    assert "Regra encerrada." in text
    client.post(url(scenario, "end_rule", future.sysid), {"expected_revision": future.revision})
    with scenario.as_finance() as actor:
        rules = {item.sysid: item for item in service_api.PayoutService().revenue_rules(actor=actor)}
    assert rules[current.sysid].is_active and rules[current.sysid].ends_on == scenario.today()
    assert not rules[future.sysid].is_active
    for user in (scenario.users["ana"], scenario.clinic.b.finance):
        assert page(scenario, user).get(address).status_code in (403, 404)


def test_the_professional_does_not_reach_the_managers_pages(scenario):
    client = page(scenario, scenario.users["ana"])
    text = client.get(url(scenario, "home")).content.decode()
    assert "Você não cuida do repasse desta clínica" in text and "Configurar repasse" not in text
    assert client.get(url(scenario, "rules")).status_code == 404
    assert client.get(url(scenario, "close")).status_code == 404
    assert client.get(url(scenario, "close_preview", "2026-01-01", "2026-01-31", "2026-02-05")).status_code == 404
    assert "Nenhum mês fechado ainda." in client.get(url(scenario, "mine")).content.decode()


def test_the_check_comes_before_the_closing_and_a_second_click_pays_nothing(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    today = scenario.today()
    dates = (today.replace(day=1), today, today + timedelta(days=5))
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "1 pagamento ou estorno espera." in text and "Conferir fechamento" in text and "Até ontem" in text
    query = dict(zip(("start", "end", "due_date"), (day.isoformat() for day in dates), strict=True))
    text = client.get(url(scenario, "close"), query).content.decode()
    assert "Fechar o repasse de" in text and "data-deferred-url" in text
    with tomorrow(scenario):
        # Without the check nothing closes.
        client.post(url(scenario, "close"), query)
        assert scenario.bills() == []
        stale = preview(client, scenario, *dates)
        scenario.pay("ana", ("C1", 50_000))
        text = client.post(url(scenario, "close"), stale, follow=True).content.decode()
        assert "Os valores mudaram desde a conferência" in text and scenario.bills() == []
        fresh = preview(client, scenario, *dates)
        region = client.get(url(scenario, "close_preview", *(day.isoformat() for day in dates))).content.decode()
        assert "O período fica selado e não muda mais." in region and "1 conta a pagar é criada" in region
        assert "R$ 1.500,00" in region and "Ajuste anterior" in region
        text = client.post(url(scenario, "close"), fresh, follow=True).content.decode()
        again = client.post(url(scenario, "close"), fresh, follow=True).content.decode()
    assert "Período RP000001 fechado e selado." in text and "RP000001" in again
    (bill,) = scenario.bills()
    assert bill.amount == 150_000
    assert "Em aberto" in text and reverse("med_finance:bill", args=(scenario.clinic.org_a.pk, bill.sysid)) in text
    assert "Ajuste anterior" in text and "Fora do rateio" in text
    text = client.get(url(scenario, "home")).content.decode()
    assert "Em aberto" in text and "Tudo fechado até ontem" in text


def test_the_statement_speaks_as_my_payout(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    scenario.close()
    doctor = page(scenario, scenario.users["ana"])
    response = doctor.get(url(scenario, "mine"))
    text = response.content.decode()
    assert "Você recebe" in text and "Meses fechados" in text and "data-deferred-url" in text
    statement = response.context["statements"][0]
    text = doctor.get(url(scenario, "statement", statement.sysid)).content.decode()
    assert "Repasse de " in text and "Você recebe" in text and "Item C1" in text and "Gerar PDF" in text
    bruno = page(scenario, scenario.users["bruno"])
    assert bruno.get(url(scenario, "statement", statement.sysid)).status_code == 404


def test_a_refused_bill_says_why_and_is_asked_for_again(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    scenario.supplier_active("ana", False)
    closed = scenario.close()
    client = page(scenario)
    address = url(scenario, "closing", closed.closing.sysid)
    text = client.get(address).content.decode()
    assert "Falta criar 1 conta a pagar" in text and "O fornecedor dele está inativo." in text
    assert "Tentar de novo" in text and "Não criada" in text
    with scenario.as_finance() as actor:
        (row,) = home_rows(request=None, actor=actor, organization_id=scenario.clinic.org_a.pk)["rows"]
    assert row["title"] == "1 conta do repasse não foi criada" and row["action"]["url"] == address
    scenario.supplier_active("ana", True)
    (row,) = closed.settlements
    retry = url(scenario, "retry", closed.closing.sysid, row.sysid)
    data = {"expected_revision": row.revision, "due_date": (scenario.today() + timedelta(days=5)).isoformat()}
    assert "Conta a pagar criada." in client.post(retry, data, follow=True).content.decode()
    client.post(retry, data)
    assert len(scenario.bills()) == 1


def test_the_menu_shows_the_payout_to_who_uses_it(scenario):
    home = reverse("web:dashboard", args=(scenario.clinic.org_a.pk,))
    ours, mine = url(scenario, "home"), url(scenario, "mine")
    before = page(scenario, scenario.users["ana"]).get(home).content.decode()
    assert f'href="{mine}"' not in before and f'href="{ours}"' not in before
    scenario.join("ana")
    doctor = page(scenario, scenario.users["ana"]).get(home).content.decode()
    assert f'href="{mine}"' in doctor and f'href="{ours}"' not in doctor
    finance = page(scenario).get(home).content.decode()
    assert f'href="{ours}"' in finance and f'href="{mine}"' not in finance


def test_the_setup_step_is_optional_and_done_once_the_book_exists(scenario):
    client = page(scenario, scenario.side.admin)
    text = client.get(url(scenario, "setup")).content.decode()
    assert "O repasse está configurado." in text and "Opcional" in text
