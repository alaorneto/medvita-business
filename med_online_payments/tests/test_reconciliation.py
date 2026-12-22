"""The bank statement against the ledger (#116): import, suggestions, the manager's decision, no duplicates.

The ledger lines are manual entries of the clinic's book in the account bound to ``med_finance.bank``;
the OFX is made up in the shape the banks export.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from skeleton.contrib.ledger.service_api import LedgerService, PostingLine
from skeleton.service_api import Conflict, InvalidInput, NotFound

from ..service_api import OnlinePaymentsService
from . import scenario

ready = scenario.ready
DAY = date.today() - timedelta(days=10)


def ofx(*rows: tuple[str, date, str, str]) -> bytes:
    lines = "".join(
        f"<STMTTRN><TRNTYPE>{'CREDIT' if not amount.startswith('-') else 'DEBIT'}<DTPOSTED>{on:%Y%m%d}"
        f"<TRNAMT>{amount}<FITID>{fitid}<MEMO>{memo}</STMTTRN>\n"
        for fitid, on, amount, memo in rows
    )
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>"
        "<CURDEF>BRL<BANKACCTFROM><BANKID>0341<BRANCHID>1234<ACCTID>98765-4</BANKACCTFROM>"
        f"<BANKTRANLIST>\n{lines}</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n"
    ).encode("cp1252")


STATEMENT = ofx(
    ("A1", DAY, "250.00", "PIX RECEBIDO MARIA"),
    ("A2", DAY, "-12,34", "TARIFA PACOTE"),
    ("A3", DAY + timedelta(days=2), "80.00", "TED"),
)


@pytest.fixture
def books(ready):
    """The bank and a revenue account of the clinic's book, and two entries in the bank: 250,00 and 80,00."""
    with ready.clinic.as_user(ready.side.admin) as admin:
        ledger = LedgerService()
        bank = next(item.account_id for item in ledger.account_keys(actor=admin) if item.code == "med_finance.bank")
        revenue = next(
            item.sysid
            for item in ledger.accounts(actor=admin, page_size=100).items
            if item.kind == "revenue" and not item.is_group and item.is_active
        )
        entries = [
            ledger.post_manual(
                actor=admin,
                lines=(PostingLine(account_id=bank, debit=amount), PostingLine(account_id=revenue, credit=amount)),
                date=on,
                description=text,
                idempotency_key=key,
            )
            for key, on, amount, text in (
                ("e1", DAY, 25000, "Consulta Maria"),
                ("e2", DAY + timedelta(days=1), 8000, "Consulta João"),
            )
        ]
    return bank, entries


def test_the_manager_confirms_the_pair_suggested_and_importing_again_does_not_duplicate(ready, books):
    bank, (consulta, segunda) = books
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.admin) as admin:
        (choice, *_) = service.reconciliation_accounts(actor=admin)
        assert (choice.sysid, choice.bank) == (bank, True)
        imported = service.import_statement(actor=admin, ledger_account_id=bank, data=STATEMENT)
        assert (imported.new_lines, imported.repeated_lines, imported.account_hint, imported.again) == (
            3,
            0,
            "7654",
            False,
        )
        first, fee, ted = service.open_bank_lines(actor=admin, ledger_account_id=bank)
        assert (first.amount, fee.amount, ted.amount) == (25000, -1234, 8000)
        assert [item.ledger_entry_id for item in first.suggestions] == [consulta.sysid]
        assert fee.suggestions == ()
        assert [(item.ledger_entry_id, item.days_apart) for item in ted.suggestions] == [(segunda.sysid, 1)]
        with pytest.raises(InvalidInput):  # Not one of the suggestions: a different amount.
            service.confirm_bank_pair(
                actor=admin,
                line_id=ted.sysid,
                ledger_line_id=first.suggestions[0].ledger_line_id,
                expected_revision=ted.revision,
            )
        paired = service.confirm_bank_pair(
            actor=admin,
            line_id=first.sysid,
            ledger_line_id=first.suggestions[0].ledger_line_id,
            expected_revision=first.revision,
        )
        assert (paired.status, paired.ledger_entry_id) == ("matched", consulta.sysid)
        with pytest.raises(Conflict):
            service.confirm_bank_pair(
                actor=admin,
                line_id=first.sysid,
                ledger_line_id=first.suggestions[0].ledger_line_id,
                expected_revision=paired.revision,
            )
        aside = service.set_bank_line_aside(actor=admin, line_id=fee.sysid, expected_revision=fee.revision)
        assert aside.status == "ignored"
        assert [line.sysid for line in service.open_bank_lines(actor=admin, ledger_account_id=bank)] == [ted.sysid]
        assert {line.sysid for line in service.decided_bank_lines(actor=admin, ledger_account_id=bank)} == {
            first.sysid,
            fee.sysid,
        }
        reopened = service.reopen_bank_line(actor=admin, line_id=fee.sysid, expected_revision=aside.revision)
        assert reopened.status == "open"

        again = service.import_statement(actor=admin, ledger_account_id=bank, data=STATEMENT)
        assert (again.again, again.sysid) == (True, imported.sysid)
        # The bank changed the id of the first line, and a second Pix of 250,00 came the same day.
        later = ofx(
            ("Z9", DAY, "250.00", "pix  recebido maria"),
            ("A2", DAY, "-12,34", "TARIFA PACOTE"),
            ("A3", DAY + timedelta(days=2), "80.00", "TED"),
            ("B1", DAY, "250.00", "PIX RECEBIDO ANA"),
        )
        more = service.import_statement(actor=admin, ledger_account_id=bank, data=later)
        assert (more.new_lines, more.repeated_lines) == (1, 3)
        open_now = service.open_bank_lines(actor=admin, ledger_account_id=bank)
        second_pix = next(line for line in open_now if line.description == "PIX RECEBIDO ANA")
        assert second_pix.suggestions == ()  # The only 250,00 of the ledger is already paired.


