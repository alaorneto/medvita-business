"""The pre-visit form in the patient portal (#47): the portal's home lists it and the person answers without the birth date.

The Pré-consulta fills the portal's slot ``med_portal.home_tasks`` by name and answers on its own
portal page (``/portal/<org>/apps/med_intake/<request>/``) through ``IntakeService.portal_answer``,
authorized by the portal's link of the patient; neither app imports the other.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.test import Client

from applications.med_intake.models import IntakeAnswer, IntakeRequest
from applications.med_intake.tests import scenario as intake_scenario
from applications.med_portal.service_api import PortalService
from applications.med_portal.tests import scenario as portal_scenario
from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.external import enable_portal
from skeleton.testing.jobs import run_pending_jobs

ready = intake_scenario.ready


@pytest.fixture
def portal(ready):
    """Organization A with the portal, a patient with a pending request and the person who entered for them."""
    clinic, side = ready.clinic, ready.a.side
    clinic.activate("med_portal")
    enable_portal(clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        PortalService().setup(actor=admin, writer_group_ids=(side.groups["reception"],), idempotency_key="portal")
    patient = ready.patient(email=portal_scenario.ADULT)
    other = ready.patient(full_name="Outra Pessoa")
    asked = ready.request(ready.book(patient))
    theirs = ready.request(ready.book(other), key="other")
    people = portal_scenario.Ready(clinic, patient, None, None, None)
    people.invite(patient)
    _address, path = people.sent_link()
    client, response = people.accept(people.person(portal_scenario.ADULT), path)
    assert response.status_code == 200
    base = f"/portal/{clinic.org_a.pk}/apps/med_intake/"
    return SimpleNamespace(
        ready=ready,
        people=people,
        client=client,
        patient=patient,
        asked=asked.request,
        theirs=theirs.request,
        url=f"{base}{asked.request.sysid}/",
        other_url=f"{base}{theirs.request.sysid}/",
    )


def test_the_home_lists_the_form_and_the_person_answers_it_without_the_birth_date(portal):
    keys = portal.ready.a.keys
    home = portal.people.home(portal.client).content.decode()
    assert "O que falta fazer" in home and "Responder a pré-consulta: Curta" in home and portal.url in home
    assert portal.other_url not in home and "Outra Pessoa" not in home
    first = portal.client.get(portal.url)
    page = first.content.decode()
    assert first.status_code == 200 and "Hábitos" in page and "birth_date" not in page
    assert "informe o código da consulta" in page and "Falar com a clínica" not in page  # No phone nor address yet.
    with portal.ready.clinic.as_user(portal.ready.a.side.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin, changes=(("phone", "1133334444"),), expected_revision=practice.revision
        )
    page = portal.client.get(portal.url).content.decode()
    assert "tel:1133334444" in page and page.index("informe o código") < page.index("tel:1133334444")
    step = portal.client.post(
        portal.url, {"step": "section", "section": keys["habits"], keys["smokes"]: "yes", keys["count"]: "12"}
    )
    assert step.status_code == 200 and "Alergias" in step.content.decode()
    allergy = keys["allergies"]
    review = portal.client.post(
        portal.url,
        {
            "step": "section",
            "section": keys["allergies_section"],
            f"{allergy}__1__substance": "Dipirona",
            f"{allergy}__1__reaction": "Urticária",
        },
    )
    assert review.status_code == 200 and "Confira antes de enviar" in review.content.decode()
    done = portal.client.post(portal.url, {"step": "submit"})
    assert done.status_code == 200 and "Respostas enviadas" in done.content.decode()
    run_pending_jobs()
    with portal.ready.clinic.as_system(portal.ready.a.side.organization):
        row = IntakeRequest.objects.get(pk=portal.asked.sysid)
        sealed = IntakeAnswer.objects.get(request=row)
    assert (row.status, row.draft, row.link_id) == ("answered", {}, None)
    assert sealed.is_sealed and sealed.sealed_by == portal.patient.sysid
    assert sealed.answers[keys["smokes"]] == "yes"
    assert "Responder a pré-consulta" not in portal.people.home(portal.client).content.decode()
    assert portal.client.get(portal.url).status_code == 404


def test_a_step_with_errors_saves_nothing(portal):
    keys = portal.ready.a.keys
    wrong = portal.client.post(portal.url, {"step": "section", "section": keys["habits"], keys["smokes"]: "yes"})
    assert wrong.status_code == 400
    with portal.ready.clinic.as_system(portal.ready.a.side.organization):
        assert IntakeRequest.objects.get(pk=portal.asked.sysid).draft == {}


def test_another_patients_request_a_member_and_a_closed_request_get_a_missing_page(portal):
    assert portal.client.get(portal.other_url).status_code == 404
    assert portal.client.post(portal.other_url, {"step": "submit"}).status_code == 404
    member = Client()
    member.force_login(portal.ready.a.side.reception)
    assert member.get(portal.url).status_code == 404
    with portal.ready.clinic.as_system(portal.ready.a.side.organization):
        IntakeRequest.objects.filter(pk=portal.asked.sysid).update(status=IntakeRequest.Status.CANCELLED)
    assert portal.client.get(portal.url).status_code == 404
    assert "Responder a pré-consulta" not in portal.people.home(portal.client).content.decode()
