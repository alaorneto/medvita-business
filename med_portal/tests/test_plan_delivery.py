"""What the portal says where the nutrition add-on hands a meal plan over: the slot ``med_nutrition.plan_delivery`` (#227).

The add-on is in another repository, so the example app of the tests stands for it with a slot of the same
contract: a ``notice`` with the patient as the subject. The portal fills the real one by name, with no
dependency on the add-on.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_patients.service_api import GuardianInput, PatientService
from skeleton.system.slots import Slot, contribute, declare_slot
from skeleton.testing.slots import isolated_slots, render_slot_for

from ..integration import contributions
from ..models import PortalLink
from . import scenario

ready = scenario.ready
OWNER = "med_business_example"
SLOT = f"{OWNER}.plan_delivery"


def contribution():
    (found,) = [item for item in contributions() if item.name == "med_portal.plan_delivery"]
    return found


@pytest.fixture(autouse=True)
def delivery(ready):
    ready.clinic.activate(OWNER)
    with isolated_slots():
        declare_slot(
            Slot(name=SLOT, owner_app=OWNER, kind="notice", label="Entrega do plano", subject=("patient_id",), limit=1)
        )
        contribute(replace(contribution(), slot=SLOT, name="med_portal.plan_delivery_here"))
        yield


def said(ready, patient, user=None, organization=None):
    return render_slot_for(
        SLOT,
        actor=user or ready.side.reception,
        organization=organization or ready.clinic.org_a,
        patient_id=patient.sysid,
    )


def test_the_delivery_says_whether_the_patient_receives_in_the_portal(ready):
    text = said(ready, ready.adult)
    page = reverse("med_portal:patient_access", args=(ready.clinic.org_a.pk, ready.adult.sysid))
    assert "O paciente ainda não tem acesso ao portal" in text and page in text and "message warning" in text
    assert "Maria" not in text and scenario.ADULT not in text
    member = Client()
    member.force_login(ready.side.reception)
    assert member.get(page).url == reverse("med_patients:detail", args=(ready.clinic.org_a.pk, ready.adult.sysid))

    ready.invite(ready.adult)
    _address, path = ready.sent_link()
    assert "O convite do portal ainda não foi aceito" in said(ready, ready.adult)
    _client, response = ready.accept(ready.person(scenario.ADULT), path)
    assert response.status_code == 200
    text = said(ready, ready.adult)
    assert "O paciente tem acesso ao portal" in text and "message success" in text and "href" not in text
    ready.revoke(next(link for link in ready.links(ready.adult) if link.status == "active"))
    assert "O paciente ainda não tem acesso ao portal" in said(ready, ready.adult)


def test_an_invitation_past_its_date_is_sent_again(ready):
    ready.invite(ready.adult)
    with ready.clinic.as_system(ready.clinic.org_a):
        PortalLink.objects.filter(patient_id=ready.adult.sysid).update(
            invited_until=timezone.now() - timedelta(minutes=1)
        )
    assert "O convite do portal venceu sem ser aceito" in said(ready, ready.adult)


def test_the_representative_receives_and_a_companion_only_with_the_documents(ready):
    ready.invite(ready.child, str(ready.mother.sysid))
    ready.accept(ready.person(scenario.MOTHER), ready.sent_link()[1])
    assert "O representante legal tem acesso ao portal" in said(ready, ready.child)
    for name, email, scopes, expected in (
        ("Carlos Lima", "carlos@paciente.example.test", ("appointments",), "O paciente ainda não tem acesso"),
        ("Rita Lima", "rita@paciente.example.test", ("documents",), "Só um acompanhante vê os documentos"),
    ):
        with ready.clinic.as_user(ready.side.reception) as actor:
            guardian = PatientService().add_guardian(
                actor=actor,
                patient_id=ready.adult.sysid,
                data=GuardianInput(name=name, relationship="spouse", email=email),
            )
        ready.invite(ready.adult, str(guardian.sysid), key=name, scopes=scopes)
        ready.accept(ready.person(email), ready.sent_link()[1])
        assert expected in said(ready, ready.adult)


def test_who_does_not_read_the_portal_and_another_organization_are_told_nothing(ready):
    assert said(ready, ready.adult, user=ready.side.finance) == ""
    assert said(ready, ready.adult, user=ready.clinic.b.reception, organization=ready.clinic.org_b) == ""
    ready.clinic.deactivate("med_portal", ready.clinic.org_a)
    assert said(ready, ready.adult) == ""


def test_the_portal_fills_the_slot_by_name_without_depending_on_the_add_on():
    assert contribution().slot == "med_nutrition.plan_delivery"
    manifest = json.loads((Path(__file__).resolve().parents[1] / "manifest.json").read_text(encoding="utf-8"))
    assert not [name for name in manifest["dependencies"] if "nutri" in name]
