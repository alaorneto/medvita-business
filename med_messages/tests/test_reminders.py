"""Reminders of the appointments (#88): rules of each schedule, the queue from the schedule's events and the send.

The provider is always a double: ``backends.override`` for the send job and ``outbound_double`` for
the WhatsApp backend itself. The clock moves with ``timezone.now`` patched to the send time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.service_api import Conflict, InvalidInput
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, services
from ..backends import OutgoingMessage, SendResult
from ..backends.whatsapp import error_code, phone_e164
from ..service_api import MessagesService

SP = ZoneInfo("America/Sao_Paulo")
PURPOSE = "med_patients.contact"
PHONE = "61999990000"
EMAIL = "cida@example.test"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class FakeBackend:
    channel: str = "whatsapp"
    results: list[SendResult] = field(default_factory=list)
    sent: list[OutgoingMessage] = field(default_factory=list)

    def send(self, *, message: OutgoingMessage) -> SendResult:
        self.sent.append(message)
        return self.results.pop(0) if self.results else SendResult(provider_id=f"wamid.{len(self.sent)}")


@dataclass
class Clinic:
    """Organization A with a schedule of Dra. Ana, a reminder 48 hours before and one patient."""

    clinic: Any
    schedule: Any
    kind: Any
    discreet: Any
    rule: Any
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def patient(self, *, consent: bool = True, **values: Any) -> Any:
        values.setdefault("full_name", "Maria Aparecida da Silva")
        values.setdefault("phone", PHONE)
        values.setdefault("email", EMAIL)
        values.setdefault("contact_preference", "whatsapp")
        with self.clinic.as_user(self.side.reception) as actor:
            patient = PatientService().create(actor=actor, data=PatientInput(**values))
            if consent:
                PatientService().grant_consent(
                    actor=actor,
                    patient_id=patient.sysid,
                    purpose=PURPOSE,
                    collected_via="paper",
                    idempotency_key=f"grant-{patient.sysid}",
                )
        return patient

    def book(self, patient: Any, *, kind: Any = None, day: date | None = None) -> Any:
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=patient.sysid,
                appointment_type_id=(kind or self.kind).sysid,
                starts_at=starts,
                idempotency_key=f"book-{starts.isoformat()}",
            )
        run_pending_jobs()
        return booked

    def messages(self, patient: Any) -> tuple[Any, ...]:
        with self.clinic.as_user(self.side.reception) as actor:
            return MessagesService().patient_messages(actor=actor, patient_id=patient.sysid)

    def at(self, when: datetime) -> Any:
        """Run the due jobs with the clock at ``when``."""
        with mock.patch("django.utils.timezone.now", return_value=when):
            return run_pending_jobs()


@pytest.fixture
def ready(clinic):
    side = clinic.a
    groups = side.groups
    clinic.activate("med_messages")
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
        scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(actor=admin, code="consulta", name="Consulta", idempotency_key="kind")
        discreet = scheduling.add_appointment_type(
            actor=admin, code="psiq", name="Psiquiatria", discreet=True, idempotency_key="psiq"
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=tuple(groups.values()),
            idempotency_key="schedule",
        )
        MessagesService().setup(
            actor=admin, reader_group_ids=(groups["reception"], groups["professionals"]), idempotency_key="center"
        )
        (template,) = MessagesService().templates(actor=admin)
        rule = MessagesService().add_reminder_rule(
            actor=admin, schedule_id=schedule.sysid, hours_before=48, template_id=template.sysid, idempotency_key="48h"
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    return Clinic(clinic, schedule, kind, discreet, rule)


@pytest.fixture
def whatsapp():
    with backends.override("whatsapp", FakeBackend()) as fake:
        yield fake


# ---------------------------------------------------------------- unit: templates and time


def test_template_fields_accept_only_when_where_and_with_whom(subtests):
    assert services.template_fields("Em {data} às {hora}, {local}, com {profissional}; {data}.") == (
        "data",
        "hora",
        "local",
        "profissional",
    )
    for body, error in (
        ("Sua consulta de {tipo} em {data}", "tipo"),
        ("Olá {paciente}", "paciente"),
        ("Em {data às {hora}", "unbalanced"),
        ("Em data} às {hora}", "unbalanced"),
        ("   ", "empty"),
    ):
        with subtests.test(body=body), pytest.raises(ValueError, match=error):
            services.template_fields(body)


def test_render_fills_the_text_and_the_variables_in_order():
    values = {"data": "10/08/2027", "hora": "08:00", "local": "Clínica", "profissional": "Dra. Ana"}
    text, variables = services.render("{hora} de {data} com {profissional} ({hora})", values)
    assert text == "08:00 de 10/08/2027 com Dra. Ana (08:00)"
    assert variables == ("08:00", "10/08/2027", "Dra. Ana")


def test_send_time_and_values_in_the_clinic_time_zone():
    starts = datetime(2027, 8, 10, 11, 0, tzinfo=ZoneInfo("UTC"))
    assert services.send_time(starts, 48) == datetime(2027, 8, 8, 11, 0, tzinfo=ZoneInfo("UTC"))
    notice = mock.Mock(
        starts_at=starts,
        timezone="America/Sao_Paulo",
        modality="in_person",
        clinic_name="Clínica",
        clinic_address="Rua A, 1",
        clinic_city="Brasília",
        clinic_state="DF",
        professional_name="Dra. Ana",
        type_label="Psiquiatria",
    )
    values = services.notice_values(notice)
    assert values == {
        "data": "10/08/2027",
        "hora": "08:00",
        "local": "Clínica, Rua A, 1, Brasília/DF",
        "profissional": "Dra. Ana",
    }
    notice.modality = "telehealth"
    assert services.notice_values(notice)["local"] == "Teleconsulta"


def test_whatsapp_phone_and_error_codes(subtests):
    assert phone_e164("(61) 99999-0000") == "5561999990000"
    assert phone_e164("+55 61 99999-0000") == "5561999990000"
    for status, body, code in (
        (429, {}, "rate_limited"),
        (400, {"error": {"code": 131026}}, "invalid_recipient"),
        (400, {"error": {"code": 131047}}, "outside_window"),
        (400, {"error": {"code": 132001}}, "template_rejected"),
        (401, {"error": {"code": 190}}, "not_connected"),
        (500, "not json", "provider_error"),
    ):
        with subtests.test(code=code):
            assert error_code(status, body) == code


# ---------------------------------------------------------------- the queue and the send


def test_a_booked_appointment_gets_its_reminder_at_the_rule_time(ready, whatsapp):
    """Integration (#88): event -> queue -> double, with only when, where and with whom."""
    patient = ready.patient()
    booked = ready.book(patient)
    (message,) = ready.messages(patient)
    assert (message.status, message.channel, message.kind) == ("queued", "whatsapp", "med_messages.reminder")
    assert message.send_at == booked.starts_at - timedelta(hours=48)
    ready.at(message.send_at - timedelta(hours=1))
    assert whatsapp.sent == []
    ready.at(message.send_at + timedelta(seconds=30))
    (sent,) = whatsapp.sent
    local = booked.starts_at.astimezone(SP)
    assert (sent.to, sent.template, sent.message_id) == (PHONE, "medvita_lembrete_consulta", message.sysid)
    assert sent.variables == (local.strftime("%d/%m/%Y"), local.strftime("%H:%M"), "Dra. Ana", sent.variables[3])
    assert "Consulta" not in sent.text.replace("consulta", "")
    (after,) = ready.messages(patient)
    assert (after.status, after.sent_at is not None) == ("sent", True)
    ready.at(message.send_at + timedelta(hours=2))
    assert len(whatsapp.sent) == 1


def test_no_message_carries_the_kind_of_appointment(ready, whatsapp):
    """Acceptance (#88): a discreet kind ("Psiquiatria") never goes, in the text nor in a variable."""
    patient = ready.patient()
    ready.book(patient, kind=ready.discreet)
    (message,) = ready.messages(patient)
    ready.at(message.send_at + timedelta(seconds=30))
    (sent,) = whatsapp.sent
    assert all("Psiquiatria" not in value for value in (sent.text, sent.subject, *sent.variables))


def test_a_rescheduled_appointment_never_gets_the_old_reminder(ready, whatsapp):
    """Acceptance (#88): the reminder of the old time is cancelled and the new time gets its own."""
    patient = ready.patient()
    booked = ready.book(patient)
    (old,) = ready.messages(patient)
    new_start = booked.starts_at + timedelta(days=7)
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().reschedule(
            actor=actor, appointment_id=booked.sysid, starts_at=new_start, expected_revision=booked.revision
        )
    run_pending_jobs()
    rows = {row.sysid: row for row in ready.messages(patient)}
    assert (rows[old.sysid].status, rows[old.sysid].reason) == ("cancelled", "rescheduled")
    (new,) = [row for row in rows.values() if row.sysid != old.sysid]
    assert (new.status, new.send_at) == ("queued", new_start - timedelta(hours=48))
    ready.at(old.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    ready.at(new.send_at + timedelta(seconds=30))
    assert [message.message_id for message in whatsapp.sent] == [new.sysid]


def test_a_cancelled_appointment_gets_no_reminder(ready, whatsapp):
    patient = ready.patient()
    booked = ready.book(patient)
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=booked.revision
        )
    run_pending_jobs()
    (message,) = ready.messages(patient)
    assert (message.status, message.reason) == ("cancelled", "appointment_cancelled")
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []


def test_without_consent_no_reminder_is_queued(ready, whatsapp):
    patient = ready.patient(consent=False)
    ready.book(patient)
    (message,) = ready.messages(patient)
    assert (message.status, message.reason, message.send_at is not None) == ("blocked", "no_consent", True)
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []


def test_a_consent_revoked_after_the_queue_holds_at_the_send(ready, whatsapp):
    patient = ready.patient()
    ready.book(patient)
    (message,) = ready.messages(patient)
    with ready.clinic.as_user(ready.side.reception) as actor:
        (consent,) = PatientService().consents(actor=actor, patient_id=patient.sysid)
        PatientService().revoke_consent(actor=actor, consent_id=consent.sysid, expected_revision=consent.revision)
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    (after,) = ready.messages(patient)
    assert (after.status, after.reason) == ("blocked", "no_consent")


def test_a_rule_turned_off_cancels_its_queued_reminders(ready, whatsapp):
    patient = ready.patient()
    ready.book(patient)
    (message,) = ready.messages(patient)
    with ready.clinic.as_user(ready.side.admin) as admin:
        MessagesService().set_reminder_rule(
            actor=admin,
            rule_id=ready.rule.sysid,
            is_active=False,
            template_id=ready.rule.template_id,
            expected_revision=ready.rule.revision,
        )
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    assert ready.messages(patient)[0].reason == "rule_inactive"


def test_the_phone_channel_has_no_automatic_send(ready):
    patient = ready.patient(contact_preference="phone")
    ready.book(patient)
    (message,) = ready.messages(patient)
    assert (message.status, message.reason) == ("blocked", "channel_unavailable")


def test_a_transient_error_tries_again_and_a_final_one_fails(ready, whatsapp):
    patient = ready.patient()
    ready.book(patient)
    (message,) = ready.messages(patient)
    whatsapp.results.extend([SendResult(error="rate_limited"), SendResult(error="invalid_recipient")])
    first = message.send_at + timedelta(seconds=30)
    ready.at(first)
    assert ready.messages(patient)[0].status == "queued"
    ready.at(first + services.retry_delay(1) + timedelta(seconds=1))
    assert len(whatsapp.sent) == 2
    (after,) = ready.messages(patient)
    assert (after.status, after.reason) == ("failed", "invalid_recipient")


def test_the_reminder_by_email_goes_through_the_core_mail(ready):
    patient = ready.patient(contact_preference="email")
    ready.book(patient)
    (message,) = ready.messages(patient)
    assert message.channel == "email"
    ready.at(message.send_at + timedelta(seconds=30))
    ready.at(message.send_at + timedelta(minutes=1))
    (sent,) = mail.outbox
    assert sent.to == [EMAIL] and "Dra. Ana" in sent.body
    assert sent.subject == "Consultório Central: Lembrete da consulta"
    assert ready.messages(patient)[0].status == "sent"


def test_the_same_event_twice_plans_one_reminder(ready):
    from ..reminders import plan

    patient = ready.patient()
    booked = ready.book(patient)
    with ready.clinic.as_system():
        assert plan(booked.sysid) == 0
    assert len(ready.messages(patient)) == 1


# ---------------------------------------------------------------- WhatsApp backend


def test_the_whatsapp_backend_sends_the_template_to_meta(ready, settings):
    from cryptography.fernet import Fernet

    from skeleton.testing.outbound import outbound_double

    from ..backends.whatsapp import WhatsAppCloudBackend

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    with ready.clinic.as_user(ready.side.admin) as admin:
        center = MessagesService().center(actor=admin)
        MessagesService().connect_whatsapp(
            actor=admin,
            phone_number_id="1234567890",
            business_account_id="987654321",
            expected_revision=center.revision,
        )
    message = OutgoingMessage(
        message_id=ready.rule.sysid,
        channel="whatsapp",
        to=PHONE,
        template="medvita_lembrete_consulta",
        variables=("10/08/2027", "08:00"),
        text="",
        subject="",
    )
    with ready.clinic.as_system(), outbound_double() as outbound:
        assert WhatsAppCloudBackend().send(message=message).error == "not_connected"
    ready.clinic.write_app_secret("med_messages", "whatsapp_token", "token-de-teste")
    url = "https://graph.facebook.com/v23.0/1234567890/messages"
    with ready.clinic.as_system(), outbound_double() as outbound:
        outbound.respond("POST", url, status=200, json={"messages": [{"id": "wamid.1"}]})
        result = WhatsAppCloudBackend().send(message=message)
        outbound.respond("POST", url, status=400, json={"error": {"code": 131026, "message": PHONE}})
        refused = WhatsAppCloudBackend().send(message=message)
    assert (result.provider_id, refused.error) == ("wamid.1", "invalid_recipient")
    sent = outbound.requests[0]
    assert sent.headers["Authorization"] == "Bearer token-de-teste"
    body = sent.json()
    assert (body["to"], body["template"]["name"]) == ("5561999990000", "medvita_lembrete_consulta")
    assert [item["text"] for item in body["template"]["components"][0]["parameters"]] == ["10/08/2027", "08:00"]
    assert PHONE not in repr(refused)


# ---------------------------------------------------------------- rules, templates and pages


def test_a_template_with_a_placeholder_outside_the_list_is_refused(ready, subtests):
    """Acceptance (#88)."""
    with ready.clinic.as_user(ready.side.admin) as admin:
        for body in ("Consulta de {tipo} em {data}", "Olá {paciente}", "Em {data"):
            with subtests.test(body=body), pytest.raises(InvalidInput) as error:
                MessagesService().create_template(
                    actor=admin,
                    kind="med_messages.reminder",
                    name="Outro",
                    body=body,
                    whatsapp_template="medvita_outro",
                    idempotency_key="other",
                )
            assert set(error.value.errors) == {"body"}
        created = MessagesService().create_template(
            actor=admin,
            kind="med_messages.reminder",
            name="Curto",
            body="{data}, {hora}: {profissional}.",
            whatsapp_template="medvita_curto",
            idempotency_key="short",
        )
        with pytest.raises(Conflict) as twice:
            MessagesService().create_template(
                actor=admin,
                kind="med_messages.reminder",
                name="Curto",
                body="{data}",
                whatsapp_template="medvita_curto",
                idempotency_key="short-again",
            )
        assert twice.value.code == "template_exists"
        with pytest.raises(InvalidInput):
            MessagesService().update_template(
                actor=admin,
                template_id=created.sysid,
                name="Curto",
                body="{diagnostico}",
                whatsapp_template="medvita_curto",
                expected_revision=created.revision,
            )


def test_rules_refuse_bad_hours_a_repeated_time_and_a_person_who_only_reads(ready, subtests):
    with ready.clinic.as_user(ready.side.admin) as admin:
        template_id = ready.rule.template_id
        for hours in (0, 169, "3"):
            with subtests.test(hours=hours), pytest.raises(InvalidInput):
                MessagesService().add_reminder_rule(
                    actor=admin,
                    schedule_id=ready.schedule.sysid,
                    hours_before=hours,
                    template_id=template_id,
                    idempotency_key=f"h{hours}",
                )
        with pytest.raises(Conflict) as twice:
            MessagesService().add_reminder_rule(
                actor=admin,
                schedule_id=ready.schedule.sysid,
                hours_before=48,
                template_id=template_id,
                idempotency_key="48h-again",
            )
        assert twice.value.code == "rule_exists"
    from skeleton.service_api import Forbidden

    with ready.clinic.as_user(ready.side.reception) as actor, pytest.raises(Forbidden):
        MessagesService().add_reminder_rule(
            actor=actor,
            schedule_id=ready.schedule.sysid,
            hours_before=3,
            template_id=template_id,
            idempotency_key="3h",
        )


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def test_the_settings_page_adds_a_rule_and_refuses_a_bad_template(ready):
    org = ready.clinic.org_a.pk
    admin = client_for(ready.side.admin)
    page = admin.get(reverse("med_messages:settings", args=(org,)))
    assert page.status_code == 200
    html = page.content.decode()
    assert "Agenda da Dra. Ana" in html and "Lembrete padrão" in html
    created = admin.post(
        reverse("med_messages:settings_rule_add", args=(org,)),
        {"schedule": str(ready.schedule.sysid), "hours_before": "3", "template": str(ready.rule.template_id)},
    )
    assert created.status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        assert sorted(row.hours_before for row in MessagesService().reminder_rules(actor=actor)) == [3, 48]
    refused = admin.post(
        reverse("med_messages:settings_template_new", args=(org,)),
        {
            "kind": "med_messages.reminder",
            "name": "Ruim",
            "body": "Consulta de {tipo}",
            "whatsapp_template": "medvita_ruim",
        },
    )
    assert refused.status_code == 400 and "Use só os marcadores" in refused.content.decode()
    assert client_for(ready.side.reception).get(reverse("med_messages:settings", args=(org,))).status_code in (403, 404)
