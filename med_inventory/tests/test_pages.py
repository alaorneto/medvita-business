"""The Estoque pages: the balances, the catalog, the purchase, the count and the setup."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.reception)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_inventory:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_a_purchase_from_the_page_shows_in_the_balance(scenario):
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Nenhum saldo." in text and "Business" not in text
    form = client.get(url(scenario, "purchase")).context["form"]
    supplier = form.fields["supplier"].choices[0][0]
    response = client.post(
        url(scenario, "purchase"),
        {
            "item": str(scenario.gauze.sysid),
            "location": str(scenario.pharmacy.sysid),
            "quantity": "12,5",
            "occurred_on": scenario.today().isoformat(),
            "supplier": supplier,
            "amount": "150,00",
            "category": "med_finance.expense_supplies",
            "due_date": scenario.today().isoformat(),
            "idempotency_key": "p1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Entrada registrada; a conta a pagar está no financeiro." in text and "12,5 pct" in text


def test_the_catalog_adds_an_item_and_a_minimum(scenario):
    client = page(scenario)
    response = client.post(
        url(scenario, "catalog"),
        {"action": "add_item", "name": "Luva", "kind": "material", "unit": "par", "idempotency_key": "i1"},
        follow=True,
    )
    assert "Luva cadastrado como IT000003." in response.content.decode()
    response = client.post(
        url(scenario, "catalog"),
        {
            "action": "set_minimum",
            "item": str(scenario.gauze.sysid),
            "location": str(scenario.pharmacy.sysid),
            "quantity": "5",
        },
        follow=True,
    )
    assert "Mínimo gravado." in response.content.decode()
    assert "Abaixo do mínimo" in client.get(url(scenario, "home")).content.decode()


def test_a_count_is_opened_counted_and_closed_from_the_pages(scenario):
    scenario.buy(quantity="4")
    client = page(scenario)
    response = client.post(
        url(scenario, "counts"), {"location": str(scenario.pharmacy.sysid), "idempotency_key": "c1"}, follow=True
    )
    count = response.context["count"]
    (line,) = count.lines
    response = client.post(
        url(scenario, "count", count.sysid), {"action": "close", f"counted_{line.sysid}": "3"}, follow=True
    )
    assert "Inventário fechado; as diferenças viraram ajustes." in response.content.decode()
    assert scenario.balance() == 3


def test_the_doctor_reads_but_does_not_buy_and_the_setup_is_done(scenario):
    client = page(scenario, scenario.side.doctor)
    assert client.get(url(scenario, "home")).status_code == 200
    assert client.get(url(scenario, "purchase")).status_code == 404
    admin = page(scenario, scenario.side.admin)
    assert "O estoque está configurado." in admin.get(url(scenario, "setup")).content.decode()
