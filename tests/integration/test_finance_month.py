"""What the fiscal and payment apps add to the month for the accountant (#231, medvita-core#466): checks and files."""

from __future__ import annotations

import base64
import csv
import io
import zipfile
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_finance.service_api import FinanceService
from applications.med_health_receipt.service_api import HealthReceiptService
from applications.med_health_receipt.tests import scenario as health_receipt
from applications.med_health_receipt.tests.test_receipts import _reverse as reverse_payment
from applications.med_nfse import backends
from applications.med_nfse.service_api import NfseService
from applications.med_nfse.tests import scenario as nfse
from applications.med_online_payments.service_api import OnlinePaymentsService
from applications.med_online_payments.tests import test_reconciliation as bank
from applications.med_patients.service_api import clinic_today
from skeleton.service_api import InvalidInput, NotFound, Unavailable
from skeleton.service_api.access import AccessService

nfse_scenario = nfse.scenario
ready = bank.ready
books = bank.books
PERSONAL = ("Maria", nfse.PATIENT_CPF, health_receipt.PATIENT_CPF)


def reads_the_ledger(clinic) -> None:
    """The group of the finance reads the clinic's book, as the administrator grants it to who closes the month."""
    with clinic.as_user(clinic.a.admin) as admin:
        desk = FinanceService().desks(actor=admin)[0]
        access = AccessService()
        access.grant_member_table_access(actor=admin, table_key="skeleton_ledger.book", actions=("read",))
        access.grant_record_access(
            actor=admin,
            table_key="skeleton_ledger.book",
            record_id=desk.book_id,
            action="read",
            group_id=clinic.a.groups["finance"],
        )


def today_of(clinic):
    with clinic.as_user(clinic.a.admin) as admin:
        return clinic_today(actor=admin)


def client_of(person) -> Client:
    client = Client()
    client.force_login(person)
    return client


