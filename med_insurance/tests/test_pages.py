"""The Convênios pages: the operators and tables, the guides with their issue, the setup step and the permissions."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from . import scenario as setup

scenario = setup.scenario


def page(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_insurance:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_an_operator_and_its_table_are_registered_from_the_pages(scenario):
    client = page(scenario.side.finance)
    text = client.get(url(scenario, "operators")).content.decode()
    assert "Nenhuma operadora cadastrada." in text and "Business" not in text
    response = client.post(
        url(scenario, "operators"),
        {
            "name": "Saúde Boa",
            "ans_code": "123456",
            "cnpj": "11.222.333/0001-81",
            "payment_days": "30",
            "idempotency_key": "o1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Saúde Boa cadastrada." in text and "11.222.333/0001-81" in text
    operator = response.context["operator"]
    response = client.post(
        url(scenario, "operator", operator.sysid),
        {"action": "table", "name": "Tabela Ouro", "plan_name": "Ouro", "idempotency_key": "t1"},
        follow=True,
    )
    assert "Tabela Tabela Ouro criada." in response.content.decode()
    table = response.context["detail"].table
    response = client.post(
        url(scenario, "table", table.sysid),
        {"action": "add", "code": "10101012", "amount": "1.150,50", "idempotency_key": "p1"},
        follow=True,
    )
    text = response.content.decode()
    assert "10101012 incluído na tabela." in text and "R$ 1.150,50" in text and 'class="amount col-num"' in text
    response = client.post(
        url(scenario, "table", table.sysid),
        {"action": "add", "code": "99999999", "amount": "10,00", "idempotency_key": "p2"},
        follow=True,
    )
    assert "Use um código da tabela TUSS carregada" in response.content.decode()


def test_the_guides_are_issued_from_the_page_and_link_to_their_charge(scenario):
    scenario.visit("cons")  # before the operator: waits
    scenario.priced()
    client = page(scenario.side.finance)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Conferir 1 guia" in text and "A conferir" in text and 'data-label="Situação"' in text
    response = client.post(url(scenario, "issue"), follow=True)
    text = response.content.decode()
    assert "1 guia(s) emitida(s)" in text
    text = client.get(url(scenario, "home") + "?tab=issued").content.decode()
    assert "00000001" in text and "R$ 150,00" in text and "Ver a conta" in text and "Maria Paciente" in text


def test_the_reception_reads_the_guides_and_the_doctor_does_not(scenario):
    scenario.visit("cons")
    scenario.priced()
    text = page(scenario.side.reception).get(url(scenario, "home")).content.decode()
    assert "A conferir" in text and "Conferir 1 guia" not in text and "Descartar" not in text
    assert page(scenario.side.reception).post(url(scenario, "issue"), follow=True).status_code == 200
    assert scenario.guides()[0].status == "pending"
    text = page(scenario.side.doctor).get(url(scenario, "home")).content.decode()
    assert "não foram configurados nesta organização, ou você não os consulta" in text
    assert page(scenario.side.doctor).post(url(scenario, "issue")).status_code == 404


def test_the_setup_step_makes_the_book(clinic):
    clinic.activate("med_insurance")
    client = page(clinic.a.admin)
    target = reverse("med_insurance:setup", args=(clinic.org_a.pk,))
    response = client.get(target)
    assert response.status_code == 200
    form = response.context["form"]
    finance = str(clinic.a.groups["finance"])
    assert finance in form.initial["writer_groups"]
    response = client.post(target, {"writer_groups": [finance], "reader_groups": [str(clinic.a.groups["reception"])]})
    assert response.status_code == 302
    assert "Os convênios estão configurados." in client.get(target).content.decode()
    text = page(clinic.a.finance).get(reverse("med_insurance:home", args=(clinic.org_a.pk,))).content.decode()
    assert "Nenhuma guia nesta situação." in text
