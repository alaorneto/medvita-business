"""The calls to the panel (#121, #122), the kiosk and the reception's QR code (#124) and the check-in link (#123)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from django.test import Client

from applications.med_scheduling.service_api import SchedulingService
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


def test_the_panel_shows_the_hour_of_the_clinic_before_anybody_is_called(scenario):
    from datetime import UTC, datetime
    from unittest import mock

    from django.utils import timezone

    from applications.med_patients.service_api import clinic_timezone

    with scenario.clinic.as_user(scenario.side.admin) as admin:
        zone = clinic_timezone(actor=admin).name
    _device, path = scenario.add_device(Device.Kind.PANEL, "TV da entrada")
    moment = datetime(2027, 1, 4, 15, 7, tzinfo=UTC)
    with mock.patch("django.utils.timezone.now", return_value=moment), timezone.override("Asia/Tokyo"):
        text = visit(path).content.decode()
    assert f"{moment.astimezone(ZoneInfo(zone)):%H:%M}" in text and "00:07" not in text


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
            assert answer.status_code == 401 and "Não encontramos sua consulta de hoje" in answer.content.decode()
        # A CPF without an appointment today says nothing more than an unknown one.
        assert text_of(unknown) == text_of(without) == text_of(wrong_date)
        arrived = visit(path, {"cpf": "52998224725", "birth_date": "31/12/1980"})
        html = arrived.content.decode()
        assert arrived.status_code == 200 and "Pronto, sua chegada está registrada" in html
        assert "M. A. S." in html and "Maria" not in html and "Silva" not in html and "09:00" not in html
        assert "529" not in html and "982" not in html  # Nor what was typed.
        assert 'http-equiv="refresh"' in html and 'http-equiv="refresh"' in unknown.content.decode()
    assert scenario.status(appointment) == "arrived"
    with scenario.clinic.as_system() as _actor:
        row = CheckIn.objects.get(appointment_id=appointment.sysid)
    assert row.via == "kiosk" and row.arrived_at is not None


def test_the_kiosk_asks_one_thing_at_a_time_and_tells_nothing_of_a_cpf(scenario):
    appointment = scenario.book(9)
    _device, path = scenario.add_device(Device.Kind.KIOSK, "Totem da entrada")
    with scenario.on_monday():
        first = visit(path).content.decode()
        assert "Digite o seu CPF" in first and "nascimento</label>" not in first
        # An incomplete number stays on the first step, and is not a refusal: many of them stop nothing.
        for _ in range(6):
            short = visit(path, {"cpf": "529.982"})
            assert short.status_code == 200 and "O CPF tem 11 números" in short.content.decode()
        known, unknown = visit(path, {"cpf": CPF}), visit(path, {"cpf": "390.533.447-05"})
        for answer in (known, unknown):
            assert answer.status_code == 200 and "Digite a sua data de nascimento" in answer.content.decode()
        digits = re.compile(r'value="[\d.-]+"')
        assert digits.sub("", text_of(known)) == digits.sub("", text_of(unknown))  # Of someone or of nobody.
        back = visit(path, {"cpf": CPF, "back": "1"}).content.decode()
        assert "Digite o seu CPF" in back and CPF in back
        impossible = visit(path, {"cpf": CPF, "birth_date": "31021980"})
        assert impossible.status_code == 401 and "Não encontramos sua consulta" in impossible.content.decode()
        assert scenario.status(appointment) == "scheduled"
        done = visit(path, {"cpf": CPF, "birth_date": "31121980"})  # As a numeric keyboard sends it.
        assert done.status_code == 200 and "Próximo paciente" in done.content.decode()
    assert scenario.status(appointment) == "arrived"


def test_the_desk_qr_asks_both_on_one_page_and_shows_the_clinic(scenario):
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin, changes=(("phone", "1133334444"),), expected_revision=practice.revision
        )
    scenario.book(9)
    _device, path = scenario.add_device(Device.Kind.DESK_QR, "QR do balcão")
    with scenario.on_monday():
        page = visit(path).content.decode()
        assert 'name="cpf"' in page and 'name="birth_date"' in page and "Avisar que cheguei" in page
        assert 'type="date"' not in page and "tel:1133334444" in page  # Before the patient says who they are.
        refused = visit(path, {"cpf": "390.533.447-05", "birth_date": "31121980"})
        assert refused.status_code == 401 and "390" not in refused.content.decode()
        assert "tel:1133334444" in refused.content.decode()
        done = visit(path, {"cpf": CPF, "birth_date": "31121980"}).content.decode()
    assert "Pronto, sua chegada está registrada" in done and "M. A. S." in done and "Maria" not in done
    assert "Falar com a clínica" in done and "tel:1133334444" in done


def test_in_an_arrival_order_session_the_answer_says_the_number(scenario):
    """The number of the panel, on the kiosk, by the QR code and on the link opened again (#227)."""
    scenario.walk_in_mondays()
    first = scenario.book(9, mode="walk_in")
    other = scenario.new_patient(full_name="João Pedro Lima", cpf="111.444.777-35", birth_date=BIRTH)
    second = scenario.book(9, other, mode="walk_in")
    _kiosk, kiosk = scenario.add_device(Device.Kind.KIOSK, "Totem da entrada")
    _qr, desk_qr = scenario.add_device(Device.Kind.DESK_QR, "QR do balcão")
    with scenario.on_monday():
        told = visit(kiosk, {"cpf": "111.444.777-35", "birth_date": "31/12/1980"}).content.decode()
        assert "No painel, você será chamado pelo número" in told and '"kiosk-answer-label">1</p>' in told
        told = visit(desk_qr, {"cpf": CPF, "birth_date": "31121980"}).content.decode()
        assert "No painel, você será chamado pelo número 2" in told and "M. A. S." not in told
    assert (scenario.call(second).label, scenario.call(first).label) == ("Nº 1", "Nº 2")


def test_who_follows_the_calls_is_who_reads_the_desk(scenario):
    clinic = scenario.clinic
    for user, organization, expected in (
        (scenario.side.reception, clinic.org_a, True),
        (scenario.side.finance, clinic.org_a, False),
        (clinic.b.reception, clinic.org_b, False),
    ):
        with clinic.as_user(user, organization) as actor:
            assert ReceptionService().follows(actor=actor) is expected


def test_the_kiosk_stops_after_five_refusals_in_the_hour(scenario):
    scenario.book(9)
    _device, path = scenario.add_device(Device.Kind.KIOSK, "Totem")
    with scenario.on_monday():
        answers = [visit(path, {"cpf": "390.533.447-05", "birth_date": "01/01/1990"}) for _ in range(5)]
        assert [answer.status_code for answer in answers] == [401] * 5
        assert "Fale com a recepção para registrar" in answers[-1].content.decode()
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
        html = page.content.decode()
        assert page.status_code == 200 and "Você já chegou?" in html and "Sua consulta é hoje, às 11:00." in html
        assert "Maria" not in html
        done = visit(path, {})
        html = done.content.decode()
        assert done.status_code == 200 and "Chegada registrada às 10:40" in html
        assert "M. A. S." in html and "Maria" not in html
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
