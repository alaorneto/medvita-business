"""The Equipamentos pages: the list and its exports, the record card, the service order and the setup."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from ..service_api import EquipmentService
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.reception)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_equipment:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_the_list_registers_and_opens_the_record_card(scenario):
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Nenhum equipamento com estes filtros." in text and "Novo equipamento" in text
    assert "Business" not in text
    text = client.get(url(scenario, "new")).content.decode()
    assert "Ultrassom 1" in text and "Manutenção Técnica Ltda" in text
    response = client.post(
        url(scenario, "new"),
        {
            "name": "Ultrassom portátil",
            "kind": "Ultrassom",
            "serial_number": "SN-77",
            "room": str(scenario.room.sysid),
            "supplier": str(scenario.supplier.sysid),
            "acquisition_value": "12.000,00",
            "useful_life_months": "60",
            "acquired_on": "2026-01-15",
            "idempotency_key": "page-1",
        },
        follow=True,
    )
    text = response.content.decode()
    assert response.status_code == 200 and "Equipamento EQ000001 cadastrado." in text
    assert "R$ 12.000,00" in text and "R$ 200,00 por mês" in text
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        (item,) = [row for row in EquipmentService().list(actor=actor) if row.name == "Ultrassom portátil"]
    # #263: the browser only shows an ISO date in a date field; anything else would be saved as empty.
    assert 'value="2026-01-15"' in client.get(url(scenario, "edit", item.sysid)).content.decode()
    text = client.get(url(scenario, "home") + "?status=received").content.decode()
    assert "EQ000001" in text and "Recebido" in text
    assert "EQ000001" not in client.get(url(scenario, "home") + "?status=in_service").content.decode()


def test_the_record_card_opens_and_closes_an_order(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    client = page(scenario)
    response = client.post(
        url(scenario, "action", item.sysid, "status"),
        {"status": "in_service", "occurred_on": setup.today().isoformat(), "expected_revision": item.revision},
        follow=True,
    )
    assert "Situação do equipamento atualizada." in response.content.decode()
    response = client.post(
        url(scenario, "action", item.sysid, "order"),
        {"kind": "corrective", "problem": "Imagem com ruído", "executor": "internal", "idempotency_key": "o-1"},
        follow=True,
    )
    text = response.content.decode()
    assert "Ordem OS000001 aberta." in text and "Fechar e selar" in text
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        (found,) = EquipmentService().orders(actor=actor, equipment_id=item.sysid)
    response = client.post(
        url(scenario, "order", found.sysid),
        {
            "action": "close",
            "performed_on": setup.today().isoformat(),
            "result": "approved",
            "report": "Cabo trocado",
            "expected_revision": found.revision,
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Ordem OS000001 fechada e selada." in text and "Em uso" in text


def test_the_inventory_downloads_as_csv_named_by_the_date(scenario):
    scenario.register(name="ECG")
    response = page(scenario).post(url(scenario, "export", "inventory"))
    assert response["Content-Type"].startswith("text/csv")
    assert response["Content-Disposition"].startswith('attachment; filename="equipamentos-inventario-')
    assert "ECG" in response.content.decode("utf-8-sig")


def test_a_reader_sees_no_actions_and_another_organization_gets_404(scenario):
    item = scenario.register()
    reader = page(scenario, scenario.side.doctor)
    text = reader.get(url(scenario, "detail", item.sysid)).content.decode()
    assert "Ultrassom" in text and "Editar ficha" not in text and "Abrir ordem" not in text
    assert reader.get(url(scenario, "new")).status_code == 404
    other = Client()
    other.force_login(scenario.clinic.b.reception)
    assert other.get(url(scenario, "detail", item.sysid)).status_code in (403, 404)


def test_the_setup_step_creates_the_book_once(clinic):
    clinic.activate("med_equipment")
    side = clinic.a
    client = Client()
    client.force_login(side.admin)
    address = reverse("med_equipment:setup", args=(clinic.org_a.pk,))
    response = client.get(address)
    assert response.status_code == 200 and "Salvar e continuar" in response.content.decode()
    response = client.post(
        address, {"writer_groups": [str(side.groups["reception"])], "reader_groups": [str(side.groups["physicians"])]}
    )
    assert response.status_code == 302
    assert "estão configurados" in client.get(address).content.decode()
