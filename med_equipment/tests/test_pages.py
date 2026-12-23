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
    assert "Nenhum equipamento cadastrado." in text and "Novo equipamento" in text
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
    text = client.get(url(scenario, "home")).content.decode()
    assert "EQ000001" in text and "Recebido" in text
    assert "EQ000001" not in client.get(url(scenario, "home") + "?state=stopped").content.decode()
    assert "EQ000001" in client.post(url(scenario, "home"), {"q": "eq0000"}).content.decode()
    assert "EQ000001" not in client.post(url(scenario, "home"), {"q": "autoclave"}).content.decode()


def test_the_record_card_opens_and_closes_an_order(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    client = page(scenario)
    response = client.post(
        url(scenario, "action", item.sysid, "status"),
        {"status": "in_service", "occurred_on": setup.today().isoformat(), "expected_revision": item.revision},
        follow=True,
    )
    assert "Situação do equipamento atualizada." in response.content.decode()
    scenario.book(scenario.patient())
    address = url(scenario, "open_order", item.sysid)
    text = client.get(address).content.decode()
    assert "O aparelho sai da agenda até a ordem ser fechada." in text
    assert "1 consulta já marcada usa este aparelho" in text and "Abrir ordem e parar o aparelho" in text
    refused = client.post(address, {"kind": "corrective", "executor": "internal", "problem": ""})
    assert refused.status_code == 400 and "Descreva o problema relatado." in refused.content.decode()
    data = {"kind": "corrective", "problem": "Imagem com ruído", "executor": "internal", "idempotency_key": "o-1"}
    response = client.post(address, data, follow=True)
    text = response.content.decode()
    assert "Ordem OS000001 aberta." in text and "O aparelho saiu da agenda." in text
    assert "Consultas marcadas com ele (1)" in text and "Maria Paciente" in text and "Remarcar" in text
    # A second click opens nothing: it leads to the order already open.
    assert "OS000001" in client.post(address, data, follow=True).content.decode()
    text = client.get(url(scenario, "detail", item.sysid)).content.decode()
    assert "1 consulta marcada usa este aparelho" in text and "Ver a ordem de serviço" in text
    text = client.get(url(scenario, "home") + "?state=stopped").content.decode()
    assert "1 consulta marcada usa" in text and "Ver a ordem" in text and "Parado hoje" in text
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        (found,) = EquipmentService().orders(actor=actor, equipment_id=item.sysid)
    order = url(scenario, "order", found.sysid)
    assert "Revisar e fechar" in client.get(order + "?close=1").content.decode()
    data = {
        "action": "close",
        "performed_on": setup.today().isoformat(),
        "result": "approved",
        "report": "Cabo trocado",
        "expected_revision": found.revision,
    }
    text = client.post(order, data).content.decode()
    assert "A ordem é selada e não muda mais." in text and "Cabo trocado" in text
    assert "O equipamento volta ao uso e à agenda." in text
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert EquipmentService().order(actor=actor, order_id=found.sysid).status == "open"
    assert 'value="approved" selected' in client.post(order, data | {"back": "1"}).content.decode()
    text = client.post(order, data | {"confirmed": "1"}, follow=True).content.decode()
    assert "Ordem OS000001 fechada e selada." in text and "Em uso" in text


def test_retiring_says_what_changes_and_asks_the_reason(scenario):
    item = scenario.register()
    scenario.plan(item)
    client = page(scenario)
    address = url(scenario, "retire", item.sysid)
    response = client.post(
        url(scenario, "action", item.sysid, "status"),
        {"status": "retired", "occurred_on": setup.today().isoformat(), "expected_revision": item.revision},
    )
    assert response["Location"] == address
    text = client.get(address).content.decode()
    assert "1 plano de manutenção é encerrado." in text and "A baixa não pode ser desfeita." in text
    text = client.post(address, {"expected_revision": item.revision}, follow=True).content.decode()
    assert "Escolha o motivo da baixa." in text
    data = {"expected_revision": item.revision + 1, "retired_reason": "discarded"}
    assert "O registro mudou" in client.post(address, data, follow=True).content.decode()
    text = client.post(address, data | {"expected_revision": item.revision}, follow=True).content.decode()
    assert "Baixa registrada." in text and "Baixado" in text and "Editar ficha" not in text
    assert client.get(address).status_code == 404
    assert page(scenario, scenario.side.doctor).get(address).status_code == 404


def test_every_part_of_the_record_card_opens(scenario):
    item = scenario.register(acquisition_value=100_000, supplier_id=scenario.supplier.sysid, acquired_on=setup.today())
    scenario.plan(item)
    client = page(scenario)
    for tab, expected in (
        ("plans", "Cadastrar plano"),
        ("orders", "Nenhuma ordem de serviço."),
        ("costs", "Lançar a aquisição"),
        ("files", "Nenhum arquivo anexado."),
        ("history", "Salvar a situação"),
        ("other", "Fabricante e modelo"),
    ):
        response = client.get(url(scenario, "detail", item.sysid) + f"?tab={tab}")
        assert response.status_code == 200 and expected in response.content.decode(), tab
    assert client.get(url(scenario, "export_period")).status_code == 200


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
    assert reader.get(url(scenario, "open_order", item.sysid)).status_code == 404
    assert reader.get(url(scenario, "new")).status_code == 404
    other = Client()
    other.force_login(scenario.clinic.b.reception)
    for name in ("detail", "open_order", "retire"):
        assert other.get(url(scenario, name, item.sysid)).status_code in (403, 404)


def test_the_setup_step_creates_the_book_once(clinic):
    clinic.activate("med_equipment")
    side = clinic.a
    client = Client()
    client.force_login(side.admin)
    address = reverse("med_equipment:setup", args=(clinic.org_a.pk,))
    response = client.get(address)
    assert response.status_code == 200 and "Criar livro" in response.content.decode()
    response = client.post(
        address, {"writer_groups": [str(side.groups["reception"])], "reader_groups": [str(side.groups["physicians"])]}
    )
    assert response.status_code == 302
    assert "Ligue quando quiser." not in client.get(address).content.decode()
    assert "estão configurados" in client.get(address).content.decode()
