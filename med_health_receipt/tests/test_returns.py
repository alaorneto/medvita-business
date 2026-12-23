"""The batch file against the manual, and the list the Carnê-Leão Web gives back (#266, ADR 3).

The format of the list is not documented: the files here are made up, in the shapes the reader accepts.
"""

from __future__ import annotations

import re
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable

from .. import returns, services
from ..service_api import HealthReceiptService, ReturnEntry
from .scenario import DOCTOR_CPF, PATIENT_CPF, PAYER_CPF, build
from .test_pages import page, url
from .test_receipts import _receipts, _reverse

DAY = date(2026, 5, 4)
OTHER_CPF = "12345678909"


@pytest.fixture
def scenario(clinic):
    return build(clinic)


# ---------------------------------------------------------------- the batch file


def batch_line(**changes):
    values = {
        "paid_on": date(2025, 7, 31),
        "occupation": "231",
        "amount": 25000,
        "description": "Sessão de fisioterapia realizada em 31/07/25",
        "payer_cpf": "12345678900",
        "beneficiary_cpf": "12345678900",
        "professional_cpf": "98765432100",
        "registration": "BR123-F",
    }
    return services.batch_csv([services.BatchLine(**(values | changes))])


def test_the_line_is_the_example_of_the_manual():
    """Letter by letter but the accent: the manual does not say the encoding (ADR 3)."""
    assert batch_line() == (
        "31/07/2025;R01.001.001;231;250,00;;Sessao de fisioterapia realizada em 31/07/25;PF;"
        "12345678900;12345678900;;;;;S;98765432100;BR123-F\r\n"
    )


def test_a_description_never_breaks_the_line():
    made = batch_line(description='Consulta; retorno "sem custo"\r\nem 30 dias', registration="")
    assert made.count("\r\n") == 1 and '"' not in made
    columns = made.rstrip("\r\n").split(";")
    assert len(columns) == 16 and columns[5] == "Consulta, retorno 'sem custo' em 30 dias" and columns[15] == ""


# ---------------------------------------------------------------- the reader


def expected(key="a", **changes):
    values = {
        "paid_on": DAY,
        "amount": 25000,
        "professional_cpf": DOCTOR_CPF,
        "payer_cpf": PATIENT_CPF,
        "beneficiary_cpf": PATIENT_CPF,
        "description": "Consulta",
    }
    return returns.Expected(key=key, **(values | changes))


def outcome(text, *receipts, encoding="utf-8"):
    found, problems = returns.match(returns.read(text.encode(encoding)), receipts or (expected(),))
    return {item.key: item.protocol for item in found}, [(item.line, item.reason) for item in problems]


ECHO = f"04/05/2026;R01.001.001;225;250,00;;Consulta;PF;{PATIENT_CPF};{PATIENT_CPF};;;;;S;{DOCTOR_CPF};"


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        (
            f"Número do Recibo;Data;Valor;CPF do Beneficiário\n529.111.26.00001;04/05/2026;250,00;{PATIENT_CPF}\n",
            "utf-8",
        ),
        (
            "Relação de recibos\nData;Valor;CPF;Nº Recibo\n04/05/2026;R$ 250,00;111.444.777-35;529.111.26.00001\n",
            "cp1252",
        ),
        (f"\ufeffvalor\tdata\trecibo\tcpf\n250.00\t2026-05-04 10:30\t529.111.26.00001\t{PATIENT_CPF}\n", "utf-8"),
        (f'Data,Valor,Recibo,CPF\n04/05/2026,"250,00",529.111.26.00001,{PATIENT_CPF}\n', "utf-8"),
        (f"{ECHO}529.111.26.00001\n", "utf-8"),
        (f"529.111.26.00001;{ECHO}\n", "utf-16"),
    ],
)
def test_the_number_is_read_in_any_order_encoding_and_separator(text, encoding):
    assert outcome(text, encoding=encoding) == ({"a": "529.111.26.00001"}, [])


@pytest.mark.parametrize(
    "line",
    [
        f"529.111.26.00001;05/05/2026;250,00;{PATIENT_CPF}",  # Another day.
        f"529.111.26.00001;04/05/2026;251,00;{PATIENT_CPF}",  # Another amount.
        f"529.111.26.00001;04/05/2026;250,00;{PAYER_CPF}",  # Another person.
        "529.111.26.00001;04/05/2026;250,00;",  # Nobody to tell it by.
    ],
)
def test_a_line_that_differs_in_anything_belongs_to_no_receipt(line):
    assert outcome(f"Número do recibo;Data;Valor;CPF\n{line}\n") == ({}, [(2, "no_receipt")])


