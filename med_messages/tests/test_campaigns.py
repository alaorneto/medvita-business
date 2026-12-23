"""The campaigns (#129): a ready-made segment, only who consented to marketing, unsubscribe in one tap.

The scenario is ``scenario.ready`` (one clinic, the WhatsApp double, the clock moved with ``ready.at``).
A campaign is scheduled for now (or later) and its job reads the segment from Medvita Core; each
message goes through the same send job as the reminders.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import urlsplit

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_patients.service_api import PatientService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, Forbidden, InvalidInput
from skeleton.service_api.billing import BillingService

from .. import services
from ..models import Campaign
from ..service_api import MessagesService
from . import scenario

ready = scenario.ready
whatsapp = scenario.whatsapp
CAMPAIGN = "med_messages.campaign"
MARKETING = "med_messages.marketing"


def today_sp() -> date:
    return timezone.now().astimezone(scenario.SP).date()


def birthday_today() -> date:
    day = today_sp()
    return date(1980, day.month, day.day)  # 1980 is a leap year: the 29th of February exists.


def marketing(ready, patient, *, grant: bool = True) -> None:
    if not grant:
        return
    with ready.clinic.as_user(ready.side.reception) as actor:
        PatientService().grant_consent(
            actor=actor,
            patient_id=patient.sysid,
            purpose=MARKETING,
            collected_via="paper",
            idempotency_key=f"marketing-{patient.sysid}",
        )


def campaign_template(ready):
    with ready.clinic.as_user(ready.side.admin) as admin:
        return next(row for row in MessagesService().templates(actor=admin) if row.kind == CAMPAIGN)


def schedule(ready, *, segment="birthday_day", months=None, send_at=None, key="c1"):
    template = campaign_template(ready)
    with ready.clinic.as_user(ready.side.admin) as admin:
        return MessagesService().schedule_campaign(
            actor=admin,
            name="Aniversariantes",
            segment=segment,
            inactive_months=months,
            template_id=template.sysid,
            send_at=send_at or timezone.now(),
            idempotency_key=key,
        )


def campaign_messages(ready, patient):
    return [row for row in ready.messages(patient) if row.kind == CAMPAIGN]


def recorded_meters():
    """A spy on the core's usage record: the meter of each consumption the app counts."""
    meters: list[str] = []
    original = BillingService.record_usage

    def spy(self, **values):
        meters.append(values["meter"])
        return original(self, **values)

    return meters, mock.patch.object(BillingService, "record_usage", spy)


def test_segment_rules(subtests):
    """Unit (#129): the arguments of Medvita Core's lists, on the send's day."""
    for segment, months, day, expected in (
        ("birthday_day", None, date(2027, 3, 10), {"month": 3, "day": 10, "year": 2027}),
        ("birthday_day", None, date(2027, 2, 28), {"month": 2, "day": 28, "year": 2027}),
        ("birthday_month", None, date(2027, 3, 10), {"month": 3, "year": 2027}),
        ("inactive", 6, date(2027, 3, 10), {"since": date(2026, 9, 10)}),
        ("inactive", 1, date(2027, 3, 31), {"since": date(2027, 2, 28)}),
        ("inactive", 12, date(2028, 2, 29), {"since": date(2027, 2, 28)}),
        ("inactive", 36, date(2027, 1, 15), {"since": date(2024, 1, 15)}),
    ):
        with subtests.test(segment=segment, months=months, day=day):
            assert services.segment_query(segment, months, day) == expected
    for segment, months in (("inactive", None), ("inactive", 0), ("inactive", 37), ("diagnosis", None)):
        with subtests.test(segment=segment, months=months), pytest.raises(ValueError):
            services.segment_query(segment, months, date(2027, 3, 10))


def test_template_rules_by_kind(subtests):
    """Unit (#129): a campaign has only {descadastro}, and must have it; no other kind has it."""
    for kind, fields, expected in (
        (CAMPAIGN, ("descadastro",), ""),
        (CAMPAIGN, (), "unsubscribe_missing"),
        (CAMPAIGN, ("descadastro", "data"), "campaign_fields"),
        (CAMPAIGN, ("descadastro", "link"), "campaign_fields"),
        ("med_messages.reminder", ("data", "descadastro"), "unsubscribe_outside"),
        ("med_messages.reminder", ("data", "link"), ""),
        ("med_messages.return", ("link",), "return_link"),
    ):
        with subtests.test(kind=kind, fields=fields):
            assert services.kind_error(kind, fields) == expected


