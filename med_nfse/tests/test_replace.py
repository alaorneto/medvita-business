"""The replacement of an issued NFS-e (#204), with the issuer double: the DPS with ``subst`` and the old one "replaced"."""

from __future__ import annotations

import pytest

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import backends
from ..service_api import NfseService
from . import scenario as setup
from .scenario import SP

scenario = setup.scenario


def test_the_replacement_is_sent_with_subst_and_the_old_one_is_replaced(scenario):
    scenario.configure()
    old = scenario.issued()
    new = scenario.replace(old)
    assert (new.status, new.replaces_id, new.payment_id) == ("queued", old.sysid, old.payment_id)
    new, old = scenario.get(new.sysid), scenario.get(old.sysid)
    assert (new.status, new.number, new.nfse_number) == ("issued", 2, "2")
    assert (new.payer_document, new.payer_name, new.amount) == ("39053344705", "João Responsável", old.amount)
    assert (old.status, old.replaced_by_id) == ("replaced", new.sysid)
    sent = scenario.issuer.sent[-1]
    assert (
        f"<cLocEmi>3550308</cLocEmi><subst><chSubstda>{old.access_key}</chSubstda><cMotivo>99</cMotivo>"
        "<xMotivo>Tomador informado com o CPF de outra pessoa</xMotivo></subst><prest>"
    ) in sent
    assert "<CPF>39053344705</CPF><xNome>João Responsável</xNome>" in sent
    month = new.issued_at.astimezone(SP).date()
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        report = NfseService().month_report(actor=actor, year=month.year, month=month.month)
    assert (report.issued, report.issued_total, report.cancelled) == (1, old.amount, 0)  # Never counted twice.


def test_a_rejected_replacement_keeps_both_as_they_were(scenario):
    scenario.configure()
    old = scenario.issued()
    scenario.issuer.answers.append(backends.Submission(backends.REJECTED, codes=("E0840",)))
    new = scenario.get(scenario.replace(old, reason="01", reason_text="").sysid)
    assert (new.status, new.last_error, new.replaces_id) == ("rejected", "rejected:E0840", old.sysid)
    assert scenario.get(old.sysid) == old
    with pytest.raises(Conflict) as error:
        scenario.replace(old, idempotency_key="second")
    assert error.value.code == "replacement_pending"
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        NfseService().discard(actor=actor, invoice_id=new.sysid, expected_revision=new.revision)
    other = scenario.replace(old, idempotency_key="after-discard")
    assert scenario.get(other.sysid).status == "issued"
    assert scenario.get(old.sysid).replaced_by_id == other.sysid
    assert "<cMotivo>01</cMotivo></subst>" in scenario.issuer.sent[1]  # Without xMotivo, as the layout allows.


def test_the_same_key_gives_the_same_replacement(scenario):
    scenario.configure()
    old = scenario.issued()
    first = scenario.replace(old, run=False)
    again = scenario.replace(old, run=False)
    assert again.sysid == first.sysid
    run_pending_jobs()
    assert len(scenario.issuer.sent) == 2


def test_only_an_issued_nfse_is_replaced(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    invoice = scenario.only()
    with pytest.raises(Conflict) as error:
        scenario.replace(invoice)
    assert error.value.code == "not_issued"
    old = scenario.get(invoice.sysid)
    scenario.emit(old)
    old = scenario.get(old.sysid)
    with pytest.raises(Conflict) as error:
        scenario.replace(old, expected_revision=old.revision + 1)
    assert error.value.code == "stale_revision"
    scenario.replace(old)
    with pytest.raises(Conflict) as error:
        scenario.replace(scenario.get(old.sysid), idempotency_key="replaced-already")
    assert error.value.code == "not_issued"


def test_the_corrected_data_is_checked(scenario):
    scenario.configure()
    old = scenario.issued()
    with pytest.raises(InvalidInput) as error:
        scenario.replace(old, reason="07", payer_document="11144477700", description=" ")
    assert set(error.value.errors) == {"reason", "payer_document", "description"}
    assert "11144477700" not in str(error.value.errors)  # The field, never its value.
    with pytest.raises(InvalidInput) as error:
        scenario.replace(old, reason="99", reason_text="curto", payer_name="")
    assert set(error.value.errors) == {"reason_text", "payer_name"}
    found = scenario.replace(old, reason="05", reason_text="", payer_document="", payer_name="Ignorado")
    assert (found.payer_document, found.payer_name) == ("", "")
    assert "<toma>" not in scenario.issuer.sent[-1]


def test_who_does_not_write_the_desk_or_is_of_another_organization_does_not_replace(scenario):
    scenario.configure()
    old = scenario.issued()
    with pytest.raises((NotFound, Forbidden)):
        scenario.replace(old, user=scenario.side.doctor)
    with pytest.raises(NotFound):
        scenario.replace(old, user=scenario.side.reception)
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            NfseService().replace(
                actor=actor,
                invoice_id=old.sysid,
                expected_revision=old.revision,
                reason="99",
                reason_text="Tomador informado com o CPF de outra pessoa",
                payer_name="",
                payer_document="",
                description="Consulta",
                idempotency_key="other-org",
            )
    assert scenario.invoices() == (scenario.get(old.sysid),)


def test_a_reversal_after_the_replacement_cancels_the_new_nfse(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    scenario.emit(scenario.only())
    old = scenario.only()
    new = scenario.replace(old)
    scenario.reverse(payment)
    assert scenario.get(new.sysid).status == "cancelled"
    assert scenario.get(old.sysid).status == "replaced"
    assert scenario.issuer.cancelled == [scenario.get(new.sysid).access_key]
