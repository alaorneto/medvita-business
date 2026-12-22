"""The dunning scale (#130): overdue charges get their payment link by WhatsApp, through Mensagens.

The scale runs as who set it, reads the overdue charges, asks a link for each (Mercado Pago is the
core's ``outbound_double``) and sends it with the step's template; a payment between two steps
stops the scale for that charge. The clock moves by patching ``django.utils.timezone.now``.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_messages import backends
from applications.med_messages.service_api import MessagesService
from applications.med_messages.tests.scenario import FakeBackend
from applications.med_online_payments.service_api import OnlinePaymentsService
from applications.med_online_payments.tests import scenario
from applications.med_online_payments.tests.scenario import PAGE, PREFERENCES, mp_payment
from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.service_api import Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

PURPOSE = "med_patients.contact"


@pytest.fixture
def scale(clinic, settings):
    ready = scenario.build(clinic)
    ready.connect(settings)
    clinic.activate("med_messages")
    side = clinic.a
    with clinic.as_user(side.admin) as admin:
        MessagesService().setup(actor=admin, reader_group_ids=(side.groups["reception"],), idempotency_key="center")
    # The clinic's day, which the scale follows: in UTC it is already the next one in the evening.
    today = timezone.localdate(timezone=ZoneInfo("America/Sao_Paulo"))
    with clinic.as_user(side.reception) as actor:
        patient = PatientService().create(
            actor=actor,
            data=PatientInput(full_name="José Devedor", phone="(11) 91234-5678", contact_preference="whatsapp"),
        )
        PatientService().grant_consent(
            actor=actor, patient_id=patient.sysid, purpose=PURPOSE, collected_via="paper", idempotency_key="consent"
        )
        charges = {}
        for name, days in (("late", 8), ("recent", 1), ("other", 1), ("cancelled", 3)):
            charges[name] = (
                FinanceService()
                .create_charge(
                    actor=actor,
                    patient_id=patient.sysid,
                    items=(ChargeItemInput(description="Consulta", unit_amount=10000),),
                    due_date=today - timedelta(days=days),
                    idempotency_key=name,
                )
                .charge
            )
        FinanceService().cancel_charge(
            actor=actor,
            charge_id=charges["cancelled"].sysid,
            reason="Lançada por engano",
            expected_revision=charges["cancelled"].revision,
        )
    with backends.override("whatsapp", FakeBackend()) as whatsapp:
        yield ready, charges, whatsapp


def run(answers: int) -> list:
    with outbound_double() as outbound:
        for number in range(answers):
            outbound.respond("POST", PREFERENCES, status=201, json={"id": f"pref-{number}", "init_point": PAGE})
        run_pending_jobs()
    return outbound.requests


def links(ready, charge) -> tuple:
    with ready.clinic.as_user(ready.side.reception) as actor:
        return OnlinePaymentsService().links_for_charge(actor=actor, charge_id=charge.sysid)


def test_the_scale_sends_the_link_of_each_overdue_charge_and_a_payment_stops_it(scale, monkeypatch):
    ready, charges, whatsapp = scale
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        account = service.configure_dunning(
            actor=actor, days=(1, 7), expected_revision=service.account(actor=actor).revision
        )
    assert account.dunning_days == (1, 7)
    assert len(run(answers=3)) == 3  # A link for each overdue charge; none for the cancelled or the one due today.
    templates = sorted(message.template for message in whatsapp.sent)
    assert templates == [
        "med_online_payments_dunning_1",
        "med_online_payments_dunning_1",
        "med_online_payments_dunning_2",
    ]
    assert all(message.variables == (PAGE,) for message in whatsapp.sent)
    assert not links(ready, charges["cancelled"]) and not links(ready, ready.charge)

    # The finance lists the steps already sent, by the channel of each message (#231).
    asked = tuple(charge.sysid for charge in charges.values())
    with ready.clinic.as_user(ready.side.reception) as actor:
        sent = service.dunning_sent(actor=actor, charge_ids=asked)
        assert {(item.charge_id, item.step) for item in sent} == {
            (charges["late"].sysid, 2),
            (charges["recent"].sysid, 1),
            (charges["other"].sysid, 1),
        }
        assert {item.channel for item in sent} == {"whatsapp"}
        assert service.dunning_sent(actor=actor, charge_ids=(uuid4(),)) == ()
        with pytest.raises(InvalidInput):
            service.dunning_sent(actor=actor, charge_ids=tuple(uuid4() for _ in range(51)))
        if hasattr(FinanceService, "charge_notices"):  # medvita-core#465
            notices = FinanceService().charge_notices(actor=actor, charge_ids=asked)
            assert {(item.kind, item.label) for item in notices} == {
                ("external", "Aviso automático 1"),
                ("external", "Aviso automático 2"),
            }
    with ready.clinic.as_user(ready.side.doctor) as actor, pytest.raises(NotFound):
        service.dunning_sent(actor=actor, charge_ids=asked)
    with (
        ready.clinic.as_user(ready.clinic.b.reception, ready.clinic.org_b) as actor,
        pytest.raises((NotFound, Forbidden, Unavailable)),
    ):
        service.dunning_sent(actor=actor, charge_ids=asked)

    # The recent charge is paid by its link before its second step.
    (link,) = links(ready, charges["recent"])
    ready.notify("777", answers=((200, mp_payment(link, "777", transaction_amount=100.0)),))
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert FinanceService().charge(actor=actor, charge_id=charges["recent"].sysid).charge.status == "paid"

    real = timezone.now
    monkeypatch.setattr(timezone, "now", lambda: real() + timedelta(days=7))
    whatsapp.sent.clear()
    # The other one's link expired: a new one for its second step; the charge due on the first day
    # reached the second step too (its patient has no phone, so Mensagens blocks the message).
    assert len(run(answers=2)) == 2
    # The late one had its last step and the recent one was paid: only the other one gets the second step.
    assert [message.template for message in whatsapp.sent] == ["med_online_payments_dunning_2"]
    # The message Mensagens blocked did not reach the patient: the finance does not say it was sent.
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert service.dunning_sent(actor=actor, charge_ids=(ready.charge.sysid,)) == ()


def test_a_step_waits_for_the_link_and_a_refused_link_skips_it(scale):
    ready, charges, whatsapp = scale
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        service.configure_dunning(actor=actor, days=(5,), expected_revision=service.account(actor=actor).revision)
    with outbound_double() as outbound:
        outbound.respond("POST", PREFERENCES, status=400, json={"message": "invalid"})
        run_pending_jobs()
    assert len(outbound.requests) == 1  # Only the late charge reached the step.
    assert whatsapp.sent == []
    (link,) = links(ready, charges["late"])
    assert link.status == "failed"


def test_a_balance_written_off_stops_the_step_that_waits_for_the_link(scale, monkeypatch):
    ready, charges, whatsapp = scale
    service = OnlinePaymentsService()
    late = charges["late"]
    with ready.clinic.as_user(ready.side.reception) as actor:
        service.configure_dunning(actor=actor, days=(5,), expected_revision=service.account(actor=actor).revision)
    with outbound_double() as outbound:
        outbound.respond("POST", PREFERENCES, status=503, json={"message": "unavailable"})
        run_pending_jobs()  # The provider is down: the step waits for the link's next try.
    assert whatsapp.sent == []
    with ready.clinic.as_user(ready.side.reception) as actor:
        FinanceService().write_off_charge(
            actor=actor,
            charge_id=late.sysid,
            amount=4_000,
            reason="Não será recebido",
            expected_revision=late.revision,
            idempotency_key="write-off",
        )
    real = timezone.now
    monkeypatch.setattr(timezone, "now", lambda: real() + timedelta(hours=2))
    run(answers=1)
    assert [link.status for link in links(ready, late)] == ["open"]
    assert whatsapp.sent == []
