"""Pacotes as #231 draws it: the sold ones of every patient, the sale that opens the charge and the quotes."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.service_api import InvalidInput, NotFound, Unavailable

from ..models import PatientPackage
from ..service_api import PackagesService, QuoteItemInput
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.reception)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_packages:{name}", args=(scenario.clinic.org_a.pk, *args))


def sold(scenario, **values):
    with scenario.as_reception() as actor:
        return PackagesService().sold_packages(actor=actor, **values)


def test_the_sold_packages_of_every_patient_with_what_ends_and_what_expires(scenario):
    ending = scenario.sell(scenario.product(name="Duas sessões", sessions=2))
    scenario.visit()
    soon = scenario.sell(scenario.product(name="Curto", validity_days=5))
    long = scenario.sell(scenario.product(name="Longo", validity_days=180))
    found = sold(scenario)
    assert (found.total, found.ending, found.expiring) == (3, 1, 1)
    assert [row.sysid for row in found.items] == [soon.sysid, long.sysid, ending.sysid]
    assert [row.attention for row in found.items] == ["expiring", "", "ending"]
    assert [row.sysid for row in sold(scenario, attention="ending").items] == [ending.sysid]
    assert [row.sysid for row in sold(scenario, attention="expiring").items] == [soon.sysid]
    assert sold(scenario, query="Maria").total == 3 and sold(scenario, query="Ninguém").total == 0
    for wrong in ({"attention": "x"}, {"page": 0}, {"query": "x" * 101}):
        with pytest.raises(InvalidInput):
            sold(scenario, **wrong)


def test_the_list_reads_the_sessions_in_one_query(scenario):
    product = scenario.product()
    scenario.sell(product)
    with scenario.as_reception() as actor:
        service = PackagesService()
        with CaptureQueriesContext(
            connection,
        ) as few:
            service.sold_packages(actor=actor)
    for _ in range(4):
        scenario.sell(product)
    with scenario.as_reception() as actor:
        with CaptureQueriesContext(connection) as many:
            PackagesService().sold_packages(actor=actor)
    assert len(many) == len(few)


def test_the_new_reads_are_only_for_who_reads_the_book(scenario):
    package = scenario.sell(scenario.product())
    today = scenario.today()

    def calls(actor):
        service = PackagesService()
        return (
            lambda: service.sold_packages(actor=actor),
            lambda: service.package(actor=actor, package_id=package.sysid),
            lambda: service.quote_page(actor=actor),
            lambda: service.sales(actor=actor, start=today, end=today),
        )

    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        for call in calls(actor):
            with pytest.raises(NotFound):
                call()
    with scenario.clinic.as_user(scenario.clinic.b.reception, scenario.clinic.org_b) as actor:
        for call in calls(actor):
            with pytest.raises((NotFound, Unavailable)):
                call()
    with scenario.as_reception() as actor:
        service = PackagesService()
        sales = service.sales(actor=actor, start=today, end=today)
        assert (sales.count, sales.amount) == (1, 120_000)
        service.cancel_package(actor=actor, package_id=package.sysid, expected_revision=package.revision)
        assert service.sales(actor=actor, start=today, end=today).count == 0


def test_selling_starts_at_the_patient_and_lands_on_the_charge(scenario):
    client = page(scenario)
    text = client.get(url(scenario, "sell")).content.decode()
    assert "Primeiro, escolha o paciente." in text
    target = url(scenario, "sell") + f"?patient={scenario.patient.sysid}"
    assert "Nenhum pacote à venda." in client.get(target).content.decode()
    product = scenario.product(validity_days=180)
    text = client.get(target).content.decode()
    until = (scenario.today() + timedelta(days=180)).strftime("%d/%m/%Y")
    assert "10 sessões" in text and until in text and "R$ 1.200,00" in text and "Vender e ir para a conta" in text
    assert client.post(target, {"idempotency_key": "one"}).status_code == 400
    form = {"product": str(product.sysid), "idempotency_key": "one"}
    response = client.post(target, form)
    (package,) = scenario.packages()
    charge = reverse("med_finance:charge", args=(scenario.clinic.org_a.pk, package.charge_id))
    assert response.status_code == 302 and response["Location"] == charge
    assert client.post(target, form)["Location"] == charge
    assert len(scenario.packages()) == 1
    assert "já tem pacote em uso" in client.get(target).content.decode()


def test_the_sale_page_refuses_a_patient_the_person_does_not_read_and_who_does_not_sell(scenario):
    client = page(scenario)
    other = "00000000-0000-4000-8000-000000000001"
    text = client.get(url(scenario, "sell") + f"?patient={other}").content.decode()
    assert "Primeiro, escolha o paciente." in text
    assert page(scenario, scenario.side.doctor).get(url(scenario, "sell")).status_code == 404
    assert client.post(url(scenario, "sell"), {"product": other}).status_code == 404


def test_the_first_tab_is_the_sold_ones_and_the_search_is_posted(scenario):
    scenario.sell(scenario.product(validity_days=5))
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Maria Paciente" in text and "10 de 10" in text and "Vence em 5 dias" in text
    assert "Vender pacote" in text
    text = client.post(url(scenario, "home"), {"q": "Outra Pessoa"}).content.decode()
    assert "Nenhum pacote com esta busca." in text and "q=" not in text.partition("<main")[2]
    assert client.get(url(scenario, "counter")).status_code == 200


def test_cancelling_says_what_it_does_and_asks_no_reason(scenario):
    package = scenario.sell(scenario.product())
    client = page(scenario)
    target = url(scenario, "cancel_package", package.sysid)
    text = client.get(target).content.decode()
    assert "As 10 sessões restantes deixam de valer." in text and 'name="reason"' not in text
    assert "a devolução é feita no Financeiro" in text and scenario.packages()[0].state == "active"
    response = client.post(target, {"expected_revision": package.revision + 1}, follow=True)
    assert "mudou desde que a página abriu" in response.content.decode()
    response = client.post(target, {"expected_revision": package.revision}, follow=True)
    assert "Pacote cancelado." in response.content.decode() and scenario.packages()[0].state == "cancelled"
    assert page(scenario, scenario.side.doctor).get(target).status_code == 404


def test_a_plan_is_joined_and_cancelled_on_its_own_pages(scenario):
    plan = scenario.product(kind="plan", name="Mensal", amount=18_000, sessions=0, interval_months=1)
    client = page(scenario)
    patient = scenario.patient.sysid
    form = {"product": str(plan.sysid), "starts_on": scenario.today().isoformat(), "idempotency_key": "j1"}
    response = client.post(url(scenario, "join", patient), form, follow=True)
    assert "Adesão registrada." in response.content.decode()
    again = client.post(url(scenario, "join", patient), {**form, "idempotency_key": "j2"})
    assert again.status_code == 400 and "já está neste plano" in again.content.decode()
    with scenario.as_reception() as actor:
        (row,) = PackagesService().memberships(actor=actor, patient_id=patient)
    target = url(scenario, "cancel_membership", row.sysid)
    assert "Os próximos ciclos não geram conta." in client.get(target).content.decode()
    response = client.post(target, {"expected_revision": row.revision}, follow=True)
    assert "Plano cancelado" in response.content.decode()


def test_the_quotes_say_whose_they_are_and_the_first_to_expire_comes_first(scenario):
    with scenario.as_reception() as actor:
        service, today = PackagesService(), scenario.today()
        other = PatientService().create(actor=actor, data=PatientInput(full_name="Bruno Demonstração"))
        made = [
            service.create_quote(
                actor=actor,
                patient_id=patient,
                items=(QuoteItemInput(description="Avaliação", unit_amount=8_000),),
                valid_until=today + timedelta(days=days),
                idempotency_key=f"q{days}",
            )
            for patient, days in ((scenario.patient.sysid, 30), (other.sysid, 7))
        ]
        found = service.quote_page(actor=actor)
        assert [row.sysid for row in found.items] == [made[1].sysid, made[0].sysid]
        assert service.quote_page(actor=actor, query="Bruno").total == 1
        assert service.quote_page(actor=actor, query=made[0].code).items[0].sysid == made[0].sysid
        assert service.quote_page(actor=actor, state="approved").total == 0
        with pytest.raises(InvalidInput):
            service.quote_page(actor=actor, state="x")
    client = page(scenario)
    text = client.get(url(scenario, "quotes")).content.decode()
    assert "Bruno Demonstração" in text and "Maria Paciente" in text and "Vence em 7 dias" in text
    response = client.get(url(scenario, "pick_quote_patient") + f"?patient={other.sysid}")
    assert response["Location"] == url(scenario, "new_quote", other.sysid)
    target = url(scenario, "cancel_quote", made[0].sysid)
    assert "não pode ser aprovado" in client.get(target).content.decode()
    response = client.post(target, {"expected_revision": made[0].revision}, follow=True)
    assert "Orçamento cancelado." in response.content.decode()


def test_the_menu_puts_pacotes_in_one_place_only(scenario):
    from ..integration import counter_visible, menu_visible

    for user in (scenario.side.admin, scenario.side.reception, scenario.side.finance, scenario.side.doctor):
        with scenario.clinic.as_user(user) as actor:
            assert not (menu_visible(actor=actor) and counter_visible(actor=actor))
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        assert not menu_visible(actor=actor) and not counter_visible(actor=actor)


def test_the_home_row_counts_and_never_names(scenario):
    from ..integration import home_rows, month_context, sells

    with scenario.as_reception() as actor:
        assert sells(actor=actor)
        assert home_rows(request=None, actor=actor, organization_id=scenario.clinic.org_a.pk) is None
    scenario.sell(scenario.product(validity_days=5))
    with scenario.as_reception() as actor:
        rows = home_rows(request=None, actor=actor, organization_id=scenario.clinic.org_a.pk)["rows"]
        assert "1 pacote vence" in rows[0]["title"] and "Maria" not in repr(rows)
        (highlight,) = month_context(request=None, actor=actor, organization_id=None)
        assert highlight.value == "1"
        assert PatientPackage.objects.count() == 1