def test_a_birthday_campaign_reaches_only_who_consented_and_counts_as_marketing(ready, whatsapp):
    """Integration (#129): birthday of the day -> the double, with the unsubscribe link; marketing meter counted."""
    consented = ready.patient(birth_date=birthday_today())
    marketing(ready, consented)
    contact_only = ready.patient(full_name="João Pereira", phone="61988880000", birth_date=birthday_today())
    other_day = ready.patient(full_name="Rita Souza", phone="61977770000", birth_date=date(1980, 1, 1))
    marketing(ready, other_day)
    if birthday_today().replace(year=2000) == date(2000, 1, 1):
        other_day = None  # Today is the 1st of January: Rita would be a birthday too.
    campaign = schedule(ready)
    assert campaign.status == "scheduled"
    meters, spying = recorded_meters()
    with spying:
        ready.at(timezone.now() + timedelta(minutes=1))
    (sent,) = whatsapp.sent
    assert sent.template == "medvita_campanha" and len(sent.variables) == 1
    assert sent.variables[0].startswith(scenario.PUBLIC_URL + "/l/") and sent.variables[0] in sent.text
    assert "Maria" not in sent.text  # The patient's name is never a placeholder.
    (message,) = campaign_messages(ready, consented)
    assert (message.status, message.purpose) == ("sent", MARKETING)
    (blocked,) = campaign_messages(ready, contact_only)
    assert (blocked.status, blocked.reason) == ("blocked", "no_consent")
    if other_day is not None:
        assert campaign_messages(ready, other_day) == []
    assert meters == ["med_messages.whatsapp_marketing"]  # Only the consented one, as marketing.
    with ready.clinic.as_user(ready.side.admin) as admin:
        (row,) = MessagesService().campaigns(actor=admin)
    assert row.status == "done" and dict(row.messages) == {"sent": 1, "blocked": 1}


def test_a_campaign_scheduled_outside_a_page_late_in_the_evening_takes_the_clinic_s_day(ready, whatsapp):
    """Integration (#179): at 22:00 in Brasília the active zone (UTC) is already on the next day.

    The campaign takes the clinic's zone from Medvita Core, so the birthdays of the day are the
    clinic's: whoever was born on 16 December, not on 17 December.
    """
    evening = datetime(2026, 12, 16, 22, 0, tzinfo=scenario.SP)
    today = ready.patient(birth_date=date(1980, 12, 16))
    marketing(ready, today)
    tomorrow = ready.patient(full_name="Rita Souza", phone="61977770000", birth_date=date(1980, 12, 17))
    marketing(ready, tomorrow)
    with timezone.override("UTC"), mock.patch("django.utils.timezone.now", return_value=evening):
        assert timezone.localdate(evening) == date(2026, 12, 17)
        campaign = schedule(ready)
    with ready.clinic.as_system():
        assert Campaign.objects.get(pk=campaign.sysid).timezone == "America/Sao_Paulo"
    with timezone.override("UTC"):
        ready.at(evening + timedelta(minutes=1))
    assert len(campaign_messages(ready, today)) == 1
    assert campaign_messages(ready, tomorrow) == []
    assert len(whatsapp.sent) == 1


def test_unsubscribe_in_one_tap_holds_at_once(ready, whatsapp):
    """Negative (#129): the link's button revokes the consent; a message still queued and the next campaign do not go."""
    patient = ready.patient(birth_date=birthday_today())
    marketing(ready, patient)
    schedule(ready, key="first")
    ready.at(timezone.now() + timedelta(minutes=1))
    (sent,) = whatsapp.sent
    path = urlsplit(sent.variables[0]).path
    client = Client()
    page = client.get(path)
    body = page.content.decode()
    assert page.status_code == 200 and "Não quero mais receber" in body and "Maria" not in body
    assert "Consultório Central" in body and "Falar com a clínica" not in body  # The clinic has no phone yet.
    with ready.clinic.as_user(ready.side.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin, changes=(("phone", "6133330000"),), expected_revision=practice.revision
        )
    assert "tel:6133330000" in client.get(path).content.decode()
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert PatientService().has_consent(actor=actor, patient_id=patient.sysid, purpose=MARKETING)
    done = client.post(path)
    assert done.status_code == 200 and "não vai mais receber divulgação" in done.content.decode()
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert not PatientService().has_consent(actor=actor, patient_id=patient.sysid, purpose=MARKETING)
        # The reminders' consent stays: the unsubscribe is from the campaigns only.
        assert PatientService().has_consent(actor=actor, patient_id=patient.sysid, purpose=scenario.PURPOSE)
    assert client.post(path).status_code == 404  # One use: the core's neutral page.
    assert campaign_messages(ready, patient)[0].answer == "unsubscribed"
    whatsapp.sent.clear()
    schedule(ready, key="second")
    ready.at(timezone.now() + timedelta(minutes=1))
    assert whatsapp.sent == []
    second = next(row for row in campaign_messages(ready, patient) if row.status != "sent")
    assert (second.status, second.reason) == ("blocked", "no_consent")


