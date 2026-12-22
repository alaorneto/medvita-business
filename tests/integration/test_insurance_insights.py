"""The indicators of health plans (#28) read the real events of Convênios and match its reconciliation."""

from __future__ import annotations

from datetime import timedelta

import pytest

from applications.med_insights.service_api import InsightsService
from applications.med_insurance.service_api import InsuranceService
from applications.med_insurance.tests import scenario as insurance
from applications.med_insurance.tests.statement_xml import statement
from applications.med_insurance.tests.test_statements import LINES, three_issued
from skeleton.testing.jobs import run_pending_jobs


@pytest.fixture
def ready(clinic):
    scenario = insurance.build(clinic)
    clinic.activate("med_insights")
    groups = clinic.a.groups
    with clinic.as_user(clinic.a.admin) as admin:
        InsightsService().setup(
            actor=admin,
            writer_group_ids=(groups["clinic_admins"],),
            reader_group_ids=(groups["finance"],),
            idempotency_key="board",
        )
    run_pending_jobs()
    return scenario


def both(scenario):
    """The indicators and the reconciliation of Convênios over the same days."""
    run_pending_jobs()
    day = insurance.next_monday()
    period = {"start": day - timedelta(days=1), "end": day + timedelta(days=1)}
    with scenario.as_finance() as actor:
        return (
            InsightsService().insurance(actor=actor, **period),
            InsuranceService().reconciliation(actor=actor, **period),
        )


def test_the_indicators_match_the_guides_from_the_issue_to_the_deposit(ready):
    operator = three_issued(ready)
    board, book = both(ready)
    (row,) = board.rows
    assert (row.operator_id, row.operator_name, row.guides) == (operator.sysid, "Saúde Boa", 3)
    assert (row.billed, row.paid, row.denied) == (45_000, 0, 0) and book.total.billed == 45_000

    (made,) = ready.import_statement(operator, statement(LINES)).statements
    board, book = both(ready)
    assert (board.total.billed, board.total.denied) == (45_000, 20_000) == (book.total.billed, book.total.glossed)

    ready.open_desk()
    ready.receive(made.sysid)
    board, book = both(ready)
    assert (board.total.paid, board.total.denied, board.total.open) == (25_000, 20_000, 0)
    assert (book.total.received, book.total.glossed, book.total.pending) == (25_000, 20_000, 0)