def period(day) -> dict[str, str]:
    return {"start": (day - timedelta(days=15)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}


def result(client, clinic, day) -> tuple[str, list[str]]:
    """The page Resultado and the names of its files."""
    page = client.get(reverse("med_finance:accounting_income_statement", args=(clinic.org_a.pk,)), period(day))
    assert page.status_code == 200
    return page.content.decode().replace("\xa0", " "), [item.filename for item in page.context["files"]]


def detail(client, clinic, day, name: str) -> str:
    """What the page says is inside the file ``name``."""
    page = client.get(reverse("med_finance:accounting_income_statement", args=(clinic.org_a.pk,)), period(day))
    return next(item.detail for item in page.context["files"] if item.filename == name)


def archive(client, clinic, day) -> zipfile.ZipFile:
    answer = client.get(reverse("med_finance:accounting_files", args=(clinic.org_a.pk,)), period(day))
    assert answer.status_code == 200 and answer["Content-Type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(answer.content))


def test_the_notes_of_the_month_are_checked_and_go_in_the_file(nfse_scenario):
    ready = nfse_scenario
    clinic, today = ready.clinic, today_of(ready.clinic)
    ready.configure()
    patient = ready.patient()
    ready.issued(patient)
    ready.issuer.answers.append(backends.Submission(backends.REJECTED, codes=("E0312",)))
    ready.pay(patient)
    ready.review()
    ready.emit(next(item for item in ready.invoices() if item.status == "in_review"))
    ready.pay(patient)
    ready.review()
    ready.pay(patient)  # Nobody turned this one into an invoice yet.
    start, end = today - timedelta(days=15), today + timedelta(days=1)
    with clinic.as_user(ready.side.finance) as actor:
        service = NfseService()
        found = service.period_invoices(actor=actor, start=start, end=end)
        assert (found.fiscal, found.to_send, found.rejected, found.to_review) == (1, 1, 1, 1)
        before = service.period_invoices(actor=actor, start=start, end=start + timedelta(days=2))
        assert (before.fiscal, before.to_send, before.rejected, before.to_review) == (0, 0, 0, 0)
        month = service.month_report(actor=actor, year=today.year, month=today.month)
        file = service.period_file(actor=actor, start=today.replace(day=1), end=today)
        with (
            zipfile.ZipFile(io.BytesIO(base64.b64decode(month.zip_base64))) as own,
            zipfile.ZipFile(io.BytesIO(base64.b64decode(file.zip_base64))) as same,
        ):
            assert {name: own.read(name) for name in own.namelist()} == {
                name: same.read(name) for name in same.namelist()
            }
        for first, last in ((end, start), (start - timedelta(days=30), end)):
            with pytest.raises(InvalidInput):
                service.period_file(actor=actor, start=first, end=last)
    for person, organization in ((ready.side.reception, None), (clinic.b.finance, clinic.org_b)):
        with clinic.as_user(person, organization) as actor, pytest.raises((NotFound, Unavailable)):
            NfseService().period_invoices(actor=actor, start=start, end=end)

    reads_the_ledger(clinic)
    client = client_of(ready.side.finance)
    text, names = result(client, clinic, today)
    checks = text.partition('id="month-checks"')[2].partition("</section>")[0]
    assert "1 nota fiscal por enviar e 1 recusada" in checks and "1 pagamento sem nota" in checks
    assert reverse("med_nfse:home", args=(clinic.org_a.pk,)) in checks
    assert not any(value in checks for value in PERSONAL)
    (name,) = (item for item in names if item.startswith("nfse-"))
    with archive(client, clinic, today) as files:
        with zipfile.ZipFile(io.BytesIO(files.read(name))) as notes:
            assert "totais.csv" in notes.namelist() and len(notes.namelist()) == 2
    assert detail(client, clinic, today, name) == "1 nota"

    # Who closes the month without the book of the notes, and the clinic with the app off, see neither.
    client = client_of(ready.side.admin)
    with clinic.as_user(ready.side.admin) as admin:
        reads = True
        try:
            NfseService().book(actor=admin)
        except NotFound:
            reads = False
    assert any(item.startswith("nfse-") for item in result(client, clinic, today)[1]) is reads
    clinic.deactivate("med_nfse", clinic.org_a)
    text, names = result(client_of(ready.side.finance), clinic, today)
    assert "por enviar" not in text and not any(item.startswith("nfse-") for item in names)


def test_the_receipts_of_the_month_are_checked_and_go_in_the_file(clinic):
    ready = health_receipt.build(clinic)
    today = today_of(clinic)
    ready.configure()
    patient = ready.patient()
    ready.pay(patient)
    ready.review()
    ready.pay(patient)
    start, end = today - timedelta(days=15), today + timedelta(days=1)
    with clinic.as_user(ready.side.finance) as actor:
        found = HealthReceiptService().period_receipts(actor=actor, start=start, end=end)
        assert (found.receipts, found.to_issue, found.to_cancel, found.to_review) == (1, 1, 0, 1)
        assert found.professionals == (ready.professional.sysid,)
        assert HealthReceiptService().period_receipts(actor=actor, start=start, end=start).receipts == 0
        with pytest.raises(InvalidInput):
            HealthReceiptService().period_receipts(actor=actor, start=end, end=start)
    for person, organization in ((ready.side.reception, None), (clinic.b.finance, clinic.org_b)):
        with clinic.as_user(person, organization) as actor, pytest.raises((NotFound, Unavailable)):
            HealthReceiptService().period_receipts(actor=actor, start=start, end=end)

    reads_the_ledger(clinic)
    client = client_of(ready.side.finance)
    text, names = result(client, clinic, today)
    checks = text.partition('id="month-checks"')[2].partition("</section>")[0]
    assert "1 recibo do Receita Saúde por emitir" in checks
    assert "1 pagamento sem conferir no Receita Saúde" in checks
    assert not any(value in checks for value in PERSONAL)
    (name,) = (item for item in names if item.startswith("receita-saude-"))
    own = client.get(
        reverse("med_health_receipt:report_csv", args=(clinic.org_a.pk,)), {"month": f"{today:%Y-%m}"}
    ).content
    with archive(client, clinic, today) as files:
        assert files.read(name) == own  # What the app's own export already gives, nothing more.
    clinic.deactivate("med_health_receipt", clinic.org_a)
    text, names = result(client, clinic, today)
    assert "Receita Saúde por emitir" not in text and name not in names


def test_the_file_of_the_receipts_is_never_cut_and_says_how_many_it_has(clinic, monkeypatch):
    from applications.med_health_receipt import service_api

    monkeypatch.setattr(service_api, "READ_SIZE", 2)
    ready = health_receipt.build(clinic)
    today = today_of(clinic)
    ready.configure()
    patient = ready.patient()
    payments = [ready.pay(patient) for _hour in range(4)]  # The morning of the schedule.
    ready.review()
    reverse_payment(ready, payments[0])  # Its receipt is discarded, and stays in the file with that situation.
    start, end = today - timedelta(days=15), today + timedelta(days=1)
    with clinic.as_user(ready.side.finance) as actor:
        service = HealthReceiptService()
        found = service.period_receipts(actor=actor, start=start, end=end)
        assert (found.receipts, found.set_aside) == (3, 1)
        lines = service.period_receipt_lines(actor=actor, start=start, end=end)
        assert [line.payment_id for line in lines] == [item.sysid for item in payments]
        report = service.monthly_report(
            actor=actor, professional_id=ready.professional.sysid, year=today.year, month=today.month
        )
        assert report.receipts == lines and dict(report.counts)["discarded"] == 1
        with pytest.raises(InvalidInput):
            service.period_receipt_lines(actor=actor, start=start - timedelta(days=30), end=end)
    for person, organization in ((ready.side.reception, None), (clinic.b.finance, clinic.org_b)):
        with clinic.as_user(person, organization) as actor, pytest.raises((NotFound, Unavailable)):
            HealthReceiptService().period_receipt_lines(actor=actor, start=start, end=end)
    reads_the_ledger(clinic)
    client = client_of(ready.side.finance)
    (name,) = (item for item in result(client, clinic, today)[1] if item.startswith("receita-saude-"))
    assert detail(client, clinic, today, name) == "4 recibos, 1 cancelado ou descartado"
    with archive(client, clinic, today) as files:
        assert len(list(csv.reader(io.StringIO(files.read(name).decode()), delimiter=";"))) == 1 + 4


def test_the_file_of_the_bank_finds_every_pair_or_is_refused_whole(ready, books, monkeypatch):
    from applications.med_online_payments import reconciliation

    clinic, side = ready.clinic, ready.side
    account, _entries = books
    start, end = bank.DAY - timedelta(days=1), bank.DAY + timedelta(days=5)
    service = OnlinePaymentsService()
    with clinic.as_user(side.admin) as admin:
        service.import_statement(actor=admin, ledger_account_id=account, data=bank.STATEMENT)
        for line in service.open_bank_lines(actor=admin, ledger_account_id=account):
            if line.suggestions:
                service.confirm_bank_pair(
                    actor=admin,
                    line_id=line.sysid,
                    ledger_line_id=line.suggestions[0].ledger_line_id,
                    expected_revision=line.revision,
                )
        # A ledger longer than what the suggestions read still gives the entry of every pair.
        monkeypatch.setattr(reconciliation, "LEDGER_PAGE", 1)
        monkeypatch.setattr(reconciliation, "MAX_LEDGER_LINES", 1)
        lines = service.bank_period_lines(actor=admin, start=start, end=end)
        assert [bool(line.entry_number) for line in lines if line.status == "matched"] == [True, True]
    client, today = client_of(side.admin), today_of(clinic)
    (name,) = (item for item in result(client, clinic, today)[1] if item.startswith("conciliacao-"))
    assert detail(client, clinic, today, name) == "3 linhas do banco"
    with archive(client, clinic, today) as files:
        rows = list(csv.reader(io.StringIO(files.read(name).decode("utf-8-sig")), delimiter=";"))
    assert rows.index([]) == 1 + 3
    # Past the limit the download is refused with the file's name, never handed over with a part of the lines.
    monkeypatch.setattr(reconciliation, "MAX_PERIOD_LINES", 2)
    with clinic.as_user(side.admin) as admin, pytest.raises(InvalidInput):
        service.bank_period_lines(actor=admin, start=start, end=end)
    answer = client.get(reverse("med_finance:accounting_files", args=(clinic.org_a.pk,)), period(today), follow=True)
    assert answer["Content-Type"].startswith("text/html")
    assert "montar o arquivo “Conciliação bancária”" in answer.content.decode()


def test_the_bank_of_the_month_is_checked_and_goes_in_the_file_without_the_payer(ready, books):
    clinic, side = ready.clinic, ready.side
    account, _entries = books
    start, end = bank.DAY - timedelta(days=1), bank.DAY + timedelta(days=5)
    service = OnlinePaymentsService()
    with clinic.as_user(side.admin) as admin:
        assert service.bank_period(actor=admin, start=start, end=end) == ()
        service.import_statement(actor=admin, ledger_account_id=account, data=bank.STATEMENT)
        first = service.open_bank_lines(actor=admin, ledger_account_id=account)[0]
        service.confirm_bank_pair(
            actor=admin,
            line_id=first.sysid,
            ledger_line_id=first.suggestions[0].ledger_line_id,
            expected_revision=first.revision,
        )
        (found,) = service.bank_period(actor=admin, start=start, end=end)
        assert (found.ledger_account_id, found.lines, found.open) == (account, 3, 2)
        assert found.imported_until == bank.DAY + timedelta(days=2)
        lines = service.bank_period_lines(actor=admin, start=start, end=end)
        assert [(line.amount, line.status, bool(line.entry_number)) for line in lines] == [
            (25000, "matched", True),
            (-1234, "open", False),
            (8000, "open", False),
        ]
        assert service.bank_period(actor=admin, start=end, end=end) == ()
        with pytest.raises(InvalidInput):
            service.bank_period(actor=admin, start=end, end=start)
    # The reception writes the account but does not read the ledger; the doctor reads neither.
    with clinic.as_user(side.reception) as actor:
        assert service.bank_period(actor=actor, start=start, end=end) == ()
        assert service.bank_period_lines(actor=actor, start=start, end=end) == ()
    for person, organization in ((side.doctor, None), (clinic.b.admin, clinic.org_b)):
        with clinic.as_user(person, organization) as actor, pytest.raises((NotFound, Unavailable)):
            service.bank_period(actor=actor, start=start, end=end)

    client = client_of(side.admin)
    text, names = result(client, clinic, today_of(clinic))
    checks = text.partition('id="month-checks"')[2].partition("</section>")[0]
    assert "2 linhas do banco sem par" in checks and "extrato importado até" in checks
    page = reverse("med_online_payments:reconciliation", args=(clinic.org_a.pk,))
    assert f"{page}?conta={account}" in checks
    (name,) = (item for item in names if item.startswith("conciliacao-"))
    with archive(client, clinic, today_of(clinic)) as files:
        content = files.read(name).decode("utf-8-sig")
    assert "250,00;Conciliada;" in content and "-12,34;A conciliar;;" in content
    assert "MARIA" not in content and "TARIFA" not in content
    clinic.deactivate("med_online_payments", clinic.org_a)
    text, names = result(client, clinic, today_of(clinic))
    assert "linhas do banco sem par" not in text and name not in names
