"""The calls to the panel (#121, #122), the kiosk and the reception's QR code (#124) and the check-in link (#123)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import pytest
from django.test import Client

from skeleton.service_api import Conflict, Forbidden, NotFound

from .. import integration
from ..models import CheckIn, Device
from ..service_api import ReceptionService, initials
from . import scenario as setup
from .scenario import BIRTH, CPF, NAME

scenario = setup.scenario


def visit(path, data=None):
    """A browser without a session: the page of the link and, with ``data``, its form posted."""
    client = Client()
    page = client.get(path)
    if data is None:
        return page
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode())
    fields = {**data, **({"csrfmiddlewaretoken": token.group(1)} if token else {})}
    return client.post(path, fields, HTTP_ORIGIN="http://testserver")


def text_of(page):
    """The page's text, without the form's token, which changes on each page."""
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "", page.content.decode())


def test_initials_mask_the_name():
    assert initials(NAME) == "M. A. S."
    assert initials("João dos Santos e Souza Lima Neto") == "J. S. S. L."
    assert initials("") == "—"


def test_a_call_needs_the_arrival_and_calling_again_repeats_it(scenario):
    appointment = scenario.book(9)
    with pytest.raises(Conflict) as refused:
        scenario.call(appointment)
    assert refused.value.code == "not_arrived"
    scenario.arrive(appointment)
    first = scenario.call(appointment)
    assert (first.label, first.room_name, first.room_id, first.times) == (
        "M. A. S.",
        "Consultório 2",
        scenario.room.sysid,
        1,
    )
    again = scenario.call(appointment, user=scenario.side.doctor)
    assert (again.sysid, again.times) == (first.sysid, 2)
    with scenario.on_monday(9), scenario.clinic.as_user(scenario.side.reception) as actor:
        assert [row.sysid for row in ReceptionService().calls(actor=actor)] == [first.sysid]
    with scenario.on_monday(9), scenario.clinic.as_user(scenario.side.finance) as actor:
        with pytest.raises(NotFound):  # The finance has no profile on the desk.
            ReceptionService().call(actor=actor, appointment_id=appointment.sysid)
    with scenario.clinic.as_user(scenario.clinic.b.admin, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            ReceptionService().calls(actor=actor)


def test_the_panel_shows_the_initials_and_the_room_and_stops_when_revoked(scenario):
    appointment = scenario.book(9)
    scenario.arrive(appointment)
    scenario.call(appointment)
    device, path = scenario.add_device(Device.Kind.PANEL, "TV da sala de espera", scenario.room.sysid)
    _all, every_room = scenario.add_device(Device.Kind.PANEL, "TV do corredor")
    with scenario.on_monday(9, 5):
        page = visit(path)
        text = page.content.decode()
        assert page.status_code == 200 and "M. A. S." in text and "Consultório 2" in text
        assert "Maria" not in text and "Silva" not in text and 'http-equiv="refresh"' in text
        assert "M. A. S." in visit(every_room).content.decode()
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        ReceptionService().revoke_device(actor=admin, device_id=device.sysid, expected_revision=device.revision)
    with scenario.on_monday(9, 6):
        assert visit(path).status_code == 404  # The core's neutral page at the next refresh.
    # Who does not manage the organization's access adds no device.
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        with pytest.raises(Forbidden):
            ReceptionService().add_device(actor=actor, kind="panel", name="TV", idempotency_key="x")


def test_the_kiosk_registers_the_arrival_and_never_tells_who_exists(scenario):
    appointment = scenario.book(9)
    _device, path = scenario.add_device(Device.Kind.KIOSK, "Totem da entrada")
    nobody_today = scenario.new_patient(full_name="Sem Consulta", cpf="111.444.777-35", birth_date=BIRTH)
    assert nobody_today
    with scenario.on_monday():
        unknown = visit(path, {"cpf": "390.533.447-05", "birth_date": "31/12/1980"})
        without = visit(path, {"cpf": "111.444.777-35", "birth_date": "31/12/1980"})
        wrong_date = visit(path, {"cpf": CPF, "birth_date": "30/12/1980"})
        for answer in (unknown, without, wrong_date):
            assert answer.status_code == 401 and "Não encontramos uma consulta de hoje" in answer.content.decode()
        # A CPF without an appointment today says nothing more than an unknown one.
        assert text_of(unknown) == text_of(without)
        arrived = visit(path, {"cpf": "52998224725", "birth_date": "31/12/1980"})
        assert arrived.status_code == 200 and "Chegada registrada para a consulta das 09:00" in arrived.content.decode()
        assert NAME not in arrived.content.decode()
    assert scenario.status(appointment) == "arrived"
    with scenario.clinic.as_system() as _actor:
        row = CheckIn.objects.get(appointment_id=appointment.sysid)
    assert row.via == "kiosk" and row.arrived_at is not None


def test_the_kiosk_stops_after_five_refusals_in_the_hour(scenario):
    scenario.book(9)
    _device, path = scenario.add_device(Device.Kind.KIOSK, "Totem")
    with scenario.on_monday():
        answers = [visit(path, {"cpf": "390.533.447-05", "birth_date": "01/01/1990"}) for _ in range(5)]
        assert [answer.status_code for answer in answers] == [401] * 5
        assert "Procure a recepção" in answers[-1].content.decode()
        # Even the right data waits for the window: the core answers without calling the app.
        assert visit(path, {"cpf": CPF, "birth_date": "31/12/1980"}).status_code == 429
    # The reception's QR code is another link, with its own limit.
    _qr, qr_path = scenario.add_device(Device.Kind.DESK_QR, "QR do balcão")
    with scenario.on_monday():
        assert visit(qr_path, {"cpf": CPF, "birth_date": "31/12/1980"}).status_code == 200


class Sender:
    """The Mensagens app as the registry gives it: ``send_link`` records the call."""

    sent: list = []

    def send_link(self, **values):
        Sender.sent.append(values)


def test_the_check_in_link_goes_on_the_day_once_and_registers_the_arrival(scenario, monkeypatch):
    Sender.sent = []
    appointment = scenario.book(11)
    monkeypatch.setattr(integration, "messages_sender", lambda: Sender)
    with scenario.on_monday(7), scenario.clinic.as_system():
        integration.send_links()  # Four hours before: not yet.
    assert Sender.sent == []
    with scenario.on_monday(8, 30), scenario.clinic.as_system():
        integration.send_links()
        integration.send_links()  # Once.
    [sent] = Sender.sent
    assert (sent["kind"], sent["patient_id"], sent["appointment_id"]) == (
        "med_reception.check_in",
        scenario.patient.sysid,
        appointment.sysid,
    )
    path = urlsplit(sent["url"]).path
    with scenario.on_monday(10, 40):
        page = visit(path)
        assert page.status_code == 200 and "consulta de hoje às 11:00" in page.content.decode()
        done = visit(path, {})
        assert done.status_code == 200 and "Chegada registrada" in done.content.decode()
        assert visit(path).status_code == 404  # Used.
    assert scenario.status(appointment) == "arrived"
    with scenario.clinic.as_system():
        row = CheckIn.objects.get(appointment_id=appointment.sysid)
    assert row.via == "link" and row.sent_at is not None


def test_without_the_messages_app_nothing_is_sent(scenario):
    scenario.book(11)
    with scenario.on_monday(9), scenario.clinic.as_system():
        integration.send_links()
        assert CheckIn.objects.get().link_id is None


def test_another_organization_reads_nothing_of_the_desk(scenario):
    scenario.book(9)
    with scenario.clinic.as_system(scenario.clinic.org_b):
        assert not CheckIn.objects.exists()
    with scenario.clinic.as_user(scenario.clinic.b.reception, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            ReceptionService().desk(actor=actor)
