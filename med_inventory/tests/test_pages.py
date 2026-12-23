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
    text = response.content.decode()
    assert "Mínimo gravado." in text and "Gaze estéril" in text and "5 pct" in text
    text = client.get(url(scenario, "home")).content.decode()
    assert "Abaixo do mínimo" in text
    # The row takes to the entry with the item and the place already chosen, and says what is there.
    form = client.get(url(scenario, "purchase"), {"item": scenario.gauze.sysid, "location": scenario.pharmacy.sysid})
    assert "Gaze estéril · há 0 pct e o mínimo é 5 pct." in form.content.decode()
    assert form.context["form"].initial["location"] == str(scenario.pharmacy.sysid)


def test_a_refused_item_keeps_what_was_typed(scenario):
    response = page(scenario).post(
        url(scenario, "catalog"),
        {"action": "add_location", "name": "Farmácia", "idempotency_key": "l1"},
    )
    text = response.content.decode()
    assert response.status_code == 400 and "Já existe um local com esse nome." in text and 'value="Farmácia"' in text


def test_the_list_filters_searches_and_shows_the_statement(scenario):
    scenario.buy(quantity="10")
    scenario.buy(quantity="4", location=scenario.room)
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert text.count("Gaze estéril</a>") == 2
    text = client.get(url(scenario, "home"), {"state": "expired"}).content.decode()
    assert "Nenhum item com estes filtros." in text
    text = client.post(url(scenario, "home"), {"q": "vacina"}).content.decode()
    assert "Nenhum item com estes filtros." in text
    text = client.get(url(scenario, "movements"), {"item": scenario.gauze.sysid}).content.decode()
    assert "há 14 pct" in text and "+4 pct" in text and "todos os locais" in text
    text = client.get(
        url(scenario, "movements"), {"item": scenario.gauze.sysid, "location": scenario.room.sysid}
    ).content.decode()
    assert "há 4 pct" in text and "+10 pct" not in text
    # The desk has the stock under Balcão, with its own address.
    assert client.get(url(scenario, "counter")).status_code == 200


def test_a_count_is_opened_counted_and_closed_from_the_pages(scenario):
    scenario.buy(quantity="4")
    client = page(scenario)
    response = client.post(
        url(scenario, "counts"), {"location": str(scenario.pharmacy.sysid), "idempotency_key": "c1"}, follow=True
    )
    count = response.context["count"]
    (line,) = count.lines
    response = client.post(
        url(scenario, "count", count.sysid), {"action": "review", f"counted_{line.sysid}": "3"}, follow=True
    )
    text = response.content.decode()
    assert "Fechar o inventário" in text and "-1 pct" in text and "1 ajuste entra no estoque." in text
    assert scenario.balance() == 4  # Nothing changes before the confirmation.
    preview = response.context["preview"]
    close = url(scenario, "close_count", count.sysid)
    data = {"expected_revision": str(preview.count.revision), "digest": preview.digest}
    # What arrived meanwhile changes the difference: the page asks to check it again.
    scenario.buy(quantity="2")
    response = client.post(close, data, follow=True)
    assert "mudou desde que esta página abriu" in response.content.decode() and scenario.balance() == 6
    preview = response.context["preview"]
    data = {"expected_revision": str(preview.count.revision), "digest": preview.digest}
    response = client.post(close, data, follow=True)
    assert "Inventário fechado; as diferenças viraram ajustes." in response.content.decode()
    assert scenario.balance() == 3
    # A second click closes nothing again.
    response = client.post(close, data, follow=True)
    assert "O inventário já foi fechado." in response.content.decode() and scenario.balance() == 3
    assert page(scenario, scenario.side.doctor).get(close).status_code == 404


def test_the_doctor_reads_but_does_not_buy_and_the_setup_is_done(scenario):
    client = page(scenario, scenario.side.doctor)
    assert client.get(url(scenario, "home")).status_code == 200
    assert client.get(url(scenario, "purchase")).status_code == 404
    assert "Registrar entrada" not in client.get(url(scenario, "home")).content.decode()
    admin = page(scenario, scenario.side.admin)
    assert "O estoque está configurado." in admin.get(url(scenario, "setup")).content.decode()