def test_a_consent_revoked_after_the_queue_stops_the_send(ready, whatsapp):
    """Negative (#129): the send reads the marketing consent again, so a revocation holds for what is queued."""
    patient = ready.patient(birth_date=birthday_today())
    marketing(ready, patient)
    schedule(ready)
    with mock.patch("applications.med_messages.campaigns._enqueue"):
        ready.at(timezone.now() + timedelta(minutes=1))  # The campaign runs; the send is held back.
    (queued,) = campaign_messages(ready, patient)
    assert queued.status == "queued"
    with ready.clinic.as_user(ready.side.reception) as actor:
        live = next(
            row
            for row in PatientService().consents(actor=actor, patient_id=patient.sysid)
            if row.purpose == MARKETING and row.status == "granted"
        )
        PatientService().revoke_consent(actor=actor, consent_id=live.sysid, expected_revision=live.revision)
    from ..reminders import send

    with ready.clinic.as_system():
        assert send(queued.sysid) == "blocked"
    assert whatsapp.sent == []
    (after,) = campaign_messages(ready, patient)
    assert (after.status, after.reason) == ("blocked", "no_consent")


def test_the_inactive_segment_reads_the_schedule(ready, whatsapp):
    """Integration (#129): a patient whose last appointment was over N months before the send receives it."""
    patient = ready.patient()
    marketing(ready, patient)
    booked = ready.book(patient)
    scheduling = SchedulingService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at - timedelta(minutes=10)):
            arrived = scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=20)):
            scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
    ready.at(booked.starts_at + timedelta(minutes=21))
    whatsapp.sent.clear()
    soon = booked.starts_at + timedelta(days=20)
    later = booked.starts_at + timedelta(days=70)
    schedule(ready, segment="inactive", months=2, send_at=soon, key="soon")
    schedule(ready, segment="inactive", months=2, send_at=later, key="later")
    ready.at(soon + timedelta(minutes=1))
    assert whatsapp.sent == []  # 20 days after the appointment: not inactive for 2 months.
    ready.at(later + timedelta(minutes=1))
    assert len(whatsapp.sent) == 1
    assert [row.status for row in campaign_messages(ready, patient)] == ["sent"]


def test_a_cancelled_campaign_sends_nothing(ready, whatsapp):
    patient = ready.patient(birth_date=birthday_today())
    marketing(ready, patient)
    campaign = schedule(ready, send_at=timezone.now() + timedelta(days=1))
    with ready.clinic.as_user(ready.side.admin) as admin:
        cancelled = MessagesService().cancel_campaign(
            actor=admin, campaign_id=campaign.sysid, expected_revision=campaign.revision
        )
        assert cancelled.status == "cancelled"
        with pytest.raises(Conflict) as closed:
            MessagesService().cancel_campaign(
                actor=admin, campaign_id=campaign.sysid, expected_revision=cancelled.revision
            )
        assert closed.value.code == "campaign_closed"
    ready.at(timezone.now() + timedelta(days=1, minutes=1))
    assert whatsapp.sent == [] and campaign_messages(ready, patient) == []


