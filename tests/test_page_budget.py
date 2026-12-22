"""Every screen of the apps of this repository answers within the core's time budget (#142).

The core holds every page, in the core and in the apps, to ``SKELETON_REQUEST_BUDGET_MS`` (300 ms by
default) on the server. In production a page over it leaves ``http.slow_request`` in the log, after
a person has felt it; this test measures the screens here before that, in the mould of the test of
the same name of the Medvita Core.

Each app is measured in a clinic of its own: the scenario of its tests (``med_<app>/tests/scenario.py``)
builds organization A through the public services of the Medvita Core and of the app, and a few
rows more make its lists and record pages show something. Then each person of the clinic
(reception, doctor, finance and administration) opens every route of the app that takes no argument
but the organization (its home, its settings, its setup step and the like) and the pages with an id
the scenario made, and follows their links:

- a link into an app of this repository is measured and followed;
- a link from a page here into a record page of the Medvita Core (a route with an id) is measured, and
  only its links back into these apps are followed: those pages carry the panels and actions of these
  apps (the charge with the Receita Saúde, the patient with the messages, the appointment with the
  room of the teleconsultation). The homes and settings of the Medvita Core, which the menu links
  from every page, are left to the test of the Medvita Core.

A *page* is what the core counts: a ``GET`` answered with HTML that is not a region asked by
``site.js``. One URL of each route is measured per person: requested once to warm up, then ``REPEAT``
times, and the median must stay within the budget. A route over it is measured once more before it
counts, so a passing hiccup of the machine does not fail the test. The Portal do paciente is also
walked as the patient who accepted the invitation.

The network is closed while the pages are measured (``outbound_double``): a page that calls a
provider fails here, as ``skeleton.W062`` would have it. A page that answers with a server error
fails too, unless it is in ``KNOWN_ERRORS`` with its issue.

Time is measured only with the machine to itself: under ``pytest -n`` the test is skipped, the file is
outside the ``testpaths`` and outside the parts of ``tools/test_shard.py``, and the CI runs it alone
after the suite (``.github/workflows/ci.yml``).
"""

from __future__ import annotations

import os
import statistics
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urlsplit

import pytest
from django.conf import settings
from django.http import HttpResponse
from django.test import Client
from django.urls import NoReverseMatch, Resolver404, get_resolver, resolve, reverse
from django.utils import timezone

from applications.med_assistant.tests import scenario as assistant
from applications.med_equipment.tests import scenario as equipment
from applications.med_health_receipt.tests import scenario as health_receipt
from applications.med_insights.tests import scenario as insights
from applications.med_insurance.tests import scenario as insurance
from applications.med_insurance.tests.statement_xml import Line, statement
from applications.med_intake.tests import scenario as intake
from applications.med_interop.tests import labs as interop_labs
from applications.med_interop.tests import scenario as interop
from applications.med_interop.tests import test_lab_results as interop_results
from applications.med_inventory.tests import scenario as inventory
from applications.med_messages.service_api import InboxService
from applications.med_messages.tests import scenario as messages
from applications.med_messages.tests import test_campaigns as campaigns
from applications.med_messages.tests import test_deliveries as deliveries
from applications.med_messages.tests import test_inbox as inbox
from applications.med_nfse.tests import scenario as nfse
from applications.med_online_payments.tests import scenario as online_payments
from applications.med_packages.tests import scenario as packages
from applications.med_payout.tests import scenario as payout
from applications.med_portal.tests import scenario as portal
from applications.med_prescription.tests import scenario as prescription
from applications.med_reception.tests import scenario as reception
from applications.med_records.service_api import RecordsService
from applications.med_signature import backends as signature_backends
from applications.med_signature.tests import scenario as signature
from applications.med_telehealth.tests import scenario as telehealth
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

ROOT = Path(__file__).resolve().parents[1]
# The apps of this repository: every ``med_*`` with a manifest. Each one is measured below.
APPS = tuple(sorted(path.parent.name for path in ROOT.glob("med_*/manifest.json")))
# The Medvita Core: its pages are measured when a page here links to them, for the panels of these apps.
CORE_APPS = ("med_patients", "med_scheduling", "med_records", "med_finance")
PEOPLE = ("reception", "doctor", "finance", "admin")
# The core's default; SKELETON_REQUEST_BUDGET_MS changes it (deployment guide of the core).
DEFAULT_BUDGET_MS = 300
REPEAT = 3
FRAGMENT_HEADER = "X-Skeleton-Fragment"

