from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from applications.med_business_example.tests import links
from applications.med_messages.service_api import LinkMessage, MessagesService, register_link_message
from applications.med_messages.tests import scenario, test_messages
from skeleton.service_api import Forbidden

ready = test_messages.ready
whatsapp = scenario.whatsapp
kind = "med_business_example.visit"


def test_registration():
    spec = LinkMessage(kind, "Visita", "Acesse {link}", "med_patients.contact")
    assert links.register(register_link_message, spec) == links.register(register_link_message, spec)
    for code, body in (
        (kind, "Outro {link}"),
        ("visit", "{link}"),
        ("med_messages.visit", "{link}"),
        ("med_business_example.other", "Sem link"),
    ):
        with pytest.raises(ValueError):
            links.register(register_link_message, LinkMessage(code, "Visita", body, spec.purpose))


def test_send_link(ready, whatsapp):
    ready.activate("med_business_example")
    links.register(register_link_message, LinkMessage(kind, "Visita", "Acesse {link}", "med_patients.contact"))
    patient = test_messages.new_patient(ready)
    service = MessagesService()
    args = dict(
        actor=None,
        patient_id=patient.sysid,
        source_ref=uuid4(),
        url="https://clinic.example.test/l/test/",
        expires_at=timezone.now() + timedelta(hours=1),
    )
    with ready.as_system():
        blocked = links.send(service, kind=kind, idempotency_key="no", **args)
        assert blocked.status == "blocked" and blocked.reason and not whatsapp.sent
        with pytest.raises(Forbidden):
            links.send(service, kind="med_business_example.unknown", idempotency_key="other", **args)
    test_messages.grant(ready, patient)
    with ready.as_system():
        sent = links.send(service, kind=kind, idempotency_key="yes", **args)
        assert sent.status == "sent"
        assert links.send(service, kind=kind, idempotency_key="yes", **args).sysid == sent.sysid
    assert len(whatsapp.sent) == 1 and whatsapp.sent[0].text == "Acesse " + args["url"]
    ready.deactivate("med_business_example", ready.org_a)
    with ready.as_system(), pytest.raises(Forbidden):
        links.send(service, kind=kind, idempotency_key="off", **args)
