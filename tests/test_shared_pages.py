"""Pieces two apps show alike and no app may import from the other (#228): the copies stay equal.

The patient moves an appointment on the portal (``med_portal``) and by the link of a message
(``med_messages``) on the same week of free times. An app imports only another's ``service_api``
(``skeleton.E019``), so the second has a copy; a change of one is a change of both.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_week_of_free_times_is_the_same_in_the_portal_and_in_the_link():
    names = ("med_portal", "med_messages")
    portal, link = ((ROOT / name / "timetable.py").read_text(encoding="utf-8").split("\n", 1)[1] for name in names)
    assert portal == link, "med_portal/timetable.py and med_messages/timetable.py differ below the docstring"
    pages = [(ROOT / name / "templates" / name / "_slot_days.html").read_text(encoding="utf-8") for name in names]
    assert pages[0] == pages[1]