def test_campaign_input_and_templates_are_checked(ready, subtests):
    """Negative (#129): bad segment, months, template or time; a campaign template without {descadastro}."""
    template = campaign_template(ready)
    with ready.clinic.as_user(ready.side.admin) as admin:
        service = MessagesService()
        reminder = next(row for row in service.templates(actor=admin) if row.kind == "med_messages.reminder")
        for values, field in (
            ({"segment": "diagnosis"}, "segment"),
            ({"segment": "inactive", "inactive_months": 0}, "inactive_months"),
            ({"segment": "inactive", "inactive_months": None}, "inactive_months"),
            ({"template_id": reminder.sysid}, "template_id"),
            ({"send_at": timezone.now() - timedelta(hours=1)}, "send_at"),
            ({"send_at": timezone.now() + timedelta(days=400)}, "send_at"),
            ({"name": " "}, "name"),
        ):
            arguments = {
                "name": "Campanha",
                "segment": "birthday_month",
                "template_id": template.sysid,
                "send_at": timezone.now(),
                "idempotency_key": f"bad-{field}-{len(str(values))}",
                **values,
            }
            with subtests.test(field=field), pytest.raises(InvalidInput) as refused:
                service.schedule_campaign(actor=admin, **arguments)
            assert field in refused.value.errors
        for body in ("Feliz aniversário!", "Sua consulta é em {data}. Sair: {descadastro}"):
            with subtests.test(body=body), pytest.raises(InvalidInput):
                service.create_template(
                    actor=admin,
                    kind=CAMPAIGN,
                    name=f"Ruim {len(body)}",
                    body=body,
                    whatsapp_template="medvita_campanha",
                    idempotency_key=f"bad-template-{len(body)}",
                )
        with subtests.test("reminder with {descadastro}"), pytest.raises(InvalidInput):
            service.update_template(
                actor=admin,
                template_id=reminder.sysid,
                name=reminder.name,
                body="Consulta em {data}. Sair: {descadastro}",
                whatsapp_template=reminder.whatsapp_template,
                expected_revision=reminder.revision,
            )
        with subtests.test("queue refuses a campaign"), pytest.raises((InvalidInput, Forbidden)):
            service.queue(actor=None, patient_id=template.sysid, kind=CAMPAIGN, idempotency_key="nope")


def test_the_page_schedules_and_only_the_manager_sees_it(ready):
    org = ready.clinic.org_a.pk
    admin = Client()
    admin.force_login(ready.side.admin)
    page = admin.get(reverse("med_messages:campaigns", args=(org,)))
    assert page.status_code == 200 and "Nenhuma campanha ainda." in page.content.decode()
    tomorrow = today_sp() + timedelta(days=1)
    created = admin.post(
        reverse("med_messages:campaign_new", args=(org,)),
        {
            "request_key": "6f1c1a52-1e4b-4c7c-9f9e-2a1d3c4b5a69",
            "name": "Aniversariantes de amanhã",
            "segment": "birthday_day",
            "template": str(campaign_template(ready).sysid),
            "send_date": tomorrow.isoformat(),
            "send_time": "09:00",
        },
    )
    assert created.status_code == 302
    listed = admin.get(reverse("med_messages:campaigns", args=(org,))).content.decode()
    assert "Aniversariantes de amanhã" in listed and "Agendada" in listed
    missing = admin.post(
        reverse("med_messages:campaign_new", args=(org,)),
        {
            "request_key": "0b7f3e1c-8d2a-4f5e-9c1b-7a6d5e4f3c2b",
            "name": "Inativos",
            "segment": "inactive",
            "template": str(campaign_template(ready).sysid),
            "send_date": tomorrow.isoformat(),
            "send_time": "09:00",
        },
    )
    assert missing.status_code == 400 and "Informe quantos meses sem consulta." in missing.content.decode()
    # Cancelling says what it does first; a stale revision changes nothing.
    with ready.clinic.as_user(ready.side.admin) as actor:
        (campaign,) = MessagesService().campaigns(actor=actor)
    cancel = reverse("med_messages:campaign_cancel", args=(org, campaign.sysid))
    assert cancel in listed and "Cancelar envio" in listed
    question = admin.get(cancel).content.decode()
    assert "As mensagens que ainda não saíram não serão enviadas." in question
    stale = admin.post(cancel, {"expected_revision": campaign.revision + 1}, follow=True)
    assert "O registro mudou" in stale.content.decode() and "Agendada" in stale.content.decode()
    done = admin.post(cancel, {"expected_revision": campaign.revision}, follow=True).content.decode()
    assert "Campanha cancelada." in done and "Cancelar envio" not in done
    assert admin.get(cancel).status_code == 302  # Already closed.
    reception = Client()
    reception.force_login(ready.side.reception)
    for url in (
        reverse("med_messages:campaigns", args=(org,)),
        reverse("med_messages:campaign_new", args=(org,)),
        cancel,
    ):
        assert reception.get(url).status_code in (403, 404)
    with ready.clinic.as_user(ready.side.reception) as actor, pytest.raises((Forbidden,)):
        MessagesService().campaigns(actor=actor)
