"""The Medvita Business as one suite in a clinic (#276): its apps come on and go off together.

``suite.json`` sits above the apps' checkouts, so the core registers the suite here as an
installation does (origin ``development``). ``clinic.activate`` writes one app alone: the state of a
clinic that had only part of the suite on when every member became required.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api.applications import ApplicationAdministrationService
from skeleton.service_api.errors import InvalidInput
from skeleton.service_api.suites import SuiteAdministrationService
from skeleton.system.applications import application_state
from skeleton.testing.applications import open_app
from tests.support import CORE_APPS, PASSWORD, ROLES

SUITE = "io.medvita.business"
ROOT = Path(__file__).resolve().parents[2]
APPS = {path.parent.name for path in ROOT.glob("med_*/manifest.json")}


@pytest.fixture
def offered(clinic) -> Any:
    """The clinic with the suite available to every organization, as the platform offers it."""
    for label in sorted(APPS):
        open_app(label)
    return clinic


def state(clinic, side) -> Any:
    with clinic.as_user(side.admin, side.organization) as admin:
        return SuiteAdministrationService().suite(actor=admin, suite_id=SUITE)


def switch(clinic, side, *, enabled: bool) -> Any:
    revision = state(clinic, side).revision
    with clinic.as_user(side.admin, side.organization) as admin:
        return SuiteAdministrationService().configure(
            actor=admin, suite_id=SUITE, enabled=enabled, expected_revision=revision
        )


def switch_app(clinic, side, label: str, *, enabled: bool) -> Any:
    service = ApplicationAdministrationService()
    with clinic.as_user(side.admin, side.organization) as admin:
        app = service.application(actor=admin, app_label=label)
        return service.configure(
            actor=admin,
            app_label=label,
            enabled=enabled,
            configuration=tuple((item.name, item.value) for item in app.configuration),
            expected_revision=app.revision,
        )


def on(suite) -> set[str]:
    return {member.app_label for member in suite.members if member.enabled}


def test_the_suite_has_no_optional_member() -> None:
    members = json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))["members"]
    assert members["optional"] == []
    assert len(members["required"]) == len(APPS)


def test_the_suite_turns_every_app_on_and_off_at_once(offered) -> None:
    clinic = offered
    before = state(clinic, clinic.a)
    assert before.available and not before.enabled and before.optional == () and on(before) == set()
    after = switch(clinic, clinic.a, enabled=True)
    assert after.enabled and on(after) == APPS
    assert on(state(clinic, clinic.b)) == set()  # B chooses for itself.
    off = switch(clinic, clinic.a, enabled=False)
    assert not off.enabled and on(off) == set()


def test_an_app_of_the_suite_is_never_switched_alone(offered) -> None:
    clinic = offered
    with pytest.raises(InvalidInput):
        switch_app(clinic, clinic.a, "med_messages", enabled=True)
    switch(clinic, clinic.a, enabled=True)
    with pytest.raises(InvalidInput):
        switch_app(clinic, clinic.a, "med_assistant", enabled=False)
    assert on(state(clinic, clinic.a)) == APPS


def test_a_clinic_with_part_of_the_suite_keeps_it_and_turns_the_rest_on(offered) -> None:
    clinic = offered
    part = {"med_signature", "med_messages", "med_nfse"}
    for label in ("med_signature", "med_messages", "med_nfse"):
        clinic.activate(label, clinic.org_a)
    updated = state(clinic, clinic.a)
    assert on(updated) == part and not updated.enabled and updated.available and updated.complete
    with clinic.as_user(clinic.a.admin, clinic.org_a):
        assert all(application_state(label)["effective"] for label in part)  # Still working, not only on.
    assert on(switch(clinic, clinic.a, enabled=True)) == APPS


@pytest.mark.parametrize("role", ROLES)
def test_the_first_screens_answer_with_every_app_on(offered, role) -> None:
    """Every app on and none configured: what a clinic sees right after it activates the suite."""
    clinic = offered
    switch(clinic, clinic.a, enabled=True)
    client = Client(raise_request_exception=False)
    assert client.login(username=getattr(clinic.a, role).email, password=PASSWORD)
    answers = {}
    for path in first_screens(clinic.org_a.pk):
        answers[path] = client.get(path, follow=True).status_code
    assert len(answers) > len(APPS)
    assert {path: code for path, code in answers.items() if code >= 500} == {}
    assert 200 in answers.values()


def first_screens(organization_id: Any) -> list[str]:
    """Every page of the Medvita Core and of these apps that takes only the organization."""
    from django.urls import NoReverseMatch, get_resolver

    found = []
    for namespace in (*CORE_APPS, *sorted(APPS)):
        entry = get_resolver().namespace_dict.get(namespace)
        for pattern in entry[1].url_patterns if entry else ():
            try:
                found.append(reverse(f"{namespace}:{pattern.name}", args=(organization_id,)))
            except NoReverseMatch:
                continue
    return found
