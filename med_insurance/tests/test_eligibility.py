"""The eligibility of the appointment's card at the operator's TISS webservice, with a double (#111, ADR 6)."""

from __future__ import annotations

import re
from datetime import timedelta
from unittest import mock

import pytest
from cryptography.fernet import Fernet
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

from .. import backends
from ..jobs import MAX_ATTEMPTS, STALE_AFTER
from ..models import EligibilityCheck, OperatorWebservice
from ..service_api import InsuranceService
from . import eligibility_xml as xml
from . import scenario as setup

scenario = setup.scenario
PASSWORD = "s3gredo-da-clinica"


class FakeOperator:
    """The operator's webservice: records each message and answers what the test says."""

    def __init__(self, *answers):
        self.answers = list(answers) or [backends.Answer(200, xml.answer())]
        self.messages = []

    def eligibility(self, *, url, message):
        self.messages.append((url, message))
        found = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(found, Exception):
            raise found
        return found


@pytest.fixture
def ready(scenario, settings):
    # The password is an AppSecretField: ciphered with the apps' keyring of the deployment.
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    operator = scenario.priced()
    scenario.billing()
    scenario.webservice(operator)
    return scenario


def retry_later(hours=2):
    """Run the jobs the core put back after an ``Unavailable``, ``hours`` from now (each retry later than the last)."""
    later = timezone.now() + timedelta(hours=hours)
    with mock.patch("django.utils.timezone.now", return_value=later):
        run_pending_jobs()


def page(scenario, appointment, user=None):
    client = Client()
    client.force_login(user or scenario.side.reception)
    url = reverse("med_scheduling:appointment", args=(scenario.clinic.org_a.pk, appointment.sysid))
    return client, client.get(url).content.decode()


def test_the_eligibility_appears_at_the_appointment(ready):
    appointment = ready.book()
    client, text = page(ready, appointment)
    assert "Elegibilidade do convênio" in text and "Consultar elegibilidade" in text
    url = reverse("med_insurance:check_eligibility", args=(ready.clinic.org_a.pk, appointment.sysid))
    double = FakeOperator()
    with backends.override(double):
        # As a browser does: the form is in a panel the core draws, with the CSRF token of the page.
        client.handler.enforce_csrf_checks = True
        fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', text[text.index(url) :].split("</form>")[0]))
        response = client.post(url, fields, follow=True)
        assert "Consulta pedida à operadora" in response.content.decode()
        run_pending_jobs()
    latest = ready.eligibility(appointment).latest
    assert (latest.status, str(latest.card_valid_until)) == ("eligible", "2027-06-30")
    _, text = page(ready, appointment)
    assert "Elegível" in text and "Carteirinha válida até 30/06/2027" in text
    ((sent_to, message),) = double.messages
    assert sent_to == "https://tiss.saudeboa.example/ws/elegibilidade"
    body = message.decode("iso-8859-1")
    assert "<ans:numeroCarteira>0001234567890</ans:numeroCarteira>" in body
    assert "<ans:loginPrestador>clinica</ans:loginPrestador>" in body and PASSWORD not in body


def test_the_same_request_is_one_check_and_one_call(ready):
    appointment = ready.book()
    double = FakeOperator()
    with backends.override(double):
        ready.ask_eligibility(appointment, key="same")
        ready.ask_eligibility(appointment, key="same")
        run_pending_jobs()
        run_pending_jobs()
    with ready.clinic.as_system():
        assert EligibilityCheck.objects.count() == 1
    assert len(double.messages) == 1


def test_a_denied_card_shows_the_tiss_reason(ready):
    appointment = ready.book()
    with backends.override(FakeOperator(backends.Answer(200, xml.answer(eligible=False, denials=("1013",))))):
        ready.ask_eligibility(appointment)
        run_pending_jobs()
    latest = ready.eligibility(appointment).latest
    assert (latest.status, latest.reason) == ("not_eligible", "1013")
    assert latest.reason_label and latest.reason_label != "1013"  # the label of the schema's comment
    _, text = page(ready, appointment)
    assert "Não elegível" in text


def test_the_operator_offline_is_tried_again_and_then_left_without_an_answer(ready):
    appointment = ready.book()
    double = FakeOperator(Unavailable())
    with backends.override(double):
        ready.ask_eligibility(appointment)
        run_pending_jobs()
        assert ready.eligibility(appointment).latest.status == "queued"
        _, text = page(ready, appointment)
        assert "Consultando" in text
        for attempt in range(1, MAX_ATTEMPTS + 1):
            retry_later(hours=2 * attempt)
    assert len(double.messages) == MAX_ATTEMPTS  # then the core stops trying
    with mock.patch("django.utils.timezone.now", return_value=timezone.now() + STALE_AFTER + timedelta(minutes=1)):
        latest = ready.eligibility(appointment).latest
    assert (latest.status, latest.reason) == ("failed", "unavailable")
    assert latest.reason_label == "A operadora não respondeu. Tente de novo mais tarde."