def test_the_payer_and_the_beneficiary_tell_two_receipts_apart():
    receipts = (
        expected("own", payer_cpf=PAYER_CPF, beneficiary_cpf=PAYER_CPF),
        expected("child", payer_cpf=PAYER_CPF, beneficiary_cpf=PATIENT_CPF),
        expected("back", payer_cpf=PATIENT_CPF, beneficiary_cpf=PAYER_CPF),
    )
    header = "Recibo;Data;Valor;Pagador;Beneficiário\n"
    lines = (
        f"529.111.26.00001;04/05/2026;250,00;{PAYER_CPF};{PATIENT_CPF}\n"
        f"529.111.26.00002;04/05/2026;250,00;{PAYER_CPF};{PAYER_CPF}\n"
        f"529.111.26.00003;04/05/2026;250,00;{PATIENT_CPF};{PAYER_CPF}\n"
    )
    assert outcome(header + lines, *receipts) == (
        {"child": "529.111.26.00001", "own": "529.111.26.00002", "back": "529.111.26.00003"},
        [],
    )
    # With one CPF only, the list does not say which of them it is: nothing is guessed.
    one = f"Recibo;Data;Valor;CPF\n529.111.26.00001;04/05/2026;250,00;{PAYER_CPF}\n"
    assert outcome(one, *receipts) == ({}, [(2, "ambiguous")])


def test_two_equal_payments_take_one_number_each_by_the_description_when_it_is_there():
    receipts = (expected("first", description="Consulta"), expected("second", description="Retorno; pago"))
    lines = f"529.111.26.00001;04/05/2026;250,00;{PATIENT_CPF};Retorno, pago\n529.111.26.00002;04/05/2026;250,00;{PATIENT_CPF};Consulta\n"
    assert outcome(f"Recibo;Data;Valor;CPF;Descrição\n{lines}", *receipts) == (
        {"second": "529.111.26.00001", "first": "529.111.26.00002"},
        [],
    )
    plain = f"529.111.26.00001;04/05/2026;250,00;{PATIENT_CPF}\n529.111.26.00002;04/05/2026;250,00;{PATIENT_CPF}\n529.111.26.00003;04/05/2026;250,00;{PATIENT_CPF}\n"
    assert outcome(f"Recibo;Data;Valor;CPF\n{plain}", *receipts) == (
        {"first": "529.111.26.00001", "second": "529.111.26.00002"},
        [(4, "no_receipt")],
    )


@pytest.mark.parametrize("day", ["01/01/0001", "31/12/9999", "31/02/2026", "9999-12-31"])
def test_a_day_no_receipt_has_is_not_read(day):
    (row,) = returns.read(f"529.111.26.00001;{day};250,00;{PATIENT_CPF}\n".encode())
    assert row.days == ()


def test_a_missing_or_repeated_number_is_left_out():
    lines = f";04/05/2026;250,00;{PATIENT_CPF}\n529.111.26.00001;04/05/2026;250,00;{PATIENT_CPF}\n529.111.26.00001;04/05/2026;250,00;{PATIENT_CPF}\n"
    assert outcome(f"Recibo;Data;Valor;CPF\n{lines}") == (
        {},
        [(2, "no_number"), (3, "repeated_number"), (4, "repeated_number")],
    )


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty"),
        (b"Recibo;Data;Valor\n", "empty"),
        (b"%PDF-1.7 ...", "not_csv"),
        (b"PK\x03\x04...", "not_csv"),
        (b"a;b\x00c", "not_csv"),
        (b"x" * (returns.MAX_BYTES + 1), "too_large"),
        (b"529.111.26.00001;04/05/2026\n" * (returns.MAX_LINES + 1), "too_large"),
    ],
)
def test_a_file_that_is_not_the_list_is_refused_with_the_reason(data, code):
    with pytest.raises(returns.UnreadableReturn) as refused:
        returns.read(data)
    assert refused.value.code == code


def test_the_number_is_only_what_the_receita_writes():
    assert returns.receipt_number(" 315.231.25.00001 ") == "315.231.25.00001"
    # A spreadsheet took the points, and the zero of the start.
    assert returns.receipt_number("3152312500001") == "315.231.25.00001"
    assert returns.receipt_number("629842400001") == "062.984.24.00001"
    for other in ("", "1", "RS-1", DOCTOR_CPF, "529.982.247-25", "04/05/2026", "250,00", "315.231.2025.00001"):
        assert returns.receipt_number(other) == ""


