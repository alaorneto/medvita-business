"""The return notice (#128): on the day of a return the physician asked for, the patient is told to book it.

The scenario is ``scenario.ready``: the appointment is checked in and completed with the clock at
its time, the return is asked for right after, and the clock moves to the day of the return.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from unittest import mock

from applications.med_scheduling.service_api import SchedulingService

from .. import returns
from . import scenario

ready = scenario.ready
whatsapp = scenario.whatsapp
RETURN = "med_messages.return"
CLINIC_PHONE = "6130001234"


def attended(ready, patient):
    """Book, check in and complete an appointment of ``patient``; the clinic has a phone."""
    scheduling = SchedulingService()
    with ready.clinic.as_user(ready.side.admin) as admin:
        practice = scheduling.practice(actor=admin)
        scheduling.update_practice(actor=admin, changes=(("phone", CLINIC_PHONE),), expected_revision=practice.revision)
    booked = ready.book(patient)
    with ready.clinic.as_user(ready.side.reception) as actor:
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at - timedelta(minutes=10)):
            arrived = scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=20)):
            scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
    return booked


def ask_return(ready, booked, days=30):
    """The physician asks for a return ``days`` after; the event reaches the app."""
    at = booked.starts_at + timedelta(minutes=30)
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        with mock.patch("django.utils.timezone.now", return_value=at):
            request = SchedulingService().request_return(
                actor=doctor,
                appointment_id=booked.sysid,
                days=days,
                note="Trazer os exames de sangue",
                idempotency_key=f"return-{booked.sysid}",
            )
    ready.at(at + timedelta(minutes=1))
    return request


def notices(ready, patient):
    return [row for row in ready.messages(patient) if row.kind == RETURN]


def test_the_notice_goes_at_nine_on_the_day_and_never_late(subtests):
    """Unit (#128): 9 o'clock of the target day in the clinic's zone; later that day, now; a past day, never."""
    zone = "America/Sao_Paulo"
    day = date(2027, 3, 10)
    nine = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)  # 09:00 in São Paulo.
    for now, expected in (
        (datetime(2027, 2, 1, 15, 0, tzinfo=UTC), nine),
        (datetime(2027, 3, 10, 18, 0, tzinfo=UTC), datetime(2027, 3, 10, 18, 0, tzinfo=UTC)),
        (datetime(2027, 3, 11, 2, 0, tzinfo=UTC), datetime(2027, 3, 11, 2, 0, tzinfo=UTC)),  # 23:00 of the 10th.
        (datetime(2027, 3, 11, 12, 0, tzinfo=UTC), None),
    ):
        with subtests.test(now=now):
            assert returns.notice_time(day, zone, now) == expected


def test_a_return_asked_for_is_told_on_its_day(ready, whatsapp):
    """Integration (#128): one notice on the target day, by the double, with the day, the professional and the phone."""
    patient = ready.patient()
    booked = attended(ready, patient)
    request = ask_return(ready, booked)
    (notice,) = notices(ready, patient)
    assert notice.status == "queued" and notice.subject_id == request.sysid
    target = request.target_date
    assert notice.send_at == datetime(target.year, target.month, target.day, 9, tzinfo=scenario.SP)
    with ready.clinic.as_system():
        assert returns.plan_return(request.sysid) is None  # The same request again plans nothing more.
    ready.at(notice.send_at + timedelta(seconds=30))
    (sent,) = [message for message in whatsapp.sent if message.template == "medvita_aviso_retorno"]
    assert notices(ready, patient)[0].status == "sent"
    assert sent.variables == ("Dra. Ana", target.strftime("%d/%m/%Y"), CLINIC_PHONE, sent.variables[3])
    assert "exames" not in " ".join(sent.variables) and "Consulta" not in " ".join(sent.variables)


def test_a_booked_return_gets_no_notice(ready, whatsapp):
    """Negative (#128): an appointment to come in the schedule, booked after the request, cancels the notice."""
    patient = ready.patient()
    booked = attended(ready, patient)
    request = ask_return(ready, booked)
    after = request.target_date + timedelta(days=1)
    ready.book(patient, day=after + timedelta(days=(7 - after.weekday()) % 7))  # A Monday: the schedule's day.
    (notice,) = notices(ready, patient)
    ready.at(notice.send_at + timedelta(seconds=30))
    (notice,) = notices(ready, patient)
    assert (notice.status, notice.reason) == ("cancelled", "already_booked")
    assert not [message for message in whatsapp.sent if message.template == "medvita_aviso_retorno"]


def test_no_consent_no_notice(ready, whatsapp):
    """Negative (#128): a patient without the contact consent of Medvita Core gets nothing."""
    patient = ready.patient(consent=False)
    booked = attended(ready, patient)
    ask_return(ready, booked)
    (notice,) = notices(ready, patient)
    assert (notice.status, notice.reason) == ("blocked", "no_consent")
    ready.at(notice.send_at + timedelta(seconds=30))
    assert not [message for message in whatsapp.sent if message.template == "medvita_aviso_retorno"]