def test_an_operator_error_then_an_answer(ready):
    appointment = ready.book()
    first = backends.Answer(500, xml.fault("ErroInesperadoServidor"))
    double = FakeOperator(first, backends.Answer(200, xml.answer()))
    with backends.override(double):
        ready.ask_eligibility(appointment)
        run_pending_jobs()
        retry_later()
    assert ready.eligibility(appointment).latest.status == "eligible"
    assert len(double.messages) == 2


def test_a_refused_login_is_final(ready):
    appointment = ready.book()
    double = FakeOperator(backends.Answer(500, xml.fault("LoginInvalido")))
    with backends.override(double):
        ready.ask_eligibility(appointment)
        run_pending_jobs()
        retry_later()
    latest = ready.eligibility(appointment).latest
    assert (latest.status, latest.reason) == ("failed", "refused:LoginInvalido")
    assert latest.reason_label == "A operadora recusou a consulta: login ou senha do prestador recusados."
    assert len(double.messages) == 1


def test_the_real_client_only_calls_a_declared_host(ready):
    """ADR 6: each operator's host enters the manifest by an issue after its homologation; none yet."""
    appointment = ready.book()
    with outbound_double() as double:
        ready.ask_eligibility(appointment)
        run_pending_jobs()
    assert double.requests == []
    latest = ready.eligibility(appointment).latest
    assert (latest.status, latest.reason) == ("failed", "host_not_declared")


def test_the_password_is_ciphered_and_never_shown(ready):
    with ready.as_finance() as actor:
        (operator,) = InsuranceService().operators(actor=actor)
        info = InsuranceService().webservice(actor=actor, operator_id=operator.sysid)
    assert info.has_password and PASSWORD not in repr(info)
    with ready.clinic.as_system():
        row = OperatorWebservice.objects.get()
        assert PASSWORD not in repr(row.password) and row.password.reveal() == PASSWORD
    client = Client()
    client.force_login(ready.side.finance)
    text = client.get(reverse("med_insurance:operator", args=(ready.clinic.org_a.pk, operator.sysid))).content.decode()
    assert "Webservice TISS" in text and PASSWORD not in text
    # An empty password keeps the current one.
    ready.webservice(operator, password="", login="outro")
    with ready.clinic.as_system():
        assert OperatorWebservice.objects.get().password.reveal() == PASSWORD


def test_the_webservice_is_set_only_by_who_bills(ready):
    with ready.as_finance() as actor:
        (operator,) = InsuranceService().operators(actor=actor)
    with ready.clinic.as_user(ready.side.reception) as actor:
        with pytest.raises(Forbidden):
            InsuranceService().configure_webservice(
                actor=actor,
                operator_id=operator.sysid,
                eligibility_url="https://x.example/ws",
                login="a",
                password="b",
                is_active=True,
                expected_revision=None,
            )
    for url in ("http://tiss.example/ws", "https://user:pw@tiss.example/ws", "tiss.example"):
        with pytest.raises(InvalidInput):
            ready.webservice(operator, eligibility_url=url)


def test_without_a_webservice_the_reception_is_sent_to_the_portal(scenario):
    scenario.priced()
    scenario.billing()
    appointment = scenario.book()
    panel = scenario.eligibility(appointment)
    assert (panel.blocked, panel.latest) == ("no_webservice", None)
    with pytest.raises(Conflict) as error:
        scenario.ask_eligibility(appointment)
    assert error.value.code == "no_webservice"
    _, text = page(scenario, appointment)
    assert "confira a elegibilidade no portal dela" in text and "Consultar elegibilidade" not in text


def test_a_private_visit_has_no_eligibility_panel(ready):
    appointment = ready.book("priv")
    _, text = page(ready, appointment)
    assert "Elegibilidade do convênio" not in text
    with pytest.raises(Conflict):
        ready.ask_eligibility(appointment)


def test_another_organization_sees_nothing(ready):
    appointment = ready.book()
    clinic = ready.clinic
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InsuranceService().request_eligibility(actor=actor, appointment_id=appointment.sysid, idempotency_key="b")
        with pytest.raises(NotFound):
            InsuranceService().appointment_eligibility(actor=actor, appointment_id=appointment.sysid)
