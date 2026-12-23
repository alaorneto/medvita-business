"""Billed against denied per health plan operator (#28), from what the Convênios app's events carry."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import MappingProxyType, SimpleNamespace
from uuid import uuid4

import pytest

from skeleton.service_api import InvalidInput, NotFound
from skeleton.service_api.applications import ApplicationService

from .. import integration
from ..models import InsuranceFact
from ..service_api import InsightsService
from . import scenario
from .test_pages import client

insights = scenario.insights

DAY = date(2026, 12, 10)
PERIOD = {"start": date(2026, 12, 1), "end": date(2026, 12, 31)}
UNIMED, AMIL = uuid4(), uuid4()


def tell(found, guide, *, operator=UNIMED, name="Unimed", event="issued", revision=1, day=DAY, **amounts):
    """Hand the consumer one event of a guide, as the worker does."""
    data = {
        "operator": str(operator),
        "operator_name": name,
        "performed_on": day.isoformat(),
        "amount": 0,
        "received_amount": 0,
        "glossed_amount": 0,
        **amounts,
    }
    envelope = SimpleNamespace(
        event_type=f"med_insurance.guide_{event}",
        organization_id=found.clinic.org_a.pk,
        record_sysid=guide,
        record_revision=revision,
        data=MappingProxyType(data),
    )
    with found.clinic.as_system(found.clinic.org_a):
        integration.on_guide_event(envelope)


@pytest.fixture
def active(insights, monkeypatch):
    """The Convênios app active, whatever the applications this run loads."""
    monkeypatch.setattr(ApplicationService, "is_enabled", lambda self, *, actor, app_id: True)
    return insights


def report(found, user=None, **period):
    with found.clinic.as_user(user or found.side.finance) as actor:
        return InsightsService().insurance(actor=actor, **(PERIOD | period))


def test_the_amounts_of_each_operator_add_up_to_its_guides(active):
    partly, whole, other = uuid4(), uuid4(), uuid4()
    tell(active, partly, amount=30000)
    tell(active, whole, amount=10000)
    tell(active, other, operator=AMIL, name="Amil", amount=20000)
    tell(active, partly, event="reconciled", revision=2, amount=30000, received_amount=20000, glossed_amount=10000)
    tell(active, other, operator=AMIL, name="Amil", event="reconciled", revision=2, amount=20000, glossed_amount=20000)
    found = report(active)
    unimed, amil = found.rows
    assert (unimed.operator_name, unimed.guides, unimed.billed) == ("Unimed", 2, 40000)
    assert (unimed.paid, unimed.denied, unimed.open) == (20000, 10000, 10000)
    assert unimed.denial_rate == Decimal("25.0") and amil.denial_rate == Decimal("100.0")
    assert (found.total.guides, found.total.billed, found.total.denied) == (3, 60000, 30000)
    # An appeal the operator accepted takes the amount out of what stands denied.
    tell(active, partly, event="reconciled", revision=3, amount=30000, received_amount=30000)
    assert report(active).rows[0].denied == 0


def test_a_repeated_or_late_event_does_not_count_twice(active):
    guide = uuid4()
    tell(active, guide, event="reconciled", revision=4, amount=30000, glossed_amount=5000)
    tell(active, guide, revision=2, amount=30000)
    tell(active, guide, event="reconciled", revision=4, amount=30000, glossed_amount=5000)
    found = report(active)
    assert (found.total.guides, found.total.billed, found.total.denied) == (1, 30000, 5000)


def test_an_event_without_what_the_fact_needs_is_left_out(active):
    tell(active, uuid4(), amount=-1)
    tell(active, uuid4(), amount="100")
    tell(active, uuid4(), operator="", amount=100)
    with active.clinic.as_system(active.clinic.org_a):
        assert not InsuranceFact.objects.exists()
    empty = report(active)
    assert empty.rows == () and empty.total.denial_rate is None


def test_the_period_is_the_day_of_the_visit(active):
    tell(active, uuid4(), amount=100, day=date(2026, 11, 30))
    tell(active, uuid4(), amount=200, day=date(2026, 12, 31))
    assert report(active).total.billed == 200
    with pytest.raises(InvalidInput):
        report(active, start=date(2026, 12, 31), end=date(2026, 12, 1))


def test_without_the_convenios_app_there_is_no_panel(insights, monkeypatch):
    tell(insights, uuid4(), amount=100)
    monkeypatch.setattr(ApplicationService, "is_enabled", lambda self, *, actor, app_id: False)
    assert report(insights) is None
    page = client(insights.side.finance).get(numbers(insights))
    assert page.status_code == 200 and "insurance-heading" not in page.content.decode()


def test_the_panel_shows_the_operators_to_who_reads_the_money(active):
    guide = uuid4()
    tell(active, guide, amount=30000)
    tell(active, guide, event="reconciled", revision=2, amount=30000, received_amount=22500, glossed_amount=7500)
    text = client(active.side.finance).get(numbers(active)).content.decode()
    for expected in ("Unimed", "R$ 300,00", "R$ 225,00", "R$ 75,00", "25%", "Taxa de glosa"):
        assert expected in text
    assert text.count("do faturado") == 1  # The hint of one figure never shows under the next ones.


def test_who_reads_no_desk_or_no_board_and_the_other_organization_get_nothing(active):
    tell(active, uuid4(), amount=30000)
    with pytest.raises(NotFound):
        report(active, active.side.doctor)
    clinic = active.clinic
    with clinic.as_user(clinic.b.admin, clinic.org_b) as actor, pytest.raises(NotFound):
        InsightsService().insurance(actor=actor, **PERIOD)


def numbers(found) -> str:
    """The numbers of the tab Financeiro, which load after the page (#232)."""
    from django.urls import reverse

    period = (value.isoformat() for value in PERIOD.values())
    return reverse("med_insights:part", args=(found.clinic.org_a.pk, "finance", *period, "all"))
