"""The prior authorization of the appointment's procedure at the operator, with a double (#241, ADR 11)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from unittest import mock

import pytest
from cryptography.fernet import Fernet
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, integration
from ..jobs import MAX_ATTEMPTS, STALE_AFTER
from ..models import Authorization, ClinicalIndication
from ..service_api import InsuranceService
from ..tiss import validation
from . import authorization_xml as xml
from . import eligibility_xml
from . import scenario as setup

scenario = setup.scenario
INDICATION = "Dor torácica há três dias"
NS = "{http://www.ans.gov.br/padroes/tiss/schemas}"


class FakeOperator:
    """The operator's webservice: records each message and answers about the guide it names.

    ``answers`` are the values of ``authorization_xml.answer``, bytes of a ready answer or an exception.
    """

    def __init__(self, *answers):
        self.answers = list(answers) or [{}]
        self.messages = []

    def _reply(self, operation, url, message):
        self.messages.append((operation, url, message))
        found = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(found, Exception):
            raise found
        if isinstance(found, dict):
            found = xml.answer(operation, **({"guide": xml.guide_of(message)} | found))
        return backends.Answer(200, found)

    def authorization(self, *, url, message):
        return self._reply("request", url, message)

    def authorization_status(self, *, url, message):
        return self._reply("status", url, message)


@pytest.fixture
def ready(scenario, settings):
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    scenario.saude_boa = scenario.priced()
    scenario.billing()
    scenario.webservice(
        scenario.saude_boa,
        authorization_url="https://tiss.saudeboa.example/ws/autorizacao",
        authorization_status_url="https://tiss.saudeboa.example/ws/situacao",
    )
    return scenario


def ask(ready, appointment, user=None, **values):
    with ready.clinic.as_user(user or ready.side.reception) as actor:
        InsuranceService().request_authorization(
            actor=actor,
            appointment_id=appointment.sysid,
            idempotency_key=values.pop("key", "") or ready.key("authorization"),
            **values,
        )


def refresh(ready, appointment, user=None):
    with ready.clinic.as_user(user or ready.side.reception) as actor:
        InsuranceService().refresh_authorization(
            actor=actor, appointment_id=appointment.sysid, idempotency_key=ready.key("refresh")
        )


def panel(ready, appointment, user=None):
    with ready.clinic.as_user(user or ready.side.reception) as actor:
        return InsuranceService().appointment_authorization(actor=actor, appointment_id=appointment.sysid)


def approved(ready, appointment, *answers, **values):
    """Ask for the authorization of ``appointment`` and run the jobs with the operator's ``answers``."""
    double = FakeOperator(*answers)
    with backends.override(double):
        ask(ready, appointment, **values)
        run_pending_jobs()
    return double


def finish(ready, booked):
    """The appointment already booked, seen and completed at the reception, up to the guide."""
    scheduling = SchedulingService()
    starts = booked.starts_at
    with ready.clinic.as_user(ready.side.reception) as actor:
        with mock.patch("django.utils.timezone.now", return_value=starts - timedelta(minutes=5)):
            arrived = scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
        with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(minutes=30)):
            scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
    with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(hours=1)):
        run_pending_jobs()


def page(ready, appointment, user=None):
    client = Client()
    client.force_login(user or ready.side.reception)
    url = reverse("med_scheduling:appointment", args=(ready.clinic.org_a.pk, appointment.sysid))
    return client, client.get(url).content.decode()


def submit(client, text, url, **values):
    """Post the panel's form as a browser does, with the CSRF token of the page checked."""
    client.handler.enforce_csrf_checks = True
    fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', text[text.index(url) :].split("</form>")[0]))
    return client.post(url, fields | values, follow=True)


# ------------------------------------------------------------------------------ the request


def test_the_reception_asks_from_the_panel_without_clinical_data(ready):
    appointment = ready.book()
    client, text = page(ready, appointment)
    assert "Autorização prévia" in text and "Pedir autorização" in text and "Indicação clínica" not in text
    url = reverse("med_insurance:request_authorization", args=(ready.clinic.org_a.pk, appointment.sysid))
    double = FakeOperator()
    with backends.override(double):
        assert "Autorização pedida à operadora" in submit(client, text, url).content.decode()
        run_pending_jobs()
    ((operation, sent_to, message),) = double.messages
    assert (operation, sent_to) == ("request", "https://tiss.saudeboa.example/ws/autorizacao")
    assert b"indicacaoClinica" not in message and b"Maria" not in message
    latest = panel(ready, appointment).latest
    assert (latest.status, latest.authorization_code, str(latest.valid_until)) == (
        "approved",
        "SENHA123",
        "2027-03-31",
    )
    _, text = page(ready, appointment)
    assert "Autorizada" in text and "SENHA123" in text and "OP-778899" in text and "31/03/2027" in text
    assert "Pedir autorização" not in text and xml.FREE_TEXT not in text


