"""Messages to patients (#87): every message is decided by the channel and the contact consent of Medvita Core.

``clinic.as_system`` is the context the send job and the event consumers run in (``actor=None``).
Nothing here calls a provider: the send is #88's.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from ..service_api import MessagesService

APP_DIR = Path(__file__).resolve().parents[1]
PURPOSE = "med_patients.contact"
PHONE = "61999990000"
EMAIL = "cida@example.test"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)", re.IGNORECASE)
UNSAFE = re.compile(r"\sstyle=|\son[a-z]+=", re.IGNORECASE)


@pytest.fixture
def ready(clinic):
    """Organization A with the registry and the message center; B has the app but no center."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_messages")
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        MessagesService().setup(
            actor=admin,
            reader_group_ids=(groups["reception"], groups["professionals"], groups["physicians"]),
            idempotency_key="center",
        )
    return clinic


def new_patient(clinic, **values):
    values.setdefault("full_name", "Maria Aparecida da Silva")
    values.setdefault("phone", PHONE)
    values.setdefault("email", EMAIL)
    values.setdefault("contact_preference", "whatsapp")
    with clinic.as_user(clinic.a.reception) as actor:
        return PatientService().create(actor=actor, data=PatientInput(**values))


def grant(clinic, patient):
    with clinic.as_user(clinic.a.reception) as actor:
        return PatientService().grant_consent(
            actor=actor,
            patient_id=patient.sysid,
            purpose=PURPOSE,
            collected_via="paper",
            idempotency_key=f"grant-{patient.sysid}",
        )


def revoke(clinic, consent):
    with clinic.as_user(clinic.a.reception) as actor:
        return PatientService().revoke_consent(
            actor=actor, consent_id=consent.sysid, expected_revision=consent.revision
        )


def queue(clinic, patient, key, kind="med_messages.reminder", organization=None):
    with clinic.as_system(organization) as system:
        return MessagesService().queue(actor=system, patient_id=patient.sysid, kind=kind, idempotency_key=key)


def recheck(clinic, message):
    with clinic.as_system() as system:
        return MessagesService().recheck(actor=system, message_id=message.sysid)


def history(clinic, user, patient):
    with clinic.as_user(user) as actor:
        return MessagesService().patient_messages(actor=actor, patient_id=patient.sysid)


# ---------------------------------------------------------------- consent and channel


def test_without_consent_nothing_is_queued(ready):
    """Acceptance (#87): without the contact consent the message is recorded as not sent, with no channel."""
    message = queue(ready, new_patient(ready), "m1")
    assert (message.status, message.reason, message.channel, message.purpose) == ("blocked", "no_consent", "", PURPOSE)


def test_with_consent_the_message_goes_by_the_preferred_channel(ready, subtests):
    for preference, channel in (("whatsapp", "whatsapp"), ("email", "email"), ("phone", "phone")):
        with subtests.test(preference=preference):
            patient = new_patient(ready, contact_preference=preference)
            grant(ready, patient)
            message = queue(ready, patient, f"m-{preference}")
            assert (message.status, message.channel, message.reason) == ("queued", channel, "")


def test_without_a_contact_for_the_preferred_channel_nothing_is_queued(ready):
    patient = new_patient(ready, email="", contact_preference="email")
    grant(ready, patient)
    message = queue(ready, patient, "m1")
    assert (message.status, message.reason, message.channel) == ("blocked", "no_channel", "")


def test_revoking_holds_for_the_next_messages_and_the_queued_ones(ready):
    """Acceptance (#87): the revocation applies to the following sends, including one already in the queue."""
    patient = new_patient(ready)
    consent = grant(ready, patient)
    queued = queue(ready, patient, "before")
    assert queued.status == "queued"
    revoke(ready, consent)
    after = queue(ready, patient, "after")
    assert (after.status, after.reason) == ("blocked", "no_consent")
    rechecked = recheck(ready, queued)
    assert (rechecked.sysid, rechecked.status, rechecked.reason) == (queued.sysid, "blocked", "no_consent")


def test_a_new_preferred_channel_holds_for_a_queued_message(ready):
    patient = new_patient(ready)
    grant(ready, patient)
    queued = queue(ready, patient, "m1")
    with ready.as_user(ready.a.reception) as actor:
        current = PatientService().get(actor=actor, patient_id=patient.sysid)
        PatientService().update(
            actor=actor,
            patient_id=patient.sysid,
            changes=(("contact_preference", "email"),),
            expected_revision=current.revision,
        )
    rechecked = recheck(ready, queued)
    assert (rechecked.status, rechecked.channel) == ("queued", "email")


def test_a_message_that_is_not_queued_is_not_decided_again(ready):
    patient = new_patient(ready)
    blocked = queue(ready, patient, "m1")
    grant(ready, patient)
    assert recheck(ready, blocked).status == "blocked"


def test_the_same_key_returns_the_same_message_without_deciding_again(ready):
    patient = new_patient(ready)
    first = queue(ready, patient, "m1")
    grant(ready, patient)
    again = queue(ready, patient, "m1")
    assert (again.sysid, again.status) == (first.sysid, "blocked")


# ---------------------------------------------------------------- who queues


