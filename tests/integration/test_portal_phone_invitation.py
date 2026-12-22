"""The portal invitation by the registry's phone (#191): by WhatsApp through Mensagens, admitted by the code.

The core sends the link and, on the invitation page, the one-time code through the portal's phone
channel; the channel hands them to ``MessagesService.send_access``, which sends by the clinic's
WhatsApp (a double here) and keeps neither the number, nor the link, nor the code.
"""

from __future__ import annotations

import re

import pytest
from django.test import Client

from applications.med_messages import backends
from applications.med_messages.models import Message
from applications.med_messages.service_api import MessagesService
from applications.med_messages.tests.scenario import FakeBackend
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_portal.models import PortalLink
from applications.med_portal.service_api import PortalService, e164
from applications.med_portal.tests import scenario
from skeleton.service_api import InvalidInput

PHONE = "(11) 91234-5678"
E164 = "+5511912345678"
PURPOSE = "med_patients.contact"
INVITE_PATH = re.compile(r"/portal/invite/[0-9a-f-]+/[A-Za-z0-9_-]+/")


@pytest.fixture
def phone(clinic, settings):
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    ready = scenario.build(clinic)
    clinic.activate("med_messages")
    side = clinic.a
    with clinic.as_user(side.admin) as admin:
        MessagesService().setup(actor=admin, reader_group_ids=(side.groups["reception"],), idempotency_key="center")
    with clinic.as_user(side.reception) as actor:
        patient = PatientService().create(actor=actor, data=PatientInput(full_name="José Telefone", phone=PHONE))
        PatientService().grant_consent(
            actor=actor, patient_id=patient.sysid, purpose=PURPOSE, collected_via="paper", idempotency_key="consent"
        )
    with backends.override("whatsapp", FakeBackend()) as whatsapp:
        yield ready, patient, whatsapp


def invite(ready, patient, capture, **kwargs):
    with capture(execute=True), ready.clinic.as_user(ready.side.reception) as actor:
        return PortalService().invite(
            actor=actor,
            patient_id=patient.sysid,
            recipient="patient",
            idempotency_key="phone",
            channel="phone",
            **kwargs,
        )


def test_the_number_of_the_registry_in_e164():
    assert (e164(PHONE), e164("+351 912 345 678"), e164(""), e164("0800")) == (E164, "+351912345678", "", "")


def test_the_invitation_and_the_code_go_by_whatsapp_and_only_who_confirms_is_admitted(
    phone, django_capture_on_commit_callbacks
):
    ready, patient, whatsapp = phone
    link = invite(ready, patient, django_capture_on_commit_callbacks)
    assert link.channel == "phone" and link.status == "invited"
    (first,) = whatsapp.sent
    assert first.to == E164 and first.template == "med_portal_phone_invitation"
    (url,) = first.variables
    path = INVITE_PATH.search(url).group(0)
    person = ready.person("jose@pessoa.example.test")
    client = Client()
    client.force_login(person)
    page = client.get(path).content.decode()
    assert "5678" in page and "91234" not in page
    # A refused code asks again on the same page (Skeleton 0.42) and admits nobody.
    assert client.post(path, {"action": "confirm", "code": "000000"}).status_code == 200
    with ready.clinic.as_user(ready.side.reception):
        assert PortalLink.objects.get(pk=link.sysid).status == PortalLink.Status.INVITED
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(path, {"action": "send"}).status_code == 200
    code_message = whatsapp.sent[-1]
    assert code_message.template == "med_portal_phone_code" and code_message.to == E164
    (code,) = code_message.variables
    assert re.fullmatch(r"[0-9]{6}", code)
    response = client.post(path, {"action": "confirm", "code": code})
    assert response.status_code == 200
    with ready.clinic.as_user(ready.side.reception):
        row = PortalLink.objects.get(pk=link.sysid)
        assert row.status == PortalLink.Status.ACTIVE
        kept = list(Message.objects.filter(patient_id=patient.sysid).values_list("kind", "status", "channel"))
        texts = repr(list(Message.objects.filter(patient_id=patient.sysid).values()))
    assert sorted(kept) == [
        ("med_portal.phone_code", "sent", "whatsapp"),
        ("med_portal.phone_invitation", "sent", "whatsapp"),
    ]
    assert E164 not in texts and "91234" not in texts and code not in texts and url not in texts


def test_without_mensagens_or_a_phone_the_invitation_is_refused(phone, django_capture_on_commit_callbacks):
    ready, patient, _whatsapp = phone
    with ready.clinic.as_user(ready.side.reception) as actor:
        with pytest.raises(InvalidInput):
            PortalService().invite(
                actor=actor, patient_id=ready.child.sysid, recipient="patient", idempotency_key="x", channel="phone"
            )
        with pytest.raises(InvalidInput):
            PortalService().invite(
                actor=actor, patient_id=patient.sysid, recipient="patient", idempotency_key="y", channel="fax"
            )
    ready.clinic.deactivate("med_messages", ready.clinic.org_a)
    with ready.clinic.as_user(ready.side.reception) as actor, pytest.raises(InvalidInput):
        PortalService().invite(
            actor=actor, patient_id=patient.sysid, recipient="patient", idempotency_key="z", channel="phone"
        )