def test_a_file_that_is_not_a_statement_and_who_does_not_read_the_ledger_are_refused(ready, books):
    bank, _entries = books
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.admin) as admin:
        with pytest.raises(InvalidInput) as refused:
            service.import_statement(actor=admin, ledger_account_id=bank, data=b"data,valor\n15/12,250")
        assert dict(refused.value.errors) == {"file": ("O arquivo não é um extrato OFX.",)}
    with ready.clinic.as_user(ready.side.reception) as reception:
        assert service.reconciliation_accounts(actor=reception) == ()
        with pytest.raises(NotFound):
            service.import_statement(actor=reception, ledger_account_id=bank, data=STATEMENT)
    page = Client()
    page.force_login(ready.side.reception)
    response = page.get(reverse("med_online_payments:reconciliation", args=(ready.clinic.org_a.pk,)))
    assert response.status_code == 200 and "Sem conta do livro para conciliar" in response.content.decode()


def test_the_page_imports_the_file_and_confirms_a_pair(ready, books):
    bank, (consulta, _segunda) = books
    url = reverse("med_online_payments:reconciliation", args=(ready.clinic.org_a.pk,))
    page = Client()
    page.force_login(ready.side.admin)
    upload = SimpleUploadedFile("extrato.ofx", STATEMENT, content_type="application/x-ofx")
    response = page.post(url, {"conta": str(bank), "file": upload}, follow=True)
    text = response.content.decode()
    assert response.status_code == 200
    assert "Extrato importado: 3 lançamentos novos, 0 já estavam aqui." in text
    assert "PIX RECEBIDO MARIA" in text and "R$ 250,00" in text and "Consulta Maria" in text
    with ready.clinic.as_user(ready.side.admin) as admin:
        first = OnlinePaymentsService().open_bank_lines(actor=admin, ledger_account_id=bank)[0]
    decide = reverse("med_online_payments:bank_line_decide", args=(ready.clinic.org_a.pk, first.sysid))
    response = page.post(
        decide,
        {
            "conta": str(bank),
            "action": "confirm",
            "ledger_line_id": str(first.suggestions[0].ledger_line_id),
            "expected_revision": first.revision,
        },
        follow=True,
    )
    assert response.status_code == 200 and "Par confirmado." in response.content.decode()
    with ready.clinic.as_user(ready.side.admin) as admin:
        (done,) = OnlinePaymentsService().decided_bank_lines(actor=admin, ledger_account_id=bank)
    assert (done.status, done.ledger_entry_id) == ("matched", consulta.sysid)


def test_the_page_says_until_when_the_bank_was_imported(ready, books):
    clinic = ready.clinic
    with clinic.as_user(ready.side.admin) as admin:
        service = OnlinePaymentsService()
        account = service.reconciliation_accounts(actor=admin)[0].sysid
        assert service.can_reconcile(actor=admin) is True
        assert service.imported_until(actor=admin, ledger_account_id=account) is None
        service.import_statement(actor=admin, ledger_account_id=account, data=STATEMENT)
        # The file has no period: the last line is what it covers.
        assert service.imported_until(actor=admin, ledger_account_id=account) == DAY + timedelta(days=2)
    with clinic.as_user(ready.side.reception) as reception, pytest.raises(NotFound):
        OnlinePaymentsService().imported_until(actor=reception, ledger_account_id=account)
    client = Client()
    client.force_login(ready.side.admin)
    text = client.get(reverse("med_online_payments:reconciliation", args=(clinic.org_a.pk,))).content.decode()
    assert f"importado até {DAY + timedelta(days=2):%d/%m/%Y}" in text
    assert text.count("Confirmar par") == 2 and "Sem par no livro" in text
