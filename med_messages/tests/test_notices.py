"""The clinic's notices (#184): other apps' notices that Medvita Core hands to this app for WhatsApp.

The asking app calls ``PatientService.send_notice``; the test calls it the same way, as the reception,
and never imports ``med_messages.notices``: the registration in ``ready()`` is what is under test.
"""

from __future__ import annotations

import pytest

from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, InvalidInput, Unavailable
from skeleton.testing.jobs import run_pending_jobs

from ..models import Message, MessageTemplate
from ..service_api import MessagesService
from . import scenario
from .scenario import PHONE, PURPOSE

ready = scenario.ready
whatsapp = scenario.whatsapp


@pytest.fixture(autouse=True)
def keyring(settings):
    """The deployment's keyring of the apps' secrets, which ciphers the notice's text."""
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]


NOTICE = "med_messages.notice"
TEXT = "Olá, Maria.\n\nA sua receita está disponível neste link até 19/01/2027:\n\nhttps://x.test/l/abc"
JOINED = "Olá, Maria. A sua receita está disponível neste link até 19/01/2027: https://x.test/l/abc"


def _send(ready, patient, *, text=TEXT, key="med_prescription:link:1"):
    with ready.clinic.as_user(ready.side.reception) as actor:
        return PatientService().send_notice(
            actor=actor, patient_id=patient.sysid, purpose=PURPOSE, text=text, idempotency_key=key
        )


def _rows(ready):
    with ready.clinic.as_user(ready.side.reception):
        return list(Message.objects.filter(kind=NOTICE))


def test_another_apps_notice_goes_by_whatsapp_and_its_text_is_wiped(ready, whatsapp):
    patient = ready.patient()
    result = _send(ready, patient)
    assert result.queued and not result.duplicate
    (row,) = _rows(ready)
    assert row.status == Message.Status.QUEUED and row.channel == "whatsapp" and row.notice_text.reveal() == TEXT

    run_pending_jobs()

    (sent,) = whatsapp.sent
    assert sent.to == PHONE and sent.template == "medvita_aviso_clinica" and sent.variables == (JOINED,)
    assert "\n" not in sent.variables[0]
    (row,) = _rows(ready)
    assert row.status == Message.Status.SENT and row.notice_text == "" and row.notice_digest
    (item,) = (item for item in ready.messages(patient) if item.kind == NOTICE)
    assert item.status == "sent"


def test_the_same_key_is_a_duplicate_and_another_text_conflicts(ready, whatsapp):
    patient = ready.patient()
    _send(ready, patient)
    run_pending_jobs()
    assert _send(ready, patient).duplicate
    with pytest.raises(Conflict) as error:
        _send(ready, patient, text="Outro texto")
    assert error.value.code == "idempotency_mismatch"
    assert len(_rows(ready)) == 1 and len(whatsapp.sent) == 1


def test_without_the_template_or_with_a_long_text_nothing_is_recorded(ready, whatsapp):
    patient = ready.patient()
    with pytest.raises(Unavailable):
        _send(ready, patient, text="x " * 1000, key="long")
    with ready.clinic.as_user(ready.side.admin):
        MessageTemplate.objects.get(kind=NOTICE).delete()
    with pytest.raises(Unavailable):
        _send(ready, patient)
    assert _rows(ready) == []
    run_pending_jobs()
    assert whatsapp.sent == []


def test_with_the_app_off_or_no_consent_nothing_goes(ready, whatsapp):
    patient = ready.patient(consent=False)
    assert _send(ready, patient).reason == "no_consent"
    other = ready.patient(full_name="João Pereira", phone="61988887777")
    ready.clinic.deactivate("med_messages", ready.clinic.org_a)
    assert _send(ready, other).reason == "no_sender"
    run_pending_jobs()
    assert whatsapp.sent == []


def test_a_notice_goes_only_through_medvita_core_and_its_template_has_only_the_text(ready):
    patient = ready.patient()
    with ready.clinic.as_user(ready.side.admin) as admin:
        templates = {row.kind: row for row in MessagesService().templates(actor=admin)}
        notice = templates[NOTICE]
        assert "{aviso}" in notice.body
        with pytest.raises(InvalidInput):
            MessagesService().update_template(
                actor=admin,
                template_id=notice.sysid,
                name=notice.name,
                body="Aviso em {data}: {aviso}",
                whatsapp_template=notice.whatsapp_template,
                expected_revision=notice.revision,
            )
        reminder = templates["med_messages.reminder"]
        with pytest.raises(InvalidInput):
            MessagesService().update_template(
                actor=admin,
                template_id=reminder.sysid,
                name=reminder.name,
                body="Consulta em {data}: {aviso}",
                whatsapp_template=reminder.whatsapp_template,
                expected_revision=reminder.revision,
            )
    with ready.clinic.as_system() as system, pytest.raises(InvalidInput):
        MessagesService().queue(actor=system, patient_id=patient.sysid, kind=NOTICE, idempotency_key="direct")