pytestmark = pytest.mark.skipif(
    bool(os.environ.get("PYTEST_XDIST_WORKER")),
    reason="Time is measured with the machine to itself: run this file without -n.",
)

# Routes measured over the budget, each with the issue that brings it back under. The list only
# shrinks: a route leaves it with the change that makes it fast, and a route not listed here fails
# the test.
KNOWN_OVER: dict[str, int] = {}
# Routes that answer with a server error to some person today, each with the issue that fixes it.
# The crawl reports any other 5xx: a broken screen is not a fast one.
KNOWN_ERRORS: dict[str, int] = {}
# Shown with ``pytest -s``: every page above this share of the budget, for the evidence of a change.
REPORT_SHARE = 0.8
# The fewest routes of its own each app reaches, over the four people (and the patient, in the
# portal): a crawl that stops short of the screens of an app fails instead of passing empty.
MIN_ROUTES = {
    "med_assistant": 5,
    "med_equipment": 6,
    "med_health_receipt": 5,
    "med_insights": 3,
    "med_insurance": 11,
    "med_intake": 11,
    "med_interop": 10,
    "med_inventory": 7,
    "med_messages": 20,
    "med_nfse": 4,
    "med_online_payments": 3,
    "med_packages": 4,
    "med_payout": 6,
    "med_portal": 7,
    "med_prescription": 4,
    "med_reception": 3,
    "med_signature": 3,
    "med_telehealth": 4,
}

# The fixtures of the scenarios that are only fixtures, under names of their own in this module.
assistant_scenario = assistant.scenario
messages_ready = messages.ready
messages_whatsapp = messages.whatsapp
intake_ready = intake.ready
interop_scenario = interop.scenario
nfse_scenario = nfse.scenario
prescription_ready = prescription.ready
signature_ready = signature.ready
telehealth_scenario = telehealth.scenario


@dataclass(frozen=True)
class Prepared:
    """What the scenario of an app made, for the crawl."""

    # Pages with an id where the crawl also starts: of the app, or of the Medvita Core with its panel.
    pages: tuple[str, ...] = ()
    # The patient in the portal, logged in, when the app has pages there.
    portal: Client | None = None


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.hrefs.append(href)


def budget_ms() -> int:
    return int(getattr(settings, "SKELETON_REQUEST_BUDGET_MS", DEFAULT_BUDGET_MS))


def route_of(path: str) -> tuple[str, bool] | None:
    """The route name of ``path`` and whether it is a record page (it takes more than the organization)."""
    try:
        match = resolve(urlsplit(path).path)
    except Resolver404:
        return None
    return match.view_name, bool(set(match.kwargs) - {"organization_id"})


def links(response) -> list[str]:
    parser = _Links()
    parser.feed(response.content.decode())
    hrefs = (urldefrag(href)[0] for href in parser.hrefs)
    return [href for href in hrefs if href.startswith("/") and not href.startswith("//")]


def is_page(response) -> bool:
    return (
        response.status_code == 200
        and response.get("Content-Type", "").startswith("text/html")
        and response.get(FRAGMENT_HEADER) != "1"
    )


def median_ms(request: Callable[[], HttpResponse]) -> float:
    timings = []
    for _ in range(REPEAT):
        started = time.perf_counter()
        response = request()
        timings.append((time.perf_counter() - started) * 1000)
        assert response.status_code == 200
    return statistics.median(timings)


def measured_ms(request: Callable[[], HttpResponse]) -> float:
    elapsed = median_ms(request)
    if elapsed > budget_ms():
        elapsed = min(elapsed, median_ms(request))
    return elapsed


def starts(namespace: str, organization_id: Any) -> list[str]:
    """Every route of ``namespace`` that takes only the organization: its home, settings and setup."""
    _prefix, resolver = get_resolver().namespace_dict[namespace]
    found = []
    for pattern in resolver.url_patterns:
        try:
            found.append(reverse(f"{namespace}:{pattern.name}", args=(organization_id,)))
        except NoReverseMatch:
            continue
    return found


