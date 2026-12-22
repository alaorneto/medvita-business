"""An app of another repository in the patient portal (#227): its page as a card, and what is left to do there.

The reference app plays the part of an add-on (the nutrition's meal plan and shopping list, say): it
fills ``med_portal.home_links`` and ``med_portal.home_tasks`` by name, with a page of its own in
``runtime.portal_urls``, and neither app imports the other.
"""

from __future__ import annotations

import pytest

from applications.med_patients.service_api import GuardianInput, PatientService
from applications.med_portal.tests import scenario
from skeleton.testing.external import grant_external_access
from skeleton.testing.slots import isolated_slots, resolve_slot_for

LINKS, TASKS = "med_portal.home_links", "med_portal.home_tasks"


@pytest.fixture
def ready(clinic):
    clinic.activate("med_business_example")
    return scenario.build(clinic)


def enter(ready, patient, recipient, email, **extra):
    ready.invite(patient, recipient, **extra)
    user = ready.person(email)
    client, response = ready.accept(user, ready.sent_link()[1])
    assert response.status_code == 200
    return user, client


def test_the_add_on_offers_its_pages_and_its_task_on_the_home(ready):
    clinic = ready.clinic
    _user, client = enter(ready, ready.adult, "patient", scenario.ADULT)
    base = f"/portal/{clinic.org_a.pk}/apps/med_business_example/"
    home = ready.home(client).content.decode()
    assert "Meu material" in home and "O que a clínica preparou" in home and f'href="{base}"' in home
    assert "Minha lista" in home and f'href="{base}lista/"' in home
    assert "O que falta fazer" in home and "Ler o material novo" in home
    assert client.get(base).content == b"Material"
    # Off in the organization, the card, the task and the page go together.
    clinic.deactivate("med_business_example", clinic.org_a)
    home = ready.home(client).content.decode()
    assert "Meu material" not in home and "Ler o material novo" not in home and client.get(base).status_code == 404


def test_the_companion_sees_only_what_was_authorized(ready):
    """The scope is the add-on's to ask: a companion of the agenda gets neither the card nor the task."""
    with ready.clinic.as_user(ready.side.reception) as actor:
        guardian = PatientService().add_guardian(
            actor=actor,
            patient_id=ready.adult.sysid,
            data=GuardianInput(name="Carlos Lima", relationship="spouse", email="carlos@paciente.example.test"),
        )
    recipient, email = str(guardian.sysid), "carlos@paciente.example.test"
    _user, client = enter(ready, ready.adult, recipient, email, scopes=("appointments",))
    home = ready.home(client).content.decode()
    assert "Você acompanha este paciente." in home
    assert "Meu material" not in home and "Ler o material novo" not in home


def test_a_failing_add_on_never_takes_the_home_down(ready):
    from dataclasses import replace

    from skeleton.system import slots

    def broken(**_kwargs):
        raise RuntimeError("add-on")

    _user, client = enter(ready, ready.adult, "patient", scenario.ADULT)
    with isolated_slots():
        name = "med_business_example.reading"
        slots._contributions[name] = replace(slots._contributions[name], context=broken)
        page = ready.home(client)
    assert page.status_code == 200 and "Meu material" in page.content.decode()
    assert "Ler o material novo" not in page.content.decode()


def test_who_has_no_patient_gets_nothing_from_the_slots(ready):
    outsider = ready.person("estranho@paciente.example.test")
    grant_external_access(ready.clinic.org_a, outsider, app_label="med_portal")
    for slot in (LINKS, TASKS):
        organization = ready.clinic.org_a
        assert resolve_slot_for(slot, actor=outsider, organization=organization, organization_id=organization.pk) == ()
