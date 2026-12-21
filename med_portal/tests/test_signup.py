"""The self signup to the portal (#192): the adult patient of the verified email and the birth date, nobody else.

The page and the neutral answer are the core's (``/portal/signup/<org>/med_portal/``, alaorneto/skeleton#1423);
the clinic opens it in "Pessoas externas" (``ExternalAccessService.configure_signup``), closed by default.
"""

from __future__ import annotations

from datetime import date

import pytest
from django.test import Client

from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.service_api.external import ExternalAccessService

from ..models import PortalLink
from . import scenario

BIRTH = "1980-05-02"


def signup_path(clinic):
    return f"/portal/signup/{clinic.org_a.pk}/med_portal/"


def open_signup(ready, enabled=True):
    with ready.clinic.as_user(ready.side.admin) as admin:
        service = ExternalAccessService()
        current = service.signup_policy(actor=admin, app_label="med_portal")
        service.configure_signup(
            actor=admin, app_label="med_portal", enabled=enabled, expected_revision=current.revision
        )


def client_of(ready, email):
    client = Client()
    client.force_login(ready.person(email))
    return client


def test_closed_by_default_and_then_only_the_recognized_adult_patient_enters(ready):
    path = signup_path(ready.clinic)
    mine = client_of(ready, scenario.ADULT)
    assert mine.get(path).status_code == 404
    open_signup(ready)
    wrong = client_of(ready, "outra@pessoa.example.test")
    assert wrong.post(path, {"birth_date": BIRTH}).status_code == 400  # Another email: the neutral answer.
    refused = mine.post(path, {"birth_date": "1980-05-03"})
    assert refused.status_code == 400
    response = mine.post(path, {"birth_date": BIRTH})
    assert response.status_code == 200
    with ready.clinic.as_user(ready.side.reception):
        (link,) = PortalLink.objects.filter(patient_id=ready.adult.sysid)
    assert (link.status, link.channel, link.recipient, link.invitation_id) == ("active", "signup", "patient", None)
    home = ready.home(mine).content.decode()
    assert "Maria Aparecida da Silva" in home
    (info,) = ready.links(ready.adult)
    ready.revoke(info)  # The clinic revokes: the core's access of the signup goes too.
    assert ready.home(mine).status_code in (403, 404)


def test_a_minor_twins_and_an_admitted_person_get_the_neutral_answer(ready):
    open_signup(ready)
    path = signup_path(ready.clinic)
    with ready.clinic.as_user(ready.side.reception) as actor:
        PatientService().create(
            actor=actor,
            data=PatientInput(full_name="Jovem Portal", email="jovem@example.test", birth_date=date.today()),
        )
        for name in ("Gêmea Um", "Gêmea Dois"):
            PatientService().create(
                actor=actor,
                data=PatientInput(full_name=name, email="gemeas@example.test", birth_date=date(1990, 1, 9)),
            )
    assert (
        client_of(ready, "jovem@example.test").post(path, {"birth_date": date.today().isoformat()}).status_code == 400
    )
    assert client_of(ready, "gemeas@example.test").post(path, {"birth_date": "1990-01-09"}).status_code == 400
    with ready.clinic.as_user(ready.side.reception):
        assert not PortalLink.objects.filter(status="active").exists()


@pytest.fixture
def ready(clinic):
    return scenario.build(clinic)
