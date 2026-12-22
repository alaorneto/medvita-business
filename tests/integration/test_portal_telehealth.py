"""The teleconsultation in the patient portal (#133): the portal's home lists it and the person enters the room.

The Telemedicina fills the portal's slot ``med_portal.home_panels`` by name and issues, from its own
portal page (``/portal/<org>/apps/med_telehealth/<appointment>/enter/``), the patient's link to the
room's page, where the term is accepted (``PublicLinkService.issue`` by the person of the portal,
alaorneto/skeleton#1457); neither app imports the other.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from django.test import Client

from applications.med_portal.service_api import PortalService
from applications.med_portal.tests import scenario as portal_scenario
from applications.med_telehealth.tests import scenario as telehealth_scenario
from skeleton.testing.external import enable_portal

scenario = telehealth_scenario.scenario


def test_the_home_lists_the_teleconsultation_and_the_person_enters_after_the_term(scenario):
    clinic, side = scenario.clinic, scenario.side
    clinic.activate("med_portal")
    enable_portal(clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        PortalService().setup(actor=admin, writer_group_ids=(side.groups["reception"],), idempotency_key="portal")
    booked = scenario.book(9)
    scenario.book(10, modality="in_person")
    people = portal_scenario.Ready(clinic, scenario.patient, None, None, None)
    base = f"/portal/{clinic.org_a.pk}/apps/med_telehealth/{booked.sysid}/enter/"
    with scenario.on_monday(8, 0):
        people.invite(scenario.patient)
        _address, path = people.sent_link()
        client, response = people.accept(people.person(telehealth_scenario.EMAIL), path)
        assert response.status_code == 200
        home = people.home(client).content.decode()
        assert "Teleconsultas" in home and "Abre às 08:45" in home and base not in home
        early = client.post(base, follow=True)
        assert "A sala abre 15 minutos antes da consulta." in early.content.decode()
    with scenario.on_monday(8, 50):
        home = people.home(client).content.decode()
        assert base in home and "Entrar na sala" in home and "10:00" not in home
        # As a browser does (#246): the panel's form carries the CSRF token of the page.
        client.handler.enforce_csrf_checks = True
        form = home[home.index(f'action="{base}"') :].split("</form>")[0]
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form)
        assert token and client.post(base).status_code == 403
        entered = client.post(base, {"csrfmiddlewaretoken": token[1]})
        assert entered.status_code == 303 and "/l/" in entered["Location"]
        room = urlsplit(entered["Location"]).path
        page = Client().get(room)
        assert page.status_code == 200 and "Concordar e entrar na sala" in page.content.decode()
    other = Client()
    other.force_login(side.reception)
    with scenario.on_monday(8, 50):
        assert other.post(base).status_code in (403, 404)  # Only the person of the portal.
    assert scenario.room(booked).consented_at is None  # Entering is still the patient's choice on the page.