def test_the_professional_sends_the_indication_and_only_that_person_reads_it(ready):
    appointment = ready.book()
    doctor = ready.side.doctor
    client, text = page(ready, appointment, doctor)
    assert "Indicação clínica (opcional)" in text
    url = reverse("med_insurance:request_authorization", args=(ready.clinic.org_a.pk, appointment.sysid))
    double = FakeOperator({"status": "2"})
    with backends.override(double):
        submit(client, text, url, indication=INDICATION)
        run_pending_jobs()
    assert "<ans:indicacaoClinica>Dor toracica ha tres dias<" in double.messages[0][2].decode("iso-8859-1")
    mine = panel(ready, appointment, doctor)
    assert mine.indication == INDICATION and INDICATION not in repr(mine)
    assert INDICATION in page(ready, appointment, doctor)[1]
    for other in (ready.side.reception, ready.side.finance, ready.side.admin):
        try:
            seen = panel(ready, appointment, other)
        except NotFound:
            continue
        assert seen.latest.has_indication and seen.indication == ""
        assert INDICATION not in page(ready, appointment, other)[1]
    with ready.clinic.as_system():
        row = ClinicalIndication.objects.get()
        assert (row.visibility, row.owner_id, row.patient_id) == ("private", doctor.pk, ready.patient.sysid)


def test_nobody_else_writes_an_indication(ready):
    appointment = ready.book()
    for user in (ready.side.reception, ready.side.finance):
        with pytest.raises(Forbidden):
            ask(ready, appointment, user, indication=INDICATION)
    with pytest.raises(InvalidInput):
        ask(ready, appointment, ready.side.doctor, indication="a" * 501)
    with ready.clinic.as_system():
        assert not ClinicalIndication.objects.exists() and not Authorization.objects.exists()


def test_the_same_request_is_one_authorization_and_an_open_one_refuses_another(ready):
    appointment = ready.book()
    double = FakeOperator({"status": "2"})
    with backends.override(double):
        ask(ready, appointment, key="same")
        ask(ready, appointment, key="same")
        run_pending_jobs()
        ask(ready, appointment, key="same")
        run_pending_jobs()
        with pytest.raises(Conflict) as error:
            ask(ready, appointment)
    assert error.value.code == "already_open"
    assert len(double.messages) == 1


def test_what_the_request_needs_is_said_before_asking(ready):
    assert panel(ready, ready.book("odd")).blocked == "no_procedure"
    private = ready.book("priv")
    assert panel(ready, private).blocked == "not_insurance"
    assert "Autorização prévia" not in page(ready, private)[1]
    appointment = ready.book()
    ready.webservice(ready.saude_boa, authorization_url="")
    with pytest.raises(Conflict) as error:
        ask(ready, appointment)
    assert error.value.code == "no_webservice"
    assert "Pedir autorização" not in page(ready, appointment)[1]


def test_without_the_cbos_the_request_is_blocked(scenario, settings):
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    operator = scenario.priced()
    scenario.billing(cbos="")
    scenario.webservice(operator, authorization_url="https://tiss.saudeboa.example/ws/autorizacao")
    appointment = scenario.book()
    assert panel(scenario, appointment).blocked == "no_billing_data"
    assert "Faltam dados do faturamento" in page(scenario, appointment)[1]


# ------------------------------------------------------------------------------ the answers


def test_a_denial_shows_the_reason_and_can_be_asked_again_with_another_guide(ready):
    appointment = ready.book()
    double = approved(ready, appointment, {"status": "3", "denials": ("1013",)})
    found = panel(ready, appointment)
    assert (found.latest.status, found.latest.reason, found.blocked) == ("denied", "1013", "")
    assert found.latest.reason_label and found.latest.reason_label != "1013"
    assert "Pedir de novo" in page(ready, appointment)[1]
    again = approved(ready, appointment)
    assert panel(ready, appointment).latest.status == "approved"
    assert xml.guide_of(again.messages[0][2]) != xml.guide_of(double.messages[0][2])


