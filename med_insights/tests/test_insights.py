"""The management indicators (#24): the agenda from the schedule's events, the money from the finance's reports, the goals."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from .. import integration
from ..models import AppointmentFact
from ..service_api import InsightsService
from . import scenario

insights = scenario.insights


def week(found):
    day = scenario.next_monday()
    return {"start": day, "end": day + timedelta(days=6)}


def agenda(found, user=None, **filters):
    with found.clinic.as_user(user or found.side.admin) as actor:
        return InsightsService().agenda(actor=actor, **(week(found) | filters))


def test_the_schedules_events_make_the_agenda_indicators(insights):
    """Acceptance (#26): the numbers add up to the appointments of the period."""
    done = insights.done(insights.book("ana"))
    insights.missed(insights.book("ana"))
    insights.cancel(insights.book("ana"), "patient")
    insights.cancel(insights.book("ana"), "clinic")
    insights.book("ana")
    report = agenda(insights)
    ana = next(row for row in report.rows if row.schedule_id == insights.schedules["ana"].sysid)
    assert (ana.appointments, ana.completed, ana.no_show, ana.cancelled) == (3, 1, 1, 2)
    assert ana.no_show_rate == Decimal("50.0")
    assert sorted((item.code, item.count) for item in ana.cancellations) == [("clinic", 1), ("patient", 1)]
    assert ana.lead_days is not None and ana.lead_days > 0
    assert ana.professional_name == "Dr. Ana" and ana.open_minutes == 600
    assert ana.planned_minutes > 0 and ana.occupancy == Decimal(ana.planned_minutes * 100 / 600).quantize(
        Decimal("0.1")
    )
    assert report.total.appointments == 3 and report.total.no_show_rate == Decimal("50.0")
    with insights.clinic.as_system():
        fact = AppointmentFact.objects.get(appointment_id=done.sysid)
    assert fact.status == "completed" and fact.booked_at is not None and not hasattr(fact, "patient_id")


def test_the_total_adds_up_the_schedules_and_no_schedule_costs_a_query(insights):
    """#232: every schedule comes from the same two reads, and the total is their sum."""
    insights.done(insights.book("ana"))
    insights.cancel(insights.book("ana"), "patient")
    one = _fact_reads(insights)
    insights.done(insights.book("bruno"))
    insights.cancel(insights.book("bruno"), "patient")
    insights.cancel(insights.book("bruno"), "clinic")
    assert _fact_reads(insights) == one == 2
    report = agenda(insights)
    total = report.total
    assert total.appointments == sum(row.appointments for row in report.rows) == 2
    assert [(item.code, item.count) for item in total.cancellations] == [("patient", 2), ("clinic", 1)]
    leads = [row.lead_days for row in report.rows if row.lead_days is not None]
    assert min(leads) <= total.lead_days <= max(leads)


def _fact_reads(found):
    with CaptureQueriesContext(connection) as captured:
        agenda(found)
    return sum('FROM "med_insights_appointmentfact"' in query["sql"] for query in captured.captured_queries)


def test_a_repeated_or_late_event_changes_nothing(insights):
    """Negative (#26): an event of an older revision of the appointment does not move the fact back."""
    booked = insights.book("ana")
    done = insights.done(booked)
    with insights.clinic.as_system():
        fact = AppointmentFact.objects.get(appointment_id=booked.sysid)
        late = _envelope(fact, "med_scheduling.appointment_booked", "scheduled", booked.revision)
        integration.on_appointment_event(late)
        integration.on_appointment_event(
            _envelope(fact, "med_scheduling.appointment_booked", "scheduled", done.revision)
        )
        fact.refresh_from_db()
    assert fact.status == "completed"
    assert agenda(insights).total.completed == 1


def _envelope(fact, event_type, status, revision):
    """The fields of the core's envelope the consumer reads, as the worker hands them."""
    from types import MappingProxyType, SimpleNamespace
    from uuid import uuid4

    from django.utils import timezone

    data = {
        "schedule": str(fact.schedule_id),
        "starts_at": fact.starts_at.isoformat(),
        "ends_at": fact.ends_at.isoformat(),
        "status": status,
        "mode": "booked",
    }
    return SimpleNamespace(
        event_id=uuid4(),
        event_type=event_type,
        version=1,
        organization_id=fact.organization_id,
        table_key="med_scheduling.appointment",
        record_sysid=fact.appointment_id,
        record_revision=revision,
        actor_id=None,
        occurred_at=timezone.now(),
        data=MappingProxyType(data),
    )


def test_only_the_schedules_the_actor_reads(insights, subtests):
    """Acceptance (#29): the finance group reads Ana's schedule only; Bruno's is not counted nor reachable."""
    insights.done(insights.book("bruno"))
    insights.done(insights.book("ana"))
    finance = insights.side.finance
    with subtests.test("the finance group sees Ana's schedule only"):
        report = agenda(insights, finance)
        assert [row.schedule_name for row in report.rows] == ["Agenda ana"] and report.total.completed == 1
    with subtests.test("the administration sees both"):
        assert agenda(insights).total.completed == 2
    with subtests.test("a schedule or professional the actor does not read is NotFound"):
        for filters in (
            {"schedule_id": insights.schedules["bruno"].sysid},
            {"professional_id": insights.professionals["bruno"].sysid},
        ):
            with pytest.raises(NotFound):
                agenda(insights, finance, **filters)
    with subtests.test("filtered by professional"):
        (row,) = agenda(insights, professional_id=insights.professionals["bruno"].sysid).rows
        assert row.schedule_name == "Agenda bruno" and row.completed == 1
    with subtests.test("who does not read the board"):
        with insights.clinic.as_user(insights.side.doctor) as actor, pytest.raises(NotFound):
            InsightsService().agenda(actor=actor, **week(insights))
    with subtests.test("another organization"):
        with insights.clinic.as_user(insights.clinic.b.admin, insights.clinic.org_b) as actor:
            with pytest.raises(NotFound):
                InsightsService().board(actor=actor)


def test_the_money_indicators_match_the_finance(insights):
    """Acceptance (#27): billed, received by method and by professional, the reversal out, the overdue."""
    from applications.med_finance.service_api import FinanceService
    from applications.med_patients.service_api import clinic_today

    first = insights.pay(insights.book("ana"), 30000, method="pix")
    insights.pay(insights.book("bruno"), 20000, method="cash")
    reversed_payment = insights.pay(insights.book("ana"), 10000, method="credit_card")
    finance = FinanceService()
    with insights.clinic.as_user(insights.side.reception) as actor:
        current = next(
            item
            for item in finance.payments(actor=actor, charge_id=reversed_payment.charge_id)
            if item.sysid == reversed_payment.sysid
        )
        finance.reverse_payment(
            actor=actor, payment_id=reversed_payment.sysid, reason="Erro", expected_revision=current.revision
        )
    with insights.clinic.as_user(insights.side.finance) as actor:
        today = clinic_today(actor=actor)
    insights.owed(5000, today - timedelta(days=3))
    with insights.clinic.as_user(insights.side.finance) as actor:
        money = InsightsService().finance(actor=actor, start=today, end=today)
        expected = finance.receipts_report(actor=actor, start=today, end=today)
    assert money.received == expected.net == 50000 and money.reversed == 10000
    assert {row.key: row.amount for row in money.by_method if row.amount} == {"pix": 30000, "cash": 20000}
    assert {row.key: row.label for row in money.by_method}["pix"] == "Pix"
    assert money.charged == expected.charged and money.charges_issued == expected.charges_issued == 4
    assert money.average_ticket == expected.charged // 4
    assert money.overdue == 5000 and money.overdue_count == 1
    assert first.amount == 30000
    with insights.clinic.as_user(insights.side.finance) as actor:
        only = InsightsService().finance(
            actor=actor, start=today, end=today, professional_id=insights.professionals["ana"].sysid
        )
    assert [(row.key, row.amount) for row in only.by_professional] == [
        (str(insights.professionals["ana"].sysid), 30000)
    ]


def test_who_does_not_read_the_finance_has_no_money(insights):
    manager = insights.clinic.add_member(insights.side, "gestor@a.example.test", "clinic_admins")
    with insights.clinic.as_user(manager) as actor:
        assert InsightsService().board(actor=actor).writable
        with pytest.raises(NotFound):
            InsightsService().finance(actor=actor, start=scenario.next_monday(), end=scenario.next_monday())


def test_the_goals_follow_the_indicators(insights):
    """Acceptance (#30): revenue by what the professional received, appointments by those done."""
    insights.pay(insights.book("ana"), 15000)
    insights.done(insights.book("bruno"))
    month = scenario.next_monday().replace(day=1)
    service = InsightsService()
    with insights.clinic.as_user(insights.side.admin) as admin:
        from applications.med_patients.service_api import clinic_today

        today = clinic_today(actor=admin)
        service.add_goal(
            actor=admin,
            professional_id=insights.professionals["ana"].sysid,
            month=today,
            metric="revenue",
            target=20000,
            idempotency_key="goal-ana",
        )
        again = service.add_goal(
            actor=admin,
            professional_id=insights.professionals["ana"].sysid,
            month=today,
            metric="revenue",
            target=20000,
            idempotency_key="goal-ana",
        )
        with pytest.raises(Conflict) as twice:
            service.add_goal(
                actor=admin,
                professional_id=insights.professionals["ana"].sysid,
                month=today,
                metric="revenue",
                target=1,
                idempotency_key="goal-ana-2",
            )
        assert twice.value.code == "duplicate_goal"
        bruno = service.add_goal(
            actor=admin,
            professional_id=insights.professionals["bruno"].sysid,
            month=month,
            metric="appointments",
            target=2,
            idempotency_key="goal-bruno",
        )
    with insights.clinic.as_user(insights.side.finance) as actor:
        (ana,) = [item for item in service.goals(actor=actor, month=today) if item.metric == "revenue"]
    assert ana.sysid == again.sysid and (ana.achieved, ana.percent) == (15000, Decimal("75.0"))
    assert ana.professional_name == "Dr. Ana"
    with insights.clinic.as_user(insights.side.admin) as admin:
        (row,) = [item for item in service.goals(actor=admin, month=month) if item.metric == "appointments"]
        assert (row.achieved, row.percent) == (1, Decimal("50.0"))
        changed = service.set_goal(
            actor=admin, goal_id=bruno.sysid, target=1, is_active=False, expected_revision=bruno.revision
        )
        assert changed.percent == Decimal("100.0") and not changed.is_active
        with pytest.raises(Conflict):
            service.set_goal(
                actor=admin, goal_id=bruno.sysid, target=1, is_active=True, expected_revision=bruno.revision
            )
    with insights.clinic.as_user(insights.side.finance) as actor:
        with pytest.raises(Forbidden):
            service.add_goal(
                actor=actor,
                professional_id=insights.professionals["ana"].sysid,
                month=today,
                metric="appointments",
                target=3,
                idempotency_key="goal-finance",
            )


def test_the_history_comes_from_the_schedule(clinic):
    """Integration (#25): what happened before the setup is imported once, without booking time nor reason."""
    found = scenario.build(clinic)
    before = found.book("ana")
    found.done(before)
    found.cancel(found.book("ana"))
    found.setup()
    assert agenda(found).total.completed == 0
    with found.clinic.as_user(found.side.admin) as admin:
        span = week(found)
        assert InsightsService().import_history(actor=admin, **span) == 2
        assert InsightsService().import_history(actor=admin, **span) == 0
    report = agenda(found)
    assert (report.total.completed, report.total.cancelled, report.total.lead_days) == (1, 1, None)
    with found.clinic.as_user(found.side.finance) as actor, pytest.raises(Forbidden):
        InsightsService().import_history(actor=actor, **week(found))


def test_a_written_off_amount_is_neither_received_nor_overdue(insights, monkeypatch):
    """#232: what the clinic gave up on leaves the overdue and never enters the received of the month."""
    from applications.med_finance.service_api import FinanceService

    today = scenario.today()
    charge = insights.owed(5000, today - timedelta(days=3))
    insights.pay(insights.book("ana"), 25000)
    service = InsightsService()
    with insights.clinic.as_user(insights.side.finance) as actor:
        assert service.finance(actor=actor, start=today, end=today).overdue == 5000
    with insights.clinic.as_user(insights.side.reception) as actor:
        FinanceService().write_off_charge(
            actor=actor,
            charge_id=charge.sysid,
            reason="Não vai pagar",
            expected_revision=charge.revision,
            idempotency_key="off",
        )
    with insights.clinic.as_user(insights.side.finance) as actor:
        found = service.finance(actor=actor, start=today, end=today)
        assert (found.overdue, found.received) == (0, 25000)
        months = service.received_by_month(actor=actor, until=today, months=3)
        assert [row.amount for row in months] == [0, 0, 25000] and months[-1].month == today.replace(day=1)
        # Past the lines one report lists, the months are read one by one and say the same.
        monkeypatch.setattr("applications.med_finance.service_api.REPORT_MAX_LINES", 0)
        assert service.received_by_month(actor=actor, until=today, months=3) == months
        with pytest.raises(InvalidInput):
            service.received_by_month(actor=actor, until=today, months=13)
    with insights.clinic.as_user(insights.side.doctor) as actor, pytest.raises(NotFound):
        service.received_by_month(actor=actor, until=today)
