"""Pieces two apps show alike and no app may import from the other (#228): the copies stay equal.

The patient moves an appointment on the portal (``med_portal``) and by the link of a message
(``med_messages``) on the same week of free times. An app imports only another's ``service_api``
(``skeleton.E019``), so the second has a copy; a change of one is a change of both. The same holds
for the clinic at the foot of a page about one appointment (#227).
"""

import ast
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_the_week_of_free_times_is_the_same_in_the_portal_and_in_the_link():
    names = ("med_portal", "med_messages")
    portal, link = ((ROOT / name / "timetable.py").read_text(encoding="utf-8").split("\n", 1)[1] for name in names)
    assert portal == link, "med_portal/timetable.py and med_messages/timetable.py differ below the docstring"
    pages = [(ROOT / name / "templates" / name / "_slot_days.html").read_text(encoding="utf-8") for name in names]
    assert pages[0] == pages[1]


# Who opens a page about one appointment by a public link, and the module that draws it (#227).
FEET = ("med_intake.public", "med_messages.answers", "med_portal.change", "med_reception.public")


def test_the_clinic_of_an_appointment_is_chosen_the_same_way_in_every_link():
    found = set()
    for name in FEET:
        source = (ROOT / f"{name.replace('.', '/')}.py").read_text(encoding="utf-8")
        (function,) = [node for node in ast.parse(source).body if getattr(node, "name", "") == "clinics_of"]
        found.add(ast.get_source_segment(source, function))
    assert len(found) == 1, "clinics_of differs between " + ", ".join(FEET)


@pytest.mark.parametrize("name", FEET)
def test_with_several_practices_the_foot_is_the_one_of_the_appointment(name, monkeypatch):
    from applications.med_scheduling.service_api import SchedulingService

    central = SimpleNamespace(name="Central", address="Rua Um, 1", phone="6130000001")
    north = SimpleNamespace(name="Asa Norte", address="Rua Dois, 2", phone="")
    practices = [central, north]
    monkeypatch.setattr(SchedulingService, "clinic_contacts", lambda self, *, actor: tuple(practices))
    clinics_of = importlib.import_module(f"applications.{name}").clinics_of
    # The notice has the texts as the clinic typed them; the contact has them on one line.
    notice = SimpleNamespace(clinic_name="Asa  Norte", clinic_address="Rua Dois,\n2", clinic_phone="")
    assert clinics_of(notice) == (north,)
    assert clinics_of(None) == (central, north)
    # Changed between the two readings: the patient still gets how to reach the clinic.
    notice.clinic_phone = "6130000002"
    assert clinics_of(notice) == (central, north)
    practices.remove(north)
    assert clinics_of(notice) == (central,)


def test_every_setup_step_says_what_the_person_gains():
    """The setup hub shows the sentence under the step (#227); #230 has the three apps that lack one."""
    missing = set()
    for path in ROOT.glob("med_*/integration.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "SetupStep":
                if "description" not in {keyword.arg for keyword in node.keywords}:
                    missing.add(path.parent.name)
    assert missing <= {"med_prescription", "med_signature", "med_telehealth"}
