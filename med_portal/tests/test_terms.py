"""Terms and consents accepted in the portal (#132): versioned per organization, with evidence, recorded in the registry.

The clinic writes the term in Configuração › Termos do portal; the portal's home lists it to each
person for each patient not yet accepted in the current version; accepting records the evidence here
and the consent in the registry (``PatientService.grant_consent_in_portal``, ``collected_via="portal"``).
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, Forbidden, InvalidInput

from ..models import PortalTermAcceptance
from ..service_api import PortalService
from . import scenario

PURPOSE = "med_patients.contact"


@pytest.fixture
def ready(clinic):
    return scenario.build(clinic)


def create(ready, title="Termo de contato", body="Autorizo a clínica a me contatar.", key="t1", user=None):
    with ready.clinic.as_user(user or ready.side.admin) as actor:
        return PortalService().create_term(actor=actor, purpose=PURPOSE, title=title, body=body, idempotency_key=key)


def enter(ready, patient=None, recipient="patient", email=scenario.ADULT):
    ready.invite(patient or ready.adult, recipient)
    _address, path = ready.sent_link()
    client, response = ready.accept(ready.person(email), path)
    assert response.status_code == 200
    return client


def term_url(ready, term, patient):
    return f"/portal/{ready.clinic.org_a.pk}/apps/med_portal/termos/{term.sysid}/{patient.sysid}/"


def consents(ready, patient):
    with ready.clinic.as_user(ready.side.reception) as actor:
        return PatientService().consents(actor=actor, patient_id=patient.sysid)


def test_the_person_reads_and_accepts_and_the_registry_records_the_consent(ready):
    term = create(ready)
    assert (term.version, term.is_active, term.purpose) == (1, True, PURPOSE)
    client = enter(ready)
    home = ready.home(client).content.decode()
    url = term_url(ready, term, ready.adult)
    assert "O que falta fazer" in home and "Ler e aceitar: Termo de contato" in home and url in home
    page = client.get(url)
    assert page.status_code == 200 and "Autorizo a clínica a me contatar." in page.content.decode()
    refused = client.post(url, {"version": "1"})
    assert refused.status_code == 400
    accepted = client.post(url, {"version": "1", "agree": "yes"})
    assert accepted.status_code == 302
    (consent,) = consents(ready, ready.adult)
    assert (consent.status, consent.collected_via, consent.term_version) == ("granted", "portal", "1")
    with ready.clinic.as_system(ready.side.organization):
        evidence = PortalTermAcceptance.objects.get(patient_id=ready.adult.sysid)
    assert evidence.consent_id == consent.sysid and len(evidence.digest) == 64 and evidence.access_id
    assert str(evidence.sysid) in consent.evidence_note
    assert "O que falta fazer" not in ready.home(client).content.decode()
    assert client.get(url).status_code == 404


def test_a_changed_term_asks_again_and_a_stale_page_is_refused(ready):
    term = create(ready)
    client = enter(ready)
    url = term_url(ready, term, ready.adult)
    assert client.post(url, {"version": "1", "agree": "yes"}).status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        same = PortalService().publish_term_version(
            actor=actor, term_id=term.sysid, title=term.title, body=term.body, expected_revision=term.revision
        )
        assert same.version == 1
        changed = PortalService().publish_term_version(
            actor=actor, term_id=term.sysid, title=term.title, body="Texto novo.", expected_revision=same.revision
        )
    assert changed.version == 2
    assert "versão 2" in ready.home(client).content.decode()
    stale = client.post(url, {"version": "1", "agree": "yes"})
    assert stale.status_code == 409 and "O termo mudou" in stale.content.decode()
    assert client.post(url, {"version": "2", "agree": "yes"}).status_code == 302
    rows = sorted(consents(ready, ready.adult), key=lambda row: row.term_version)
    assert [(row.term_version, row.status) for row in rows] == [("1", "revoked"), ("2", "granted")]


def test_the_legal_representative_accepts_for_the_child_only(ready):
    term = create(ready)
    client = enter(ready, ready.child, str(ready.mother.sysid), scenario.MOTHER)
    assert client.get(term_url(ready, term, ready.adult)).status_code == 404
    assert client.post(term_url(ready, term, ready.child), {"version": "1", "agree": "yes"}).status_code == 302
    assert [row.collected_via for row in consents(ready, ready.child)] == ["portal"]
    assert consents(ready, ready.adult) == ()


def test_an_inactive_term_is_not_asked_and_the_clinic_rules_hold(ready):
    term = create(ready)
    assert create(ready).sysid == term.sysid  # The same key creates once.
    with pytest.raises(Conflict) as taken:
        create(ready, key="t2")
    assert taken.value.code == "term_exists"
    with pytest.raises(InvalidInput):
        create(ready, body="", key="t3")
    with ready.clinic.as_user(ready.clinic.a.doctor) as actor, pytest.raises(Forbidden):
        PortalService().create_term(actor=actor, purpose=PURPOSE, title="T", body="B", idempotency_key="t4")
    with ready.clinic.as_user(ready.side.admin) as actor:
        PortalService().set_term_active(
            actor=actor, term_id=term.sysid, is_active=False, expected_revision=term.revision
        )
    client = enter(ready)
    assert "O que falta fazer" not in ready.home(client).content.decode()
    assert client.get(term_url(ready, term, ready.adult)).status_code == 404


def test_the_clinic_pages(ready):
    admin = Client()
    admin.force_login(ready.side.admin)
    organization = ready.clinic.org_a.pk
    base = reverse("med_portal:settings_terms", args=(organization,))
    listing = admin.get(base)
    new_url = reverse("med_portal:settings_term_new", args=(organization,))
    assert listing.status_code == 200 and "Novo termo" in listing.content.decode()
    assert new_url in listing.content.decode() and "Nenhum termo." in listing.content.decode()
    assert "Publicar no portal" in admin.get(new_url).content.decode()
    created = admin.post(new_url, {"purpose": PURPOSE, "title": "Termo", "body": "Texto.", "nonce": "n1"})
    assert created.status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        (term,) = PortalService().terms(actor=actor)
    one = reverse("med_portal:settings_term", args=(organization, term.sysid))
    page = admin.get(one)
    text = page.content.decode()
    assert page.status_code == 200 and "Publicar versão nova" in text and "Desativar termo" in text
    assert "Quem já aceitou precisará aceitar a versão nova." in text
    stale = admin.post(one, {"toggle": "1", "expected_revision": term.revision + 5})
    assert stale.status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        assert PortalService().terms(actor=actor)[0].is_active
    new = admin.post(one, {"title": "Termo", "body": "Texto 2.", "expected_revision": term.revision})
    assert new.status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        assert PortalService().terms(actor=actor)[0].version == 2
    # The only purpose of the clinic has its term now: no button that leads nowhere, and why.
    listing = admin.get(base).content.decode()
    assert "Novo termo" not in listing and "todas já têm o seu" in listing
    # Who only reads the portal sees the terms and writes none; the other clinic sees neither.
    doctor = Client()
    doctor.force_login(ready.side.doctor)
    assert "Novo termo" not in doctor.get(base).content.decode()
    assert doctor.get(new_url).status_code == 404 and doctor.post(one, {"toggle": "1"}).status_code == 404
    other = Client()
    other.force_login(ready.clinic.b.admin)
    assert other.get(one).status_code == 404


def test_the_portal_is_a_tab_of_the_settings_and_no_step_of_the_setup(clinic):
    """Configurações › Mensagens e portal › Portal (#227): "Salvar" or "Agora não"; the old address leads there."""
    clinic.activate("med_portal")
    admin = Client()
    admin.force_login(clinic.a.admin)
    organization = clinic.org_a.pk
    url = reverse("med_portal:settings_portal", args=(organization,))
    assert admin.get(reverse("med_portal:setup", args=(organization,))).url == url
    assert admin.get(reverse("med_portal:settings", args=(organization,))).url == url
    page = admin.get(url).content.decode()
    assert "Salvar" in page and "Agora não" in page and "Salvar e continuar" not in page
    assert reverse("web:external", args=(organization,)) in page
    with clinic.as_user(clinic.a.admin) as actor:
        flow = PatientService().setup_flow(actor=actor)
        assert "med_portal.portal" not in {step.code for step in flow.steps}
    group = clinic.a.groups["reception"]
    assert admin.post(url, {"writer_groups": [str(group)]}).url == url
    assert "O portal está configurado" in admin.get(url).content.decode()
    member = Client()
    member.force_login(clinic.a.reception)
    assert member.get(url).status_code in (200, 404)