def crawl(client: Client, paths: list[str], own: tuple[str, ...]) -> tuple[dict[str, float], list[str]]:
    """The median of each route the client reaches from ``paths`` (one URL per route), and the
    routes that answered with a server error.

    A route of a namespace in ``own`` is measured and its links followed. A page of the Medvita Core
    is measured when it is one of ``paths``, or a record page (the patient, the charge, the
    appointment) that a page in ``own`` links to, where the panels of these apps are; from it only
    the links into ``own`` are followed. The menu's links to the homes of the Medvita Core are not
    measured here: the test of the Medvita Core measures them.
    """
    queue = deque((path, True) for path in paths)
    seen: set[str] = set()
    timings: dict[str, float] = {}
    errors: list[str] = []
    while queue:
        path, start = queue.popleft()
        found = route_of(path)
        if path in seen or found is None or found[0] in timings:
            continue
        route, record = found
        namespace = route.split(":")[0]
        mine = namespace in own
        if not mine and not (namespace in CORE_APPS and (start or (record and start is None))):
            continue
        seen.add(path)
        response = client.get(path)
        if response.status_code >= 500:
            errors.append(f"{route} ({path}): {response.status_code}")
        if not is_page(response):
            continue
        timings[route] = measured_ms(lambda path=path: client.get(path))
        # ``None``: a link from a page of the app; ``False``: a link from a page of the Medvita Core.
        queue.extend((link, None if mine else False) for link in links(response))
    return timings, errors


def url(clinic, name: str, *args: Any) -> str:
    return reverse(name, args=(clinic.org_a.pk, *args))


# ------------------------------------------------------------------ the data of each app


def _equipment(clinic, request) -> Prepared:
    ready = equipment.build(clinic)
    # Booked before the order: an open order blocks the room of the equipment.
    booked = ready.book(ready.patient())
    item = ready.register(room_id=ready.room.sysid)
    ready.plan(item)
    ready.open(item)
    return Prepared((url(clinic, "med_scheduling:appointment", booked.sysid),))


def _health_receipt(clinic, request) -> Prepared:
    ready = health_receipt.build(clinic)
    ready.configure()
    payment = ready.pay(ready.patient())
    ready.review()
    return Prepared((url(clinic, "med_finance:charge", payment.charge_id),))


def _insights(clinic, request) -> Prepared:
    ready = insights.build(clinic)
    ready.setup()
    booked = ready.book("ana")
    ready.done(booked)
    ready.pay(booked, 25000)
    ready.owed(18000, booked.starts_at.date())
    return Prepared()


def _insurance(clinic, request) -> Prepared:
    ready = insurance.build(clinic)
    operator = ready.priced()
    ready.billing()
    ready.visit("cons")
    ready.visit("exam")
    ready.issue()
    ready.visit("odd")
    made = ready.batch(operator)
    lines = [Line("00000001"), Line("00000002", informed=2_500, released=0, glosses=[(1, 2_500, "1001")])]
    imported = ready.import_statement(operator, statement(lines)).statements[0]
    return Prepared(
        (
            url(clinic, "med_patients:detail", ready.patient.sysid),
            url(clinic, "med_insurance:batch", made.sysid),
            url(clinic, "med_insurance:statement", imported.sysid),
        )
    )


def _intake(clinic, request) -> Prepared:
    ready = request.getfixturevalue("intake_ready")
    patient = ready.patient()
    booked = ready.book(patient)
    ready.request(booked)
    return Prepared(
        (
            url(clinic, "med_intake:clinical", patient.sysid),
            url(clinic, "med_scheduling:appointment", booked.sysid),
            url(clinic, "med_patients:detail", patient.sysid),
        )
    )


def _inventory(clinic, request) -> Prepared:
    ready = inventory.build(clinic)
    ready.buy()
    return Prepared()