def test_the_situation_is_asked_until_the_operator_decides(ready):
    appointment = ready.book()
    double = FakeOperator({"status": "5"}, {})
    with backends.override(double):
        ask(ready, appointment)
        run_pending_jobs()
        client, text = page(ready, appointment)
        assert "Aguarda documentos" in text and "responda no portal dela" in text
        url = reverse("med_insurance:refresh_authorization", args=(ready.clinic.org_a.pk, appointment.sysid))
        assert "Situação pedida à operadora" in submit(client, text, url).content.decode()
        run_pending_jobs()
    assert [item[0] for item in double.messages] == ["request", "status"]
    assert xml.guide_of(double.messages[0][2]) == xml.guide_of(double.messages[1][2])
    assert panel(ready, appointment).latest.status == "approved"
    with pytest.raises(Conflict) as error:
        refresh(ready, appointment)
    assert error.value.code == "not_waiting"


def test_a_failed_situation_check_keeps_what_was_known(ready):
    appointment = ready.book()
    double = FakeOperator({"status": "2"}, eligibility_xml.fault("LoginInvalido"))
    with backends.override(double):
        ask(ready, appointment)
        run_pending_jobs()
        refresh(ready, appointment)
        run_pending_jobs()
    latest = panel(ready, appointment).latest
    assert (latest.status, latest.reason, latest.waiting) == ("analysis", "refused:LoginInvalido", False)


def test_the_operator_offline_is_tried_again_and_the_next_request_keeps_the_guide(ready):
    appointment = ready.book()
    double = FakeOperator(Unavailable())
    with backends.override(double):
        ask(ready, appointment)
        run_pending_jobs()
        latest = panel(ready, appointment).latest
        assert (latest.status, latest.waiting) == ("queued", True)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(hours=2 * attempt)):
                run_pending_jobs()
        assert len(double.messages) == MAX_ATTEMPTS
    later = timezone.now() + STALE_AFTER + timedelta(minutes=1)
    with mock.patch("django.utils.timezone.now", return_value=later):
        found = panel(ready, appointment)
        assert (found.latest.status, found.latest.reason, found.blocked) == ("failed", "unavailable", "")
        again = approved(ready, appointment)
    assert panel(ready, appointment).latest.status == "approved"
    assert xml.guide_of(again.messages[0][2]) == xml.guide_of(double.messages[0][2])


def test_the_real_client_only_calls_a_declared_host(ready):
    appointment = ready.book()
    ask(ready, appointment)
    run_pending_jobs()
    latest = panel(ready, appointment).latest
    assert (latest.status, latest.reason) == ("failed", "host_not_declared")


# ------------------------------------------------------------------------------ the guide


def test_the_guide_and_the_batch_carry_the_authorization(ready):
    exam = ready.book("exam")
    consultation = ready.book("cons")
    approved(ready, exam, {"code": "40301630"})
    approved(ready, consultation)
    numbers = {item.sysid: panel(ready, item).latest.guide_number for item in (exam, consultation)}
    finish(ready, exam)
    finish(ready, consultation)
    guides = {item.appointment_id: item for item in ready.guides("issued")}
    for appointment, number in numbers.items():
        guide = guides[appointment]
        assert (guide.number, guide.authorization_code, guide.operator_guide_number) == (
            number,
            "SENHA123",
            "OP-778899",
        )
    client = Client()
    client.force_login(ready.side.finance)
    listed = client.get(reverse("med_insurance:home", args=(ready.clinic.org_a.pk,)), {"tab": "issued"})
    assert "SENHA123" in listed.content.decode()
    for kind, path in (
        ("sadt", f".//{NS}guiaSP-SADT/{NS}dadosAutorizacao/{NS}numeroGuiaOperadora"),
        ("consultation", f".//{NS}guiaConsulta/{NS}numeroGuiaOperadora"),
    ):
        made = ready.batch(ready.saude_boa, kind)
        with ready.as_finance() as actor:
            content = InsuranceService().batch_file(actor=actor, batch_id=made.sysid).content
        assert validation.validate(content).getroot().findtext(path) == "OP-778899"
        assert (b"<ans:senha>SENHA123</ans:senha>" in content) is (kind == "sadt")


