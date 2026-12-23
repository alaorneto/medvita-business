"""The prepayment of the online booking (#49): booked in the portal, confirmed only once paid.

The Pagamento online lists the schedules that ask it. Its consumer of ``appointment_booked`` creates
the charge of the appointment by its origin and a payment link open until the deadline; the portal's
home shows the link (the slot ``med_portal.home_tasks``). Mercado Pago's confirmation registers the
payment and confirms the appointment for the patient; past the deadline, the appointment, the charge
and the link are cancelled. The provider is always the core's ``outbound_double``.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from applications.med_finance.service_api import FinanceService
from applications.med_online_payments.models import PaymentLink, Prepayment
from applications.med_online_payments.prepayments import deadline_job
from applications.med_online_payments.service_api import OnlinePaymentsService
from applications.med_online_payments.tests import scenario as payments
from applications.med_portal.tests.test_booking import booking  # noqa: F401 - the fixture
from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double


@pytest.fixture
def prepaid(booking, settings):  # noqa: F811 - the fixture imported above
    """The schedule of the booking asks the prepayment; the kind bills C1 (R$ 250,00) at the desk."""
    clinic, side = booking.clinic, booking.clinic.a
    groups = side.groups
    clinic.activate("med_online_payments", clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        FinanceService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            price_manager_group_ids=(groups["finance"],),
            idempotency_key="finance",
        )
        OnlinePaymentsService().setup(
            actor=admin, writer_group_ids=(groups["reception"], groups["finance"]), idempotency_key="account"
        )
        booking.kind = SchedulingService().update_appointment_type(
            actor=admin,
            type_id=booking.kind.sysid,
            changes=(("billing_code", "C1"),),
            expected_revision=booking.kind.revision,
        )
    with clinic.as_user(side.finance) as actor:
        FinanceService().add_price_item(
            actor=actor, code="C1", description="Consulta", amount=25000, idempotency_key="price"
        )
    with clinic.as_user(side.reception) as actor:
        service = OnlinePaymentsService()
        account = service.account(actor=actor)
        service.configure_prepayment(
            actor=actor, schedule_ids=(booking.schedule.sysid,), prepay_hours=24, expected_revision=account.revision
        )
    ready = payments.Ready(clinic, booking.ready.adult, None)
    ready.connect(settings)
    booking.payments = ready
    return booking


def book_and_link(prepaid):
    """The patient books in the portal; the consumer and the link's job run against the double."""
    client = prepaid.enter()
    booked = prepaid.book(client, prepaid.ready.adult, 8)
    assert booked.status_code == 302
    prepaid.after = booked.url
    with outbound_double() as outbound:
        outbound.respond("POST", payments.PREFERENCES, status=201, json={"id": "123-abc", "init_point": payments.PAGE})
        run_pending_jobs()
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        row = Prepayment.objects.select_related("link").get()
    return client, row


def test_the_booking_is_confirmed_only_once_paid(prepaid):
    client, row = book_and_link(prepaid)
    (appointment,) = prepaid.booked()
    assert (row.status, row.appointment_id, row.link.status, row.link.amount) == (
        "waiting",
        appointment.sysid,
        "open",
        25000,
    )
    assert appointment.status == "scheduled"
    # 24 hours to pay, never past the appointment (next Monday may be tomorrow).
    assert row.deadline <= appointment.starts_at and row.deadline <= row.created_at + timedelta(hours=24)
    assert row.deadline > timezone.now()
    home = client.get(prepaid.url()).content.decode()
    page = payments.PAGE.replace("&", "&amp;")
    assert "Falta pagar para confirmar" in home and "Pagar agora" in home and "R$ 250,00" in home
    # What to pay is on top, once, and the time is not moved while it waits for the payment.
    assert home.count(page) == 1 and "O que falta fazer" not in home
    assert "Cancelar" in home and "Remarcar" not in home
    # Right after the booking the page says the hour is reserved and until when to pay (#227).
    assert "Horário reservado. Pague até " in client.get(prepaid.after).content.decode()
    with prepaid.clinic.as_user(prepaid.clinic.a.reception) as actor:
        charge = FinanceService().charge(actor=actor, charge_id=row.charge_id).charge
    assert (charge.appointment_id, charge.origin_app, charge.total) == (appointment.sysid, "med_online_payments", 25000)
    payment = payments.mp_payment(row.link)
    response = prepaid.payments.notify("1234567890", answers=((200, payment),))
    assert response.status_code == 200
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        row.refresh_from_db()
    (appointment,) = prepaid.booked()
    assert (row.status, appointment.status) == ("paid", "confirmed")
    home = client.get(prepaid.url()).content.decode()
    assert "Falta pagar" not in home and "Sua próxima consulta" in home and "Remarcar" in home


def test_while_the_payment_page_is_made_the_home_says_so(prepaid):
    client = prepaid.enter()
    booked = prepaid.book(client, prepaid.ready.adult, 8)
    text = client.get(booked.url).content.decode()
    # The consumer did not run yet: the hour is reserved, never "confirmed".
    assert "Horário reservado:" in text and "Pagar agora" not in text
    with outbound_double() as outbound:
        outbound.respond("POST", payments.PREFERENCES, status=503, json={})
        run_pending_jobs()  # The provider is out: the job tries again later.
    text = client.get(booked.url).content.decode()
    assert "Falta pagar para confirmar" in text and "Estamos preparando a página do pagamento" in text
    assert "Pagar agora" not in text


def test_past_the_deadline_unpaid_the_appointment_and_the_charge_are_cancelled(prepaid):
    _client, row = book_and_link(prepaid)
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        deadline_job(prepayment_id=row.pk)  # Early (a retry): nothing changes.
        row.refresh_from_db()
        assert row.status == "waiting"
        Prepayment.objects.filter(pk=row.pk).update(deadline=timezone.now() - timedelta(minutes=1))
        deadline_job(prepayment_id=row.pk)
        row.refresh_from_db()
        link = PaymentLink.objects.get(pk=row.link_id)
    (appointment,) = prepaid.booked()
    assert (row.status, link.status, appointment.status) == ("expired", "cancelled", "cancelled")
    with prepaid.clinic.as_user(prepaid.clinic.a.reception) as actor:
        charge = FinanceService().charge(actor=actor, charge_id=row.charge_id).charge
    assert charge.status == "cancelled"
    run_pending_jobs()  # The agenda's cancellation reaches the consumer: the prepayment stays expired.
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        row.refresh_from_db()
    assert row.status == "expired"


def test_a_cancelled_booking_cancels_its_prepayment_and_other_schedules_ask_none(prepaid):
    client, row = book_and_link(prepaid)
    (appointment,) = prepaid.booked()
    with prepaid.clinic.as_user(prepaid.clinic.a.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=appointment.sysid, reason="patient", expected_revision=appointment.revision
        )
    run_pending_jobs()
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        row.refresh_from_db()
        link = PaymentLink.objects.get(pk=row.link_id)
    assert (row.status, link.status) == ("cancelled", "cancelled")
    with prepaid.clinic.as_user(prepaid.clinic.a.reception) as actor:
        service = OnlinePaymentsService()
        account = service.account(actor=actor)
        service.configure_prepayment(actor=actor, schedule_ids=(), prepay_hours=24, expected_revision=account.revision)
    assert prepaid.book(client, prepaid.ready.adult, 9).status_code == 302
    run_pending_jobs()
    with prepaid.clinic.as_system(prepaid.clinic.org_a):
        assert Prepayment.objects.count() == 1