def _messages(clinic, request) -> Prepared:
    request.getfixturevalue("messages_whatsapp")
    ready = request.getfixturevalue("messages_ready")
    patient = ready.patient()
    ready.book(patient)
    # The inbox with one conversation, received by the webhook of the number as Meta calls it.
    inbox.setup_inbox(ready)
    deliveries.connect(ready, request.getfixturevalue("settings"))
    assert (
        deliveries.post(ready, inbox.received(inbox.text("wamid.in", inbox.WA_PATIENT, "Bom dia"))).status_code == 200
    )
    run_pending_jobs()
    # And forwarded to the professional (#228), who reaches it from a list of their own.
    (conversation,) = inbox.conversations(ready)
    with clinic.as_user(clinic.a.reception) as actor:
        InboxService().forward(
            actor=actor,
            conversation_id=conversation.sysid,
            to_user_id=clinic.a.doctor.pk,
            expected_revision=conversation.revision,
        )
    # A campaign still to go: only then does the list lead to the page that cancels it.
    campaigns.schedule(ready, send_at=timezone.now() + timedelta(days=1))
    return Prepared(
        (
            url(clinic, "med_messages:patient", patient.sysid),
            url(clinic, "med_patients:detail", patient.sysid),
        )
    )


def _interop(clinic, request) -> Prepared:
    ready = request.getfixturevalue("interop_scenario")
    ready.configure()
    patient = ready.patient()
    ready.dose(patient)
    ready.dose(ready.patient(cpf="", name="Joana Sem Documento"))
    # A laboratory and a result it sent (#42): the queue, the check of the result and Laboratórios.
    interop_results.connect(ready, request.getfixturevalue("settings"))
    interop_results.patient(ready, cpf="52998224725")
    assert interop_results.post(ready, interop_labs.bundle(cpf="52998224725")).status_code == 200
    (received,) = interop_results.rows(ready)
    return Prepared(
        (
            url(clinic, "med_interop:patient", patient.sysid),
            url(clinic, "med_patients:detail", patient.sysid),
            url(clinic, "med_interop:result", received.pk),
        )
    )


def _nfse(clinic, request) -> Prepared:
    ready = request.getfixturevalue("nfse_scenario")
    ready.configure()
    payment = ready.pay(ready.patient())
    ready.review()
    ready.emit(ready.only())
    return Prepared((url(clinic, "med_finance:charge", payment.charge_id),))


def _online_payments(clinic, request) -> Prepared:
    ready = online_payments.build(clinic)
    ready.connect(request.getfixturevalue("settings"))
    ready.link()
    return Prepared((url(clinic, "med_finance:charge", ready.charge.sysid),))


def _packages(clinic, request) -> Prepared:
    ready = packages.build(clinic)
    ready.sell(ready.product())
    return Prepared(
        (
            url(clinic, "med_packages:patient", ready.patient.sysid),
            url(clinic, "med_patients:detail", ready.patient.sysid),
        )
    )


def _payout(clinic, request) -> Prepared:
    ready = payout.build(clinic)
    ready.join("ana")
    ready.revenue_rule("ana", ("ana", "percent", 10000))
    ready.pay("ana", ("C1", 100_000))
    ready.close()
    return Prepared()


def _portal(clinic, request) -> Prepared:
    ready = portal.build(clinic)
    ready.invite(ready.adult)
    _address, path = ready.sent_link()
    client, response = ready.accept(ready.person(portal.ADULT), path)
    assert response.status_code in (200, 302), response.status_code
    return Prepared((url(clinic, "med_patients:detail", ready.adult.sysid),), portal=client)


def _prescription(clinic, request) -> Prepared:
    ready = request.getfixturevalue("prescription_ready")
    draft = ready.start()
    with ready.doctor() as doctor:
        encounter = RecordsService().start_encounter(actor=doctor, chart_id=ready.chart_id, idempotency_key="budget")
    in_encounter = (ready.patient_id, ready.chart_id, encounter.header.sysid)
    return Prepared(
        (
            url(clinic, "med_prescription:edit", draft.header.sysid),
            url(clinic, "med_prescription:new_in_encounter", *in_encounter),
            url(clinic, "med_records:encounter_edit", encounter.header.sysid),
            url(clinic, "med_patients:detail", ready.patient_id),
        )
    )


def _reception(clinic, request) -> Prepared:
    ready = reception.build(clinic)
    booked = ready.book(9)
    ready.add_device("panel", "Painel da recepção")
    return Prepared((url(clinic, "med_scheduling:appointment", booked.sysid),))


def _signature(clinic, request) -> Prepared:
    request.getfixturevalue("signature_ready")
    psc = signature.FakePsc()
    with signature_backends.override("safeid", psc):
        signature.Vault(clinic=clinic, psc=psc).link()
    return Prepared()


