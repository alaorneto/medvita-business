"""The Pacotes pages: the products, the patient's tab, the quote and its print, and the setup."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from skeleton.service_api.access import AccessService

from ..service_api import PackagesService
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.reception)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_packages:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_a_package_is_registered_and_sold_from_the_pages(scenario):
    client = page(scenario)
    text = client.get(url(scenario, "products")).content.decode()
    assert "Nenhum pacote cadastrado." in text and "Business" not in text
    response = client.post(
        url(scenario, "new_product"),
        {
            "kind": "package",
            "name": "Pilates 8 aulas",
            "amount": "640,00",
            "sessions": "8",
            "validity_days": "90",
            "idempotency_key": "p1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Pilates 8 aulas cadastrado." in text and "R$ 640,00" in text
    product = response.context["packages"][0]
    patient = scenario.patient.sysid
    text = client.get(url(scenario, "patient", patient)).content.decode()
    assert "Nenhum pacote." in text and "Vender pacote" in text
    response = client.post(
        url(scenario, "sell") + f"?patient={patient}",
        {"product": str(product.sysid), "idempotency_key": "s1"},
        follow=True,
    )
    assert "Pacote vendido. Receba o pagamento nesta conta." in response.content.decode()
    text = client.get(url(scenario, "patient", patient)).content.decode()
    assert "8 de 8" in text and "<form" not in text.partition("<main")[2]


def test_a_quote_is_made_approved_and_printed_from_the_pages(scenario):
    client = page(scenario)
    patient = scenario.patient.sysid
    form = client.get(url(scenario, "new_quote", patient)).context["form"]
    price = next(value for value, label in form.fields["price_0"].choices if "fisioterapia" in str(label))
    response = client.post(
        url(scenario, "new_quote", patient),
        {
            "price_0": price,
            "quantity_0": "2",
            "description_1": "Avaliação",
            "unit_1": "80,00",
            "valid_until": (scenario.today()).isoformat(),
            "idempotency_key": "q1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Orçamento OR000001 criado." in text and "R$ 380,00" in text
    quote = response.context["quote"]
    assert "window.print()" in client.get(url(scenario, "quote", quote.sysid) + "?print=1").content.decode()
    response = client.post(
        url(scenario, "quote", quote.sysid),
        {"approval_via": "Na recepção", "expected_revision": str(quote.revision)},
        follow=True,
    )
    assert "Orçamento aprovado. Receba o pagamento nesta conta." in response.content.decode()


def test_who_does_not_read_the_book_does_not_reach_the_pages(scenario):
    client = page(scenario, scenario.side.doctor)
    assert "Você não consulta os pacotes desta clínica" in client.get(url(scenario, "home")).content.decode()
    assert client.get(url(scenario, "patient", scenario.patient.sysid)).status_code == 404


def test_the_setup_step_is_done_once_the_book_exists(scenario):
    client = page(scenario, scenario.side.admin)
    assert "Os pacotes estão configurados." in client.get(url(scenario, "setup")).content.decode()


def test_the_packages_are_a_view_of_the_patients_finance(scenario):
    clinic, patient = scenario.clinic, scenario.patient.sysid
    accounts = reverse("med_finance:patient_section", args=(clinic.org_a.pk, patient))
    packages = url(scenario, "patient", patient)
    client = page(scenario)
    for here, there in ((accounts, packages), (packages, accounts)):
        text = client.get(here).content.decode()
        views = text.partition('aria-label="Financeiro do paciente"')[2].partition("</nav>")[0]
        assert f'href="{here}" aria-current="page"' in views and f'href="{there}"' in views
        tabs = text.partition('aria-label="Seções do paciente"')[2].partition("</nav>")[0]
        assert f'href="{accounts}" aria-current="page"' in tabs and packages not in tabs
    clinic.deactivate("med_packages", clinic.org_a)
    assert packages not in client.get(accounts).content.decode()


def test_who_reads_the_packages_and_no_cash_desk_keeps_a_tab(scenario):
    clinic, side, patient = scenario.clinic, scenario.side, scenario.patient.sysid
    packages = url(scenario, "patient", patient)
    detail = reverse("med_patients:detail", args=(clinic.org_a.pk, patient))
    assert packages not in page(scenario, side.doctor).get(detail).content.decode()
    with clinic.as_user(side.admin) as admin:
        access = AccessService()
        access.grant_member_table_access(actor=admin, table_key="med_packages.packagebook", actions=("read",))
        access.grant_record_access(
            actor=admin,
            table_key="med_packages.packagebook",
            record_id=PackagesService().book(actor=admin).sysid,
            action="read",
            group_id=side.groups["physicians"],
        )
    client = page(scenario, side.doctor)
    assert packages in client.get(detail).content.decode()
    text = client.get(packages).content.decode()
    assert f'href="{packages}" aria-current="page"' in text and "Financeiro do paciente" not in text
    assert "Vender pacote" not in text