def test_the_batch_file_itself_has_no_number():
    with pytest.raises(returns.UnreadableReturn) as refused:
        outcome(f"{ECHO}\n")
    assert refused.value.code == "no_number"
    # Two numbers in a line: which one is the receipt's is not guessed.
    text = f"529.111.26.00001;{ECHO}529.111.26.00002\n529.111.26.00003;05/05/2026;1,00;{PATIENT_CPF}\n"
    assert outcome(text) == ({}, [(1, "no_number"), (2, "no_receipt")])


# ---------------------------------------------------------------- from the batch to the issued receipt


def sent(scenario, patients):
    """The batch of the payments of ``patients``; returns its file and the payments."""
    scenario.configure()
    payments = [scenario.pay(scenario.patient(cpf=cpf, name=name)) for cpf, name in patients]
    scenario.review()
    year = timezone.localtime(_receipts(scenario)[0].paid_at).year
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        made = HealthReceiptService().export_batch(actor=doctor, professional_id=scenario.professional.sysid, year=year)
    return made, payments


def answer(made, *, skip=0) -> bytes:
    """What the Carnê-Leão Web could give back: the lines of the batch with a number each."""
    lines = made.content.splitlines()[skip:]
    header = ";".join(["Data", *["Coluna"] * 14, "Registro", "Número do recibo"])
    return "\n".join([header, *(f"{line};529.111.26.{index:05d}" for index, line in enumerate(lines, 1))]).encode()


PEOPLE = ((PATIENT_CPF, "Maria Paciente"), (PAYER_CPF, "João Paciente"))


def test_the_list_issues_every_receipt_of_the_batch_at_once(scenario):
    made, _payments = sent(scenario, PEOPLE)
    service = HealthReceiptService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        reading = service.read_return(actor=doctor, data=answer(made))
        assert (len(reading.matches), reading.problems, reading.registered, reading.missing) == (2, (), 0, ())
    assert {row.status for row in _receipts(scenario)} == {"sent"}  # Reading writes nothing.
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        entries = tuple(ReturnEntry(i.receipt.sysid, i.protocol, i.receipt.revision) for i in reading.matches)
        assert service.register_return(actor=doctor, entries=entries) == 2
        again = service.read_return(actor=doctor, data=answer(made))
        assert (again.matches, again.problems, again.registered) == ((), (), 2)
        with pytest.raises(Conflict):
            service.register_return(actor=doctor, entries=entries)
    assert {(row.status, row.protocol) for row in _receipts(scenario)} == {
        ("issued", "529.111.26.00001"),
        ("issued", "529.111.26.00002"),
    }


def test_the_receipts_the_list_does_not_bring_keep_waiting(scenario):
    made, _payments = sent(scenario, PEOPLE)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        reading = HealthReceiptService().read_return(actor=doctor, data=answer(made, skip=1))
    assert (len(reading.matches), len(reading.missing)) == (1, 1)


def test_one_receipt_that_changed_stops_the_whole_list(scenario):
    made, _payments = sent(scenario, PEOPLE)
    service = HealthReceiptService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        first, second = service.read_return(actor=doctor, data=answer(made)).matches
        good = ReturnEntry(first.receipt.sysid, first.protocol, first.receipt.revision)
        for wrong, error in (
            (ReturnEntry(second.receipt.sysid, second.protocol, second.receipt.revision + 1), Conflict),
            (ReturnEntry(second.receipt.sysid, first.protocol, second.receipt.revision), InvalidInput),
            (ReturnEntry(second.receipt.sysid, " ", second.receipt.revision), InvalidInput),
        ):
            with pytest.raises(error):
                service.register_return(actor=doctor, entries=(good, wrong))
        with pytest.raises(InvalidInput):
            service.register_return(actor=doctor, entries=())
        service.register_return(actor=doctor, entries=(good,))
        taken = ReturnEntry(second.receipt.sysid, first.protocol, second.receipt.revision)
        with pytest.raises(Conflict) as used:
            service.register_return(actor=doctor, entries=(taken,))
    assert used.value.code == "number_used"


def test_a_payment_reversed_after_the_batch_keeps_the_number_and_waits_for_the_cancellation(scenario):
    made, (payment, _other) = sent(scenario, PEOPLE)
    _reverse(scenario, payment)
    service = HealthReceiptService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        reading = service.read_return(actor=doctor, data=answer(made))
        entries = tuple(ReturnEntry(i.receipt.sysid, i.protocol, i.receipt.revision) for i in reading.matches)
        assert service.register_return(actor=doctor, entries=entries) == 2
    (reversed_one,) = _receipts(scenario, statuses=("cancel_pending",))
    assert reversed_one.payment_id == payment.sysid and reversed_one.protocol