def _assistant(clinic, request) -> Prepared:
    ready = request.getfixturevalue("assistant_scenario")
    ready.record()
    ready.work()
    encounter = ready.encounter.header.sysid
    return Prepared(
        (
            url(clinic, "med_assistant:encounter", ready.patient.sysid, ready.chart.sysid, encounter),
            url(clinic, "med_records:encounter_edit", encounter),
        )
    )


def _telehealth(clinic, request) -> Prepared:
    ready = request.getfixturevalue("telehealth_scenario")
    booked = ready.book(9)
    return Prepared(
        (
            url(clinic, "med_telehealth:room", booked.sysid),
            url(clinic, "med_scheduling:appointment", booked.sysid),
        )
    )


PREPARE: dict[str, Callable[[Any, pytest.FixtureRequest], Prepared]] = {
    "med_assistant": _assistant,
    "med_equipment": _equipment,
    "med_health_receipt": _health_receipt,
    "med_insights": _insights,
    "med_insurance": _insurance,
    "med_intake": _intake,
    "med_interop": _interop,
    "med_inventory": _inventory,
    "med_messages": _messages,
    "med_nfse": _nfse,
    "med_online_payments": _online_payments,
    "med_packages": _packages,
    "med_payout": _payout,
    "med_portal": _portal,
    "med_prescription": _prescription,
    "med_reception": _reception,
    "med_signature": _signature,
    "med_telehealth": _telehealth,
}


def test_every_app_of_the_repository_is_measured():
    # A new app enters this test in the issue that creates it (#142).
    assert sorted(PREPARE) == sorted(MIN_ROUTES) == list(APPS)


def person_client(user: Any) -> Client:
    # A server error comes back as a 500 and is reported with its route, as a person would get it.
    client = Client(raise_request_exception=False)
    client.force_login(user)
    return client


@pytest.mark.parametrize("app", sorted(PREPARE))
def test_every_page_of_the_app_answers_within_the_budget(clinic, app, request, settings):
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    side = clinic.a
    prepared = PREPARE[app](clinic, request)
    namespaces = get_resolver().namespace_dict
    own = tuple(namespace for namespace in namespaces if namespace in APPS)
    paths = [path for namespace in own for path in starts(namespace, side.pk)] + list(prepared.pages)
    walks = [(person, person_client(getattr(side, person)), paths, own) for person in PEOPLE]
    if prepared.portal is not None:
        # The patient's pages of the apps, in the portal (``<app>_portal``).
        portal_own = tuple(f"{label}_portal" for label in APPS if f"{label}_portal" in namespaces)
        portal_paths = [path for namespace in portal_own for path in starts(namespace, side.pk)]
        walks.append(("patient", prepared.portal, portal_paths, portal_own))

    budget = budget_ms()
    timings: list[tuple[float, str, str]] = []
    errors: list[str] = []
    with outbound_double():
        for person, client, starting, mine in walks:
            measured, failed = crawl(client, starting, mine)
            timings.extend((ms, person, route) for route, ms in measured.items())
            errors.extend(f"{person} {error}" for error in failed if error.split(" ")[0] not in KNOWN_ERRORS)
    timings.sort(reverse=True)
    reached = {route for _ms, _person, route in timings if route.split(":")[0] in (app, f"{app}_portal")}
    slowest = f"{timings[0][0]:.1f} ms ({timings[0][1]} {timings[0][2]})" if timings else "none"
    print(
        f"\n{app}: {len(timings)} pages (route x person), {len(reached)} routes of the app, slowest {slowest}; "
        f"medians above {REPORT_SHARE:.0%} of {budget} ms:",
        *(
            f"{ms:6.1f} ms  {person} {route}{' (known)' if route in KNOWN_OVER else ''}"
            for ms, person, route in timings
            if ms > budget * REPORT_SHARE
        ),
        sep="\n",
    )

    assert not errors, "Pages with a server error:\n" + "\n".join(errors)
    # The crawl reached the screens of the app: an empty crawl proves nothing.
    assert len(reached) >= MIN_ROUTES[app], (app, sorted(reached))
    over = [
        f"{person} {route}: {ms:.0f} ms" for ms, person, route in timings if ms > budget and route not in KNOWN_OVER
    ]
    assert not over, f"Pages over the {budget} ms budget:\n" + "\n".join(over)