def test_an_approval_after_the_guide_reaches_it_and_never_one_already_in_a_batch(ready):
    first, second = ready.book("exam"), ready.book("exam")
    waiting = {"status": "2", "code": "40301630"}
    for appointment in (first, second):
        approved(ready, appointment, waiting)
    finish(ready, first)
    ready.batch(ready.saude_boa, "sadt")
    finish(ready, second)
    double = FakeOperator({"code": "40301630"})
    with backends.override(double):
        refresh(ready, first)
        refresh(ready, second)
        run_pending_jobs()
    codes = {item.appointment_id: item.authorization_code for item in ready.guides("issued")}
    assert codes == {first.sysid: "", second.sysid: "SENHA123"}


def test_an_authorization_follows_the_appointment_moved_to_another_schedule(ready):
    side = ready.side
    scheduling = SchedulingService()
    with ready.clinic.as_user(side.admin) as admin:
        other = scheduling.create_schedule(
            actor=admin,
            name="Agenda da tarde",
            professional_id=ready.professional.sysid,
            writer_group_ids=(side.groups["reception"],),
            reader_group_ids=(side.groups["finance"],),
            idempotency_key="other-schedule",
        )
    appointment = ready.book()
    approved(ready, appointment)
    with ready.clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=other.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=other.revision,
        )
        moved = scheduling.reschedule(
            actor=actor,
            appointment_id=appointment.sysid,
            starts_at=appointment.starts_at,
            expected_revision=appointment.revision,
            schedule_id=other.sysid,
            idempotency_key="move",
        )
    assert moved.sysid != appointment.sysid
    run_pending_jobs()
    assert panel(ready, appointment).latest is None
    assert panel(ready, moved).latest.authorization_code == "SENHA123"


def test_an_expired_authorization_is_not_written_on_the_guide(ready):
    appointment = ready.book()
    approved(ready, appointment, {"authorized_on": "2020-01-01", "valid_until": "2020-02-01"})
    finish(ready, appointment)
    (guide,) = ready.guides("issued")
    assert (guide.authorization_code, guide.authorized_on) == ("", None)
    assert guide.number == panel(ready, appointment).latest.guide_number


# ------------------------------------------------------------------------------ who may


def test_another_organization_reaches_nothing(ready):
    appointment = ready.book()
    approved(ready, appointment, {"status": "2"})
    clinic = ready.clinic
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor:
        service = InsuranceService()
        for call in (service.request_authorization, service.refresh_authorization):
            with pytest.raises(NotFound):
                call(actor=actor, appointment_id=appointment.sysid, idempotency_key="b")
        with pytest.raises(NotFound):
            service.appointment_authorization(actor=actor, appointment_id=appointment.sysid)


def test_the_report_of_the_data_subject_has_the_authorization_and_the_indication_only_to_who_wrote_it(ready):
    appointment = ready.book()
    approved(ready, appointment, {"status": "2"}, user=ready.side.doctor, indication=INDICATION)
    found = {}
    for name in ("reception", "doctor"):
        with ready.clinic.as_user(getattr(ready.side, name)) as actor:
            found[name] = str(integration.patient_data(actor=actor, patient_id=ready.patient.sysid))
    assert "Em análise" in found["reception"] and INDICATION not in found["reception"]
    assert INDICATION in found["doctor"]


def test_a_professional_reaches_only_the_own_appointments(ready):
    side = ready.side
    scheduling = SchedulingService()
    with ready.clinic.as_user(side.admin) as admin:
        colleague = scheduling.register_professional(
            actor=admin,
            display_name="Dr. Beto",
            council_number="654321",
            council_state="SP",
            idempotency_key="colleague",
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda do Dr. Beto",
            professional_id=colleague.sysid,
            writer_group_ids=(side.groups["reception"],),
            reader_group_ids=(side.groups["physicians"],),
            idempotency_key="colleague-schedule",
        )
    with ready.clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    ready.schedule = schedule
    appointment = ready.book()
    with ready.clinic.as_user(side.doctor) as actor:
        assert scheduling.appointment(actor=actor, appointment_id=appointment.sysid)  # reads it, as a colleague
    with pytest.raises(NotFound):
        panel(ready, appointment, side.doctor)
    with pytest.raises(NotFound):
        ask(ready, appointment, side.doctor, indication=INDICATION)
    assert "Autorização prévia" not in page(ready, appointment, side.doctor)[1]
