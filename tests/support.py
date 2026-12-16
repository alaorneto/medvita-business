"""The shared clinic of the tests: organizations A and B with the Medvita Core apps and four people each.

The core test kit has no public helper to create identities, memberships and groups outside
``build_service_scenario``. Until it has one, this module uses the same core provisioning functions
the kit itself uses, as Medvita Core does. It lives at the root of the repository and never ships in
a package; app code and app tests use only the ``clinic`` fixture.

The Business apps are not activated here: a test opens and activates the app it exercises
(``open_app`` and ``activate_app`` of ``skeleton.testing.applications``), as an organization that
contracts it would.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

# Load order of the Medvita Core apps: a dependency comes first.
CORE_APPS = ("med_patients", "med_scheduling", "med_records", "med_finance")
PASSWORD = "clinic-fixture-password"  # noqa: S105 - disposable identity of the test database
ROLES = ("admin", "reception", "doctor", "finance")
# The groups of the Core's access profiles, by key: the organization gets them when the apps are
# activated, and the fixture only puts the people in. The doctor is a health professional and a
# physician; the administrator of the organization is also in the profile of the clinic's administrators.
PROFILES = {
    "reception": "med_patients.reception",
    "professionals": "med_patients.health_professional",
    "physicians": "med_patients.physician",
    "finance": "med_finance.finance",
    "clinic_admins": "med_patients.clinic_admin",
}
GROUP_MEMBERS = {
    "reception": ("reception",),
    "professionals": ("doctor",),
    "physicians": ("doctor",),
    "finance": ("finance",),
    "clinic_admins": ("admin",),
}


@dataclass(frozen=True)
class Side:
    """One organization of the clinic: its people (by role) and its groups (by key, sysid)."""

    organization: Any
    admin: Any
    reception: Any
    doctor: Any
    finance: Any
    groups: dict[str, UUID] = field(default_factory=dict)

    @property
    def pk(self) -> UUID:
        return self.organization.pk


@dataclass(frozen=True)
class Clinic:
    a: Side
    b: Side
    password: str = PASSWORD

    @property
    def org_a(self) -> Any:
        return self.a.organization

    @property
    def org_b(self) -> Any:
        return self.b.organization

    def side(self, organization: Any) -> Side:
        return self.a if organization.pk == self.a.pk else self.b

    @contextmanager
    def as_user(self, user: Any, organization: Any | None = None):
        """Request and tenant context of ``user`` in ``organization`` (A by default); yields the actor."""
        from skeleton.testing.service_api import acting_as

        with acting_as(user, organization or self.org_a, source="test:clinic") as actor:
            yield actor

    @contextmanager
    def as_system(self, organization: Any | None = None):
        """The context a job or an event consumer runs in: no actor, the organization's tenant (A by default).

        Yields ``None``, the actor the ``allow_system`` methods take there, as ``clinic.as_system`` of
        Medvita Core's tests does.
        """
        from skeleton.tenancy.context import system_context

        with system_context(reason="test:clinic-job", organization_id=(organization or self.org_a).pk):
            yield None

    def write_app_secret(self, app_label: str, name: str, value: str, organization: Any | None = None) -> None:
        """Write an app secret as the organization's administrator would, on the app's configuration screen.

        The core kit has no public helper for it; this uses the function the screen uses.
        """
        from skeleton.system.app_secrets import write_secrets

        side = self.side(organization or self.org_a)
        with self.as_user(side.admin, side.organization) as admin:
            write_secrets(app_label, user=admin, values={name: value})

    def write_instance_secret(self, app_label: str, name: str, value: str) -> None:
        """Write an app secret of ``"scope": "instance"`` as the platform operator would (skeleton#1208).

        The secret is the same for every organization, written outside any of them. Like
        ``write_app_secret``, this uses the function the platform's screen uses: the kit has no helper.
        """
        from uuid import uuid4

        from skeleton.accounts.services import bootstrap_identity
        from skeleton.system.app_secrets import write_instance_secrets
        from skeleton.tenancy.context import request_context

        operator, _ = bootstrap_identity(
            email="platform-operator@clinic.example.test", organization="clinic-platform", name="P", password=PASSWORD
        )
        with request_context(actor=operator, request_id=uuid4(), source="test:clinic-platform"):
            write_instance_secrets(app_label, user=operator, values={name: value})

    def activate(self, app_label: str, *organizations: Any) -> None:
        """Open ``app_label`` and activate it in ``organizations`` (A and B by default), as a contract would."""
        from skeleton.access.profiles import reconcile_app_profiles
        from skeleton.testing.applications import activate_app, open_app

        open_app(app_label)
        for organization in organizations or (self.org_a, self.org_b):
            activate_app(app_label, organization.pk)
            reconcile_app_profiles(organization_id=organization.pk)

    def deactivate(self, app_label: str, organization: Any) -> None:
        """Turn ``app_label`` off in ``organization``, as its administrator would; the tables stay."""
        from skeleton.system.models import AppInstallation
        from skeleton.tenancy.context import system_context

        with system_context(reason="fixture:clinic-deactivate", organization_id=organization.pk):
            row = AppInstallation.all_objects.get(organization_id=organization.pk, app_label=app_label)
            row.enabled = False
            row.save(update_fields={"enabled"})

    def shared_person(self, key: str, *group_keys: str) -> Any:
        """A new person, member of A and of B, in the same groups of both (``group_keys``).

        The core's slot kit (``assert_slot_contract``) asks for one person who sees a contribution in
        A and, with a subject of B, in B: the people of each side belong to one organization only.
        """
        from skeleton.access.models import AccessGroup
        from skeleton.access.services import add_group_member
        from skeleton.testing.people import add_member, make_person

        person = make_person(email=f"{key}@both.example.test", password=PASSWORD)
        for side in (self.a, self.b):
            membership = add_member(organization=side.organization, user=person)
            with self.as_user(side.admin, side.organization) as admin:
                for group_key in group_keys:
                    group = AccessGroup.objects.get(pk=side.groups[group_key])
                    add_group_member(user=admin, data={"group": group, "membership": membership})
        return person

    def add_member(self, side: Side, email: str, *group_keys: str) -> Any:
        """A new person of ``side``'s organization, verified, in the groups of ``group_keys``; returns the user."""
        from skeleton.access.models import AccessGroup, Role
        from skeleton.access.services import add_group_member, provision_membership
        from skeleton.tenancy.context import system_context
        from skeleton.tenancy.models import Membership

        with system_context(reason="fixture:clinic-identities"):
            user = _identity(email)
        with system_context(reason="fixture:clinic-members", organization_id=side.pk):
            provision_membership(organization=side.organization, user=user, role=Role.objects.get(code="member"))
        with self.as_user(side.admin, side.organization) as admin:
            membership = Membership.objects.get(user=user, is_active=True)
            for key in group_keys:
                group = AccessGroup.objects.get(pk=side.groups[key])
                add_group_member(user=admin, data={"group": group, "membership": membership})
        return user

    def shared_person(self, key: str, groups: tuple[str, ...]) -> Any:
        """A new person, member of A and of B, in the same profile groups of both (``groups`` by key).

        For the tests of a slot contribution: one person who sees it in A and, with a subject of B,
        in B (the people of each side belong to one organization only). The same as Medvita Core's.
        """
        from skeleton.access.models import AccessGroup
        from skeleton.access.services import add_group_member
        from skeleton.testing.people import add_member, make_person
        from skeleton.testing.service_api import acting_as

        person = make_person(email=f"{key}@both.example.test")
        for side in (self.a, self.b):
            membership = add_member(organization=side.organization, user=person)
            with acting_as(side.admin, side.organization, source="fixture:clinic-groups") as admin:
                for group_key in groups:
                    group = AccessGroup.objects.get(pk=side.groups[group_key])
                    add_group_member(user=admin, data={"group": group, "membership": membership})
        return person


def _identity(email: str) -> Any:
    from allauth.account.models import EmailAddress

    from skeleton.accounts.services import create_identity

    user = create_identity(email=email, password=PASSWORD)
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def _side(key: str, slug: str) -> Side:
    from skeleton.access.models import AccessGroup, Role
    from skeleton.access.profiles import reconcile_app_profiles
    from skeleton.access.services import add_group_member, provision_membership
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Membership
    from skeleton.tenancy.services import create_organization
    from skeleton.testing.applications import activate_app
    from skeleton.testing.service_api import acting_as

    with system_context(reason="fixture:clinic-identities"):
        people = {role: _identity(f"{role}-{key}@{slug}.example.test") for role in ROLES}
    organization = create_organization(owner=people["admin"], slug=f"{slug}-{key}", name=f"Clínica {key.upper()}")
    with system_context(reason="fixture:clinic-members", organization_id=organization.pk):
        member = Role.objects.get(code="member")
        for role in ROLES[1:]:
            provision_membership(organization=organization, user=people[role], role=member)
    for label in CORE_APPS:
        activate_app(label, organization.pk)
    # activate_app writes the installation directly; the reconciliation is what an activation by
    # the organization's administrator (or the catalog sync after migrate) runs in the same step.
    reconcile_app_profiles(organization_id=organization.pk)
    groups = {}
    with acting_as(people["admin"], organization, source="fixture:clinic-groups") as admin:
        for group_key, profile_id in PROFILES.items():
            group = AccessGroup.objects.get(profile_id=profile_id)
            for role in GROUP_MEMBERS[group_key]:
                membership = Membership.objects.get(user=people[role], is_active=True)
                add_group_member(user=admin, data={"group": group, "membership": membership})
            groups[group_key] = group.pk
    return Side(organization=organization, groups=groups, **people)


def build_clinic(slug: str = "clinic") -> Clinic:
    """Open the Medvita Core apps for every organization and build organizations A and B."""
    from skeleton.testing.applications import open_app

    for label in CORE_APPS:
        open_app(label)
    return Clinic(a=_side("a", slug), b=_side("b", slug))