def test_a_person_never_queues_nor_rechecks(ready, subtests):
    patient = new_patient(ready)
    message = queue(ready, patient, "m1")
    for role in ("admin", "reception"):
        with subtests.test(role=role), ready.as_user(getattr(ready.a, role)) as actor:
            with pytest.raises(Forbidden):
                MessagesService().queue(
                    actor=actor, patient_id=patient.sysid, kind="med_messages.reminder", idempotency_key="x"
                )
            with pytest.raises(Forbidden):
                MessagesService().recheck(actor=actor, message_id=message.sysid)


def test_queue_refuses_an_unknown_kind_a_bad_key_another_organization_and_no_center(ready, subtests):
    patient = new_patient(ready)
    with subtests.test("kind"), pytest.raises(InvalidInput):
        queue(ready, patient, "m1", kind="med_messages.unknown")
    with subtests.test("key"), pytest.raises(InvalidInput):
        queue(ready, patient, "chave com espaço")
    with subtests.test("organization"), ready.as_system(ready.org_b), pytest.raises((NotFound, Conflict)):
        MessagesService().queue(
            actor=None, patient_id=patient.sysid, kind="med_messages.reminder", idempotency_key="m2"
        )
    with subtests.test("recheck in another organization"):
        message = queue(ready, patient, "m3")
        with ready.as_system(ready.org_b), pytest.raises(NotFound):
            MessagesService().recheck(actor=None, message_id=message.sysid)


def test_queue_without_the_center_is_a_conflict(ready):
    with ready.as_user(ready.b.admin, ready.org_b) as admin:
        PatientService().setup(
            actor=admin, name="Pacientes", writer_group_ids=(ready.b.groups["reception"],), idempotency_key="p"
        )
    with ready.as_user(ready.b.reception, ready.org_b) as actor:
        patient = PatientService().create(actor=actor, data=PatientInput(full_name="Bia Souza", phone=PHONE))
    with ready.as_system(ready.org_b), pytest.raises(Conflict) as error:
        MessagesService().queue(
            actor=None, patient_id=patient.sysid, kind="med_messages.reminder", idempotency_key="m1"
        )
    assert error.value.code == "not_set_up"


def test_setup_is_idempotent_and_happens_once(ready):
    with ready.as_user(ready.a.admin) as admin:
        assert MessagesService().setup(actor=admin, idempotency_key="center").name == "Mensagens"
        with pytest.raises(Conflict) as error:
            MessagesService().setup(actor=admin, idempotency_key="other")
        assert error.value.code == "already_set_up"
    with ready.as_user(ready.a.reception) as actor, pytest.raises(Forbidden):
        MessagesService().setup(actor=actor, idempotency_key="center")


# ---------------------------------------------------------------- history and tab


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def tab_url(clinic, patient, organization=None):
    return reverse("med_messages:patient", args=((organization or clinic.org_a).pk, patient.sysid))


def test_pages_use_only_the_services():
    source = (APP_DIR / "views.py").read_text(encoding="utf-8")
    assert ".objects" not in source and "authorized_queryset" not in source


def test_the_tab_shows_the_history_without_the_contact(ready):
    patient = new_patient(ready)
    queue(ready, patient, "m1")
    grant(ready, patient)
    queue(ready, patient, "m2", kind="med_messages.confirmation")
    assert [row.status for row in history(ready, ready.a.doctor, patient)] == ["queued", "blocked"]
    with ready.as_user(ready.a.reception) as actor:
        tabs = PatientService().page_tabs(actor=actor, patient_id=patient.sysid)
    assert "med_messages.history" in [tab.code for tab in tabs]
    response = client_for(ready.a.reception).get(tab_url(ready, patient))
    assert response.status_code == 200
    html = response.content.decode()
    assert not INLINE_SCRIPT.search(html) and not UNSAFE.search(html)
    for text in ("Lembrete da consulta", "Confirmação da consulta", "Não enviada", "Sem consentimento de contato"):
        assert text in html
    assert PHONE not in html and EMAIL not in html


def test_the_tab_is_hidden_from_who_does_not_read_the_center(ready):
    patient = new_patient(ready)
    queue(ready, patient, "m1")
    # The finance reads the registry, not the center: no tab, no page, no history.
    with ready.as_user(ready.a.finance) as actor:
        tabs = PatientService().page_tabs(actor=actor, patient_id=patient.sysid)
        with pytest.raises(NotFound):
            MessagesService().patient_messages(actor=actor, patient_id=patient.sysid)
    assert "med_messages.history" not in [tab.code for tab in tabs]
    assert client_for(ready.a.finance).get(tab_url(ready, patient)).status_code == 404
    outsider = client_for(ready.b.reception)
    assert outsider.get(tab_url(ready, patient, ready.org_b)).status_code == 404


def test_the_data_subject_report_counts_the_messages(ready):
    patient = new_patient(ready)
    queue(ready, patient, "m1")
    queue(ready, patient, "m2")
    from ..integration import patient_data

    with ready.as_user(ready.a.reception) as actor:
        assert patient_data(actor=actor, patient_id=patient.sysid) == (("Mensagens: Não enviada", "2"),)
    with ready.as_user(ready.a.finance) as actor:
        assert patient_data(actor=actor, patient_id=patient.sysid) == ()