def test_only_who_registers_the_issuance_uses_the_list(scenario):
    made, _payments = sent(scenario, PEOPLE[:1])
    service, data = HealthReceiptService(), answer(made)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        (item,) = service.read_return(actor=doctor, data=data).matches
    entries = (ReturnEntry(item.receipt.sysid, item.protocol, item.receipt.revision),)
    bruno, _professional = scenario.second_professional()
    with scenario.clinic.as_user(bruno) as actor:
        reading = service.read_return(actor=actor, data=data)
        assert reading.matches == () and [found.reason for found in reading.problems] == ["no_receipt"]
        with pytest.raises((NotFound, Forbidden)):
            service.register_return(actor=actor, entries=entries)
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        service.read_return(actor=actor, data=data)
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor, pytest.raises(Unavailable):
        service.read_return(actor=actor, data=data)
    assert _receipts(scenario)[0].status == "sent"


def test_the_registration_of_the_settings_goes_in_the_batch_file(scenario):
    settings = scenario.configure()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        values = {
            "actor": doctor,
            "professional_id": scenario.professional.sysid,
            "enabled": True,
            "mode": "automatic",
            "starts_on": date(2025, 1, 1),
        }
        for wrong in ("X" * 16, "12;34"):
            with pytest.raises(InvalidInput):
                HealthReceiptService().configure(**values, registration=wrong, expected_revision=settings.revision)
        changed = HealthReceiptService().configure(
            **values, registration="SP123456", expected_revision=settings.revision
        )
        # Who does not say it does not erase it.
        kept = HealthReceiptService().configure(**values, expected_revision=changed.revision)
        assert kept.registration == "SP123456"
    scenario.pay(scenario.patient())
    scenario.review()
    year = timezone.localtime(_receipts(scenario)[0].paid_at).year
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        made = HealthReceiptService().export_batch(actor=doctor, professional_id=scenario.professional.sysid, year=year)
    assert made.content.rstrip("\r\n").split(";")[15] == "SP123456"


# ---------------------------------------------------------------- the pages


def upload(client, target, data):
    return client.post(target, {"file": SimpleUploadedFile("relacao.csv", data, content_type="text/csv")})


def test_the_page_checks_the_list_registers_it_and_the_payment_shows_the_number(scenario):
    made, (payment, _other) = sent(scenario, PEOPLE)
    client, target = page(scenario), url(scenario, "batch_return")
    assert target in client.get(url(scenario, "home")).content.decode()
    checked = upload(client, target, answer(made))
    text = checked.content.decode()
    assert checked.status_code == 200 and "no-store" in checked["Cache-Control"]
    assert "Maria Paciente" in text and "529.111.26.00001" in text and "Registrar 2 números" in text
    done = client.post(target, {"entries": checked.context["entries"]}, follow=True)
    assert "2 recibos com o número registrado." in done.content.decode()
    # The payment tells it too: on its charge and beside its receipt.
    organization = scenario.clinic.org_a.pk
    charge = client.get(reverse("med_finance:charge", args=(organization, payment.charge_id))).content.decode()
    assert "Recibo emitido" in charge and "529.111.26.0000" in charge
    receipt = re.search(r'href="([^"]*/med_finance/receipts/[0-9a-f-]{36}/)"', charge)
    assert receipt is not None
    shown = client.get(receipt[1]).content.decode()
    assert "Recibo emitido" in shown and "529.111.26.0000" in shown
    # The same check again finds everything registered, and an old confirmation changes nothing.
    assert "2 linhas já estavam registradas." in upload(client, target, answer(made)).content.decode()
    old = client.post(target, {"entries": checked.context["entries"]}, follow=True).content.decode()
    assert "Um dos números já está em outro recibo" in old


def test_the_page_refuses_what_it_did_not_check(scenario):
    made, _payments = sent(scenario, PEOPLE[:1])
    client, target = page(scenario), url(scenario, "batch_return")
    empty = client.post(target, {})
    assert empty.status_code == 400
    assert upload(client, target, b"529.111.26.00001;31/12/9999;250,00\n").status_code == 400
    refused = upload(client, target, b"%PDF-1.7")
    assert refused.status_code == 400 and "sem converter" in refused.content.decode()
    checked = upload(client, target, answer(made))
    # Signed for the person who checked: nobody else confirms it, nor anything changed in it.
    for other, entries in (
        (page(scenario, scenario.side.doctor), checked.context["entries"]),
        (client, checked.context["entries"] + "x"),
    ):
        assert "A conferência expirou" in other.post(target, {"entries": entries}, follow=True).content.decode()
    assert page(scenario, scenario.side.reception).get(target).status_code == 404
    assert _receipts(scenario)[0].status == "sent"
