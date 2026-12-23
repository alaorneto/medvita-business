"""A clinic that opens its portal to a patient and to the legal representative of a child, through the public services.

Organization A gets the patient registry (written by the reception, read by the finance), the core's
portal turned on and the Portal do paciente shared with the reception. The adult patient has an
email; the child has a mother who is the legal representative and a grandmother who is only a
contact, both with email. People enter the portal by the core's route, with the token of the email.

A test module takes the fixtures by name (``ready = scenario.ready``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from django.core import mail
from django.test import Client

from applications.med_patients.service_api import GuardianInput, PatientInput, PatientService
from skeleton.testing.external import enable_portal
from skeleton.testing.people import make_person

from ..service_api import PortalService

ADULT = "maria.silva@paciente.example.test"
MOTHER = "ana.souza@paciente.example.test"
GRANDMOTHER = "lucia.souza@paciente.example.test"
LINK = re.compile(r"/portal/invite/[0-9a-f-]{36}/[^/\s]+/")


@dataclass
class Ready:
    clinic: Any
    adult: Any
    child: Any
    mother: Any
    grandmother: Any

    @property
    def side(self) -> Any:
        return self.clinic.a

    def invite(
        self,
        patient: Any,
        recipient: str = "patient",
        *,
        key: str = "invite",
        user: Any = None,
        scopes: tuple[str, ...] = (),
    ) -> Any:
        mail.outbox.clear()
        with self.clinic.as_user(user or self.side.reception) as actor:
            return PortalService().invite(
                actor=actor, patient_id=patient.sysid, recipient=recipient, idempotency_key=key, scopes=scopes
            )

    def links(self, patient: Any, user: Any = None, organization: Any = None) -> tuple[Any, ...]:
        with self.clinic.as_user(user or self.side.reception, organization) as actor:
            return PortalService().links_for_patient(actor=actor, patient_id=patient.sysid)

    def revoke(self, link: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.reception) as actor:
            return PortalService().revoke(actor=actor, link_id=link.sysid, expected_revision=link.revision)

    def sent_link(self) -> tuple[str, str]:
        """The address and the invitation path of the last email."""
        (message,) = mail.outbox
        found = LINK.search(message.body)
        assert found is not None, message.body
        return message.to[0], found.group(0)

    def person(self, email: str) -> Any:
        """A new account whose verified email is ``email``, not a member of any clinic."""
        return make_person(email=email)

    def accept(self, user: Any, path: str) -> Any:
        client = Client()
        client.force_login(user)
        return client, client.post(path)

    def home(self, client: Any, organization: Any = None) -> Any:
        return client.get(f"/portal/{(organization or self.clinic.org_a).pk}/apps/med_portal/")


def build(clinic: Any) -> Ready:
    side = clinic.a
    groups = side.groups
    clinic.activate("med_portal")
    enable_portal(clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["finance"], groups["professionals"]),
            idempotency_key="patients",
        )
        PortalService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["professionals"],),
            idempotency_key="portal",
        )
    with clinic.as_user(side.reception) as actor:
        patients = PatientService()
        adult = patients.create(
            actor=actor,
            data=PatientInput(full_name="Maria Aparecida da Silva", email=ADULT, birth_date=date(1980, 5, 2)),
        )
        child = patients.create(
            actor=actor, data=PatientInput(full_name="Pedro Souza Lima", birth_date=date(2019, 3, 14))
        )
        mother = patients.add_guardian(
            actor=actor,
            patient_id=child.sysid,
            data=GuardianInput(name="Ana Souza", relationship="mother", email=MOTHER, is_legal_representative=True),
        )
        grandmother = patients.add_guardian(
            actor=actor,
            patient_id=child.sysid,
            data=GuardianInput(name="Lúcia Souza", relationship="other", email=GRANDMOTHER),
        )
    return Ready(clinic, adult, child, mother, grandmother)


@pytest.fixture
def ready(clinic):
    return build(clinic)
