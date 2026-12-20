from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from skeleton.testing.jobs import run_pending_jobs

from ..service_api import IntakeService
from . import scenario

ready = scenario.ready


def link(ready):
    with ready.clinic.as_user(ready.a.side.admin) as actor:
        IntakeService().link_appointment_type(
            actor=actor,
            appointment_type_id=ready.a.kind.sysid,
            form_id=ready.a.form.sysid,
            days_before=20,
            idempotency_key="auto",
        )


def requests(ready, booked):
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        return IntakeService().appointment_requests(actor=actor, appointment_id=booked.sysid)


def test_daily_without_messages(ready):
    booked = ready.book(ready.patient())
    link(ready)
    outcomes = run_pending_jobs()
    assert len(requests(ready, booked)) == 1, outcomes
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=1)):
        run_pending_jobs()
    assert len(requests(ready, booked)) == 1


def test_due_uses_local_days():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from ..jobs import due

    now = datetime(2026, 12, 10, 2, 30, tzinfo=UTC)
    appointment = SimpleNamespace(status="scheduled", starts_at=datetime(2026, 12, 11, 4, tzinfo=UTC))
    assert not due(appointment, now, scenario.SP, 1)
    assert due(appointment, now, scenario.SP, 2)
    appointment.status = "cancelled"
    assert not due(appointment, now, scenario.SP, 2)
