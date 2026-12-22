"""The patient's entry to the portal (#45): the invitation by the registry's email, the acceptance and what the portal shows.

The acceptance goes through the core's route (``/portal/invite/<org>/<token>/``) with the token of
the email, as the person would; the portal page is the app's, under ``/portal/<org>/apps/med_portal/``.
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.external import (
    acting_external,
    assert_external_contract,
    enable_portal,
    external_scenario,
    grant_external_access,
)

from ..models import PortalLink
from ..service_api import PortalService
from . import scenario
from .scenario import ADULT, GRANDMOTHER, MOTHER

ready = scenario.ready


def test_the_patient_enters_by_the_invitation_and_sees_only_themself(ready):
    link = ready.invite(ready.adult)
    assert (link.status, link.recipient, link.recipient_name) == ("invited", "patient", "Maria Aparecida da Silva")
    address, path = ready.sent_link()
    assert address == ADULT
    person = ready.person(ADULT)
    client, accepted = ready.accept(person, path)
    assert accepted.status_code == 200
    (active,) = ready.links(ready.adult)
    assert active.status == "active" and active.accepted_at is not None
    page = ready.home(client)
    assert page.status_code == 200
    text = page.content.decode()
    assert "Olá, Maria" in text and "Nenhuma consulta marcada" in text
    # The account's own email is only in the core's header, never in what the page says of the patient.
    assert "Pedro Souza Lima" not in text and ADULT not in text.split("<main", 1)[1]
    # The token works once.
    again = ready.person("outra.pessoa@paciente.example.test")
    assert ready.accept(again, path)[1].status_code == 400
    assert ready.accept(person, path)[1].status_code == 400


def test_the_legal_representative_of_two_patients_sees_both(ready):
    with ready.clinic.as_user(ready.side.reception) as actor:
        patients = PatientService()
        sister = patients.create(actor=actor, data=scenario.PatientInput(full_name="Clara Souza Lima"))
        patients.add_guardian(
            actor=actor,
            patient_id=sister.sysid,
            data=scenario.GuardianInput(
                name="Ana Souza", relationship="mother", email=MOTHER, is_legal_representative=True
            ),
        )
    mother = ready.person(MOTHER)
    ready.invite(ready.child, str(ready.mother.sysid))
    client, _ = ready.accept(mother, ready.sent_link()[1])
    with ready.clinic.as_user(ready.side.reception) as actor:
        (sister_mother,) = PatientService().guardians(actor=actor, patient_id=sister.sysid)
    ready.invite(sister, str(sister_mother.sysid), key="sister")
    assert ready.sent_link()[0] == MOTHER
    assert ready.accept(mother, ready.sent_link()[1])[1].status_code == 200
    text = ready.home(client).content.decode()
    assert "Pedro Souza Lima" in text and "Clara Souza Lima" in text and "Maria Aparecida" not in text
    with acting_external(mother, ready.clinic.org_a) as actor:
        names = [row.display_name for row in PortalService().my_patients(actor=actor)]
    assert names == ["Pedro Souza Lima", "Clara Souza Lima"]
    # A person of the same clinic's portal without a link sees no patient.
    outsider = ready.person("estranho@paciente.example.test")
    grant_external_access(ready.clinic.org_a, outsider, app_label="med_portal")
    with acting_external(outsider, ready.clinic.org_a) as actor:
        assert PortalService().my_patients(actor=actor) == ()
    # Revoking one of the two links keeps the access with the other; revoking the last closes it.
    ready.revoke(ready.links(ready.child)[0])
    text = ready.home(client).content.decode()
    assert "Clara Souza Lima" in text and "Pedro Souza Lima" not in text
    ready.revoke(ready.links(sister)[0])
    assert ready.home(client).status_code == 404


def test_who_receives_the_invitation(ready, subtests):
    """Only the registry's email of the patient or of a legal representative; never a typed address.

    Another guardian is a companion (#193), invited only with what they see (``test_companions``).
    """
    with subtests.test("not the legal representative"), pytest.raises(InvalidInput) as refused:
        ready.invite(ready.child, str(ready.grandmother.sysid))
    assert "acompanhante" in str(refused.value.errors["recipient"][0])
    with subtests.test("patient without email"), pytest.raises(InvalidInput):
        ready.invite(ready.child)
    with subtests.test("a guardian of another patient"), pytest.raises(InvalidInput):
        ready.invite(ready.adult, str(ready.mother.sysid))
    with subtests.test("an address is not a recipient"), pytest.raises(InvalidInput):
        ready.invite(ready.adult, "alguem@example.test")
    with subtests.test("nothing was sent"):
        assert not scenario.mail.outbox and ready.links(ready.child) == ()
    with subtests.test("the grandmother's address is never used"):
        ready.invite(ready.child, str(ready.mother.sysid))
        assert ready.sent_link()[0] == MOTHER != GRANDMOTHER


def test_inviting_again_resends_and_an_active_recipient_is_refused(ready):
    first = ready.invite(ready.adult, key="one")
    _, old_path = ready.sent_link()
    again = ready.invite(ready.adult, key="two")
    _, new_path = ready.sent_link()
    assert again.sysid == first.sysid and old_path != new_path
    assert ready.invite(ready.adult, key="two").sysid == first.sysid  # The same key: no new email.
    assert not scenario.mail.outbox
    person = ready.person(ADULT)
    assert ready.accept(person, old_path)[1].status_code == 400  # The old token stopped working.
    assert ready.accept(person, new_path)[1].status_code == 200
    with pytest.raises(Conflict) as refused:
        ready.invite(ready.adult, key="three")
    assert refused.value.code == "already_active"


def test_revoking_takes_the_patient_out_of_the_portal(ready):
    mother = ready.person(MOTHER)
    ready.invite(ready.child, str(ready.mother.sysid))
    client, _ = ready.accept(mother, ready.sent_link()[1])
    ready.invite(ready.adult)
    adult = ready.person(ADULT)
    adult_client, _ = ready.accept(adult, ready.sent_link()[1])
    (link,) = ready.links(ready.child)
    revoked = ready.revoke(link)
    assert revoked.status == "revoked" and revoked.revoked_at is not None
    assert ready.home(client).status_code == 404  # The core's access went with the last link.
    assert "Olá, Maria" in ready.home(adult_client).content.decode()
    with pytest.raises(Conflict) as refused:
        ready.revoke(revoked)
    assert refused.value.code == "not_live"
    with ready.clinic.as_system():
        assert PortalLink.objects.filter(pk=link.sysid).exists()  # Nothing is deleted.
    # A new invitation for the same recipient after the revocation is a new link.
    renewed = ready.invite(ready.child, str(ready.mother.sysid), key="again")
    assert renewed.sysid != link.sysid and renewed.status == "invited"


def test_a_revoked_or_expired_invitation_is_refused(ready):
    link = ready.invite(ready.adult)
    _, path = ready.sent_link()
    ready.revoke(link)
    person = ready.person(ADULT)
    assert ready.accept(person, path)[1].status_code == 400
    assert ready.links(ready.adult)[0].status == "revoked"
    ready.invite(ready.adult, key="late")
    _, late = ready.sent_link()
    later = timezone.now() + timedelta(days=30)
    with mock.patch("django.utils.timezone.now", return_value=later):
        assert ready.accept(person, late)[1].status_code == 400
        assert ready.links(ready.adult)[0].expired


def test_who_invites_and_who_only_reads(ready, subtests):
    doctor = ready.side.doctor
    with subtests.test("the doctor reads the links"):
        ready.invite(ready.adult)
        assert len(ready.links(ready.adult, user=doctor)) == 1
    with subtests.test("the doctor does not invite"), pytest.raises(Forbidden):
        ready.invite(ready.adult, key="doctor", user=doctor)
    with subtests.test("the doctor does not revoke"), pytest.raises(Forbidden):
        ready.revoke(ready.links(ready.adult)[0], user=doctor)
    with subtests.test("the finance reads nothing"), pytest.raises(NotFound):
        ready.links(ready.adult, user=ready.side.finance)
    with subtests.test("another clinic"), pytest.raises(NotFound):
        ready.links(ready.adult, user=ready.clinic.b.reception, organization=ready.clinic.org_b)
    with subtests.test("the core's portal off"):
        enable_portal(ready.clinic.org_a, enabled=False)
        with pytest.raises(Conflict) as refused:
            ready.invite(ready.child, str(ready.mother.sysid), key="off")
        assert refused.value.code == "external_disabled"
        assert len(ready.links(ready.child)) == 0


def test_the_portal_method_keeps_the_core_contract(ready, clinic):
    """The core's kit: only in the portal, the actor of the context, nothing across clinics, off with the app."""
    from contextlib import contextmanager

    kit = external_scenario("med-portal")
    for label in ("med_patients", "med_scheduling", "med_finance", "med_records", "med_portal"):
        clinic.activate(label, kit.a, kit.b)

    @contextmanager
    def disabled():
        clinic.deactivate("med_portal", kit.a)
        try:
            yield
        finally:
            from skeleton.testing.applications import activate_app

            activate_app("med_portal", kit.a.pk)

    assert_external_contract(
        PortalService,
        "my_patients",
        scenario=kit,
        call=lambda actor: PortalService().my_patients(actor=actor),
        unlinked=lambda result: result == (),
        disabled=disabled,
    )


def test_the_panel_of_the_patient_page(ready):
    client = Client()
    client.force_login(ready.side.reception)
    organization = ready.clinic.org_a.pk
    page = client.get(reverse("med_patients:detail", args=(organization, ready.child.sysid)))
    text = page.content.decode()
    assert page.status_code == 200 and "Portal do paciente" in text
    assert "Convidar Ana Souza" in text and "Convidar Lúcia" not in text and "sem e-mail no cadastro" in text
    invited = client.post(
        reverse("med_portal:invite", args=(organization, ready.child.sysid)),
        {"recipient": str(ready.mother.sysid), "nonce": "1"},
    )
    assert invited.status_code == 302
    assert ready.sent_link()[0] == MOTHER
    page = client.get(reverse("med_patients:detail", args=(organization, ready.child.sysid))).content.decode()
    assert "Convidado" in page and "Reenviar convite a Ana Souza" in page and MOTHER not in page
    (link,) = ready.links(ready.child)
    revoked = client.post(
        reverse("med_portal:revoke", args=(organization, link.sysid)),
        {"expected_revision": link.revision, "patient_id": str(ready.child.sysid)},
    )
    assert revoked.status_code == 302 and ready.links(ready.child)[0].status == "revoked"
    # The doctor sees the link and no button; the finance, who does not read the portal, sees no panel.
    doctor = Client()
    doctor.force_login(ready.side.doctor)
    seen = doctor.get(reverse("med_patients:detail", args=(organization, ready.child.sysid))).content.decode()
    assert "Revogado" in seen and "Convidar" not in seen and "Cancelar convite" not in seen
    finance = Client()
    finance.force_login(ready.side.finance)
    other = finance.get(reverse("med_patients:detail", args=(organization, ready.child.sysid))).content.decode()
    assert "Portal do paciente" not in other
