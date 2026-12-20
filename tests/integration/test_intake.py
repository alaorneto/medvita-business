from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from applications.med_intake.tests.test_automatic import link, requests
from applications.med_intake.tests.test_automatic import ready as ready
from applications.med_messages.service_api import MessagesService
from applications.med_messages.tests import scenario
from applications.med_patients.service_api import PatientService
from skeleton.testing.jobs import run_pending_jobs

whatsapp = scenario.whatsapp


def test_booking_with_messages(ready, settings, whatsapp):
    settings.SKELETON_PUBLIC_URL = "https://clinic.example.test"
    ready.clinic.activate("med_messages")
    messages = MessagesService()
    with ready.clinic.as_user(ready.a.side.admin) as actor:
        messages.setup(actor=actor, idempotency_key="messages")
        template = next(t for t in messages.templates(actor=actor) if t.kind == "med_intake.invitation")
        messages.update_template(
            actor=actor,
            template_id=template.sysid,
            name="Formulário",
            body="Responda {link}",
            whatsapp_template="intake",
            expected_revision=template.revision,
        )
    patient = ready.patient(phone="11991234567", contact_preference="whatsapp")
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        PatientService().grant_consent(
            actor=actor,
            patient_id=patient.sysid,
            purpose="med_patients.contact",
            collected_via="paper",
            idempotency_key="grant",
        )
    link(ready)
    run_pending_jobs()
    booked = ready.book(patient)
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=2)):
        outcomes = run_pending_jobs()
        assert len(requests(ready, booked)) == 1, outcomes
        assert len(whatsapp.sent) == 1, outcomes
        assert whatsapp.sent[0].text.startswith("Responda https://clinic.example.test/l/")
