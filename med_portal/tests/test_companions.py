"""The companion the adult patient authorizes at the clinic (#193): they follow the patient with what was chosen.

A guardian who is not the legal representative is invited as a companion with scopes (agenda,
documents, receipts). The Medvita Core's portal methods cut by them (``PatientService.portal_patients``
with ``scope``); the companion never acts for the patient (``act``): no booking, no terms. The patient
sees the companions in the portal and takes them out; the reception revokes them too.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import GuardianInput, PatientService
from skeleton.service_api import InvalidInput
from skeleton.testing.external import acting_external

from ..models import PortalLink
from ..service_api import PortalService
from . import scenario

COMPANION = "carlos.lima@paciente.example.test"


@pytest.fixture
def ready(clinic):
    built = scenario.build(clinic)
    with clinic.as_user(built.side.reception) as actor:
        built.companion = PatientService().add_guardian(
            actor=actor,
            patient_id=built.adult.sysid,
            data=GuardianInput(name="Carlos Lima", relationship="spouse", email=COMPANION),
        )
    return built


def enter(ready, patient, recipient, email, **extra):
    ready.invite(patient, recipient, **extra)
    _address, path = ready.sent_link()
    client, response = ready.accept(ready.person(email), path)
    assert response.status_code == 200
    return client


def invite_companion(ready, scopes, *, key="companion"):
    with ready.clinic.as_user(ready.side.reception) as actor:
        return PortalService().invite(
            actor=actor,
            patient_id=ready.adult.sysid,
            recipient=str(ready.companion.sysid),
            idempotency_key=key,
            scopes=scopes,
        )


def test_the_reception_invites_a_companion_only_with_scopes_and_for_an_adult(ready):
    with pytest.raises(InvalidInput) as missing:
        invite_companion(ready, ())
    assert "recipient" in missing.value.errors
    with pytest.raises(InvalidInput):
        invite_companion(ready, ("act",))
    with ready.clinic.as_user(ready.side.reception) as actor:
        with pytest.raises(InvalidInput):  # A child authorizes no companion.
            PortalService().invite(
                actor=actor,
                patient_id=ready.child.sysid,
                recipient=str(ready.grandmother.sysid),
                idempotency_key="minor",
                scopes=("appointments",),
            )
        with pytest.raises(InvalidInput):  # The legal representative sees everything.
            PortalService().invite(
                actor=actor,
                patient_id=ready.child.sysid,
                recipient=str(ready.mother.sysid),
                idempotency_key="legal",
                scopes=("appointments",),
            )
    link = invite_companion(ready, ("receipts", "appointments"))
    assert (link.recipient, link.scopes, link.recipient_name) == (
        "companion",
        ("appointments", "receipts"),
        "Carlos Lima",
    )
    with ready.clinic.as_system(ready.clinic.org_a):
        row = PortalLink.objects.get(pk=link.sysid)
    assert row.authorized_by == ready.side.reception.pk and row.authorized_at is not None
    page = Client()
    page.force_login(ready.side.reception)
    shown = page.get(reverse("med_patients:detail", args=(ready.clinic.org_a.pk, ready.adult.sysid))).content.decode()
    assert "Carlos Lima" in shown and "Acompanhante" in shown


def test_the_companion_follows_without_acting_and_the_patient_takes_them_out(ready):
    with ready.clinic.as_user(ready.side.reception) as actor:
        PortalService().invite(
            actor=actor,
            patient_id=ready.adult.sysid,
            recipient=str(ready.companion.sysid),
            idempotency_key="companion",
            scopes=("appointments",),
        )
    _address, path = ready.sent_link()
    companion_user = ready.person(COMPANION)
    companion, response = ready.accept(companion_user, path)
    assert response.status_code == 200
    with ready.clinic.as_user(ready.side.admin) as admin:
        PortalService().create_term(
            actor=admin, purpose="med_patients.contact", title="Contato", body="Texto.", idempotency_key="t"
        )
    home = ready.home(companion).content.decode()
    assert "Maria Aparecida da Silva" in home and "Você acompanha este paciente." in home
    assert "Ler e aceitar: Contato" not in home and "Marcar consulta" not in home and "Recibos" not in home
    with acting_external(companion_user, ready.clinic.org_a) as actor:
        patients = PatientService()
        assert [item.sysid for item in patients.portal_patients(actor=actor, scope="appointments")] == [
            ready.adult.sysid
        ]
        assert patients.portal_patients(actor=actor, scope="act") == ()
        assert patients.portal_patients(actor=actor, scope="receipts") == ()
        assert PortalService().terms_to_accept(actor=actor) == ()
        assert PortalService().portal_companions(actor=actor) == ()
        (mine,) = PortalService().my_patients(actor=actor)
    assert mine.scopes == ("appointments",)
    patient = enter(ready, ready.adult, "patient", scenario.ADULT)
    home = ready.home(patient).content.decode()
    assert "Acompanhantes" in home and "Ler e aceitar: Contato" in home
    base = f"/portal/{ready.clinic.org_a.pk}/apps/med_portal/acompanhantes/"
    listing = patient.get(base).content.decode()
    assert "Carlos Lima" in listing and "agenda" in listing
    with ready.clinic.as_system(ready.clinic.org_a):
        row = PortalLink.objects.get(recipient="companion")
    assert companion.post(base, {"link_id": str(row.sysid)}).status_code == 404  # Not the companion's to do.
    with ready.clinic.as_system(ready.clinic.org_a):
        row.refresh_from_db()
    assert row.status == "active"
    assert patient.post(base, {"link_id": str(row.sysid)}).status_code == 302
    with ready.clinic.as_system(ready.clinic.org_a):
        row.refresh_from_db()
    assert row.status == "revoked" and row.revoked_in_portal
    assert "Maria Aparecida da Silva" not in ready.home(companion).content.decode()
    page = Client()
    page.force_login(ready.side.reception)
    shown = page.get(reverse("med_patients:detail", args=(ready.clinic.org_a.pk, ready.adult.sysid))).content.decode()
    assert "retirado pelo paciente" in shown
