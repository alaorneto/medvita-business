"""Os retratos do banco depois de ``clinic`` e das fixtures feitas só sobre ela (#163)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from tests import snapshots

# Retratos: a cadeia elegível, nos objetos que o pytest dá a um teste


def skeleton_db():
    return None


def clinic(skeleton_db):
    return None


def ready(clinic):
    return None


def chart(ready):
    return None


def sent(ready, whatsapp):
    return None


def whatsapp():
    yield None


def patient(clinic):
    yield None


def settings():
    return None


skeleton_db.__module__ = clinic.__module__ = "conftest"
settings.__module__ = "pytest_django.fixtures"


def _definition(function: Any, *, scope: str = "function", params: Any = None) -> Any:
    names = tuple(function.__code__.co_varnames[: function.__code__.co_argcount])
    return SimpleNamespace(func=function, scope=scope, params=params, argnames=names, baseid="")


def _item(*names: str, **functions: Any) -> Any:
    known = {"skeleton_db": skeleton_db, "clinic": clinic, **functions}
    definitions = {name: [_definition(function)] for name, function in known.items()}
    closure: list[str] = []

    def visit(name: str) -> None:
        if name in closure:
            return
        closure.append(name)
        for argument in definitions[name][0].argnames if name in definitions else ():
            visit(argument)

    for name in names:
        visit(name)
    return SimpleNamespace(
        fixturenames=closure, _fixtureinfo=SimpleNamespace(name2fixturedefs=definitions), stash=pytest.Stash()
    )


def _names(links: list[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in links]


def test_the_chain_follows_each_fixture_built_only_on_the_previous_one():
    item = _item("chart", ready=ready, chart=chart)
    assert _names(snapshots.usable_chain(item)) == ["clinic", "ready", "chart"]


def test_the_chain_stops_at_a_fixture_with_another_argument_a_yield_or_a_rival():
    assert _names(snapshots.usable_chain(_item("sent", ready=ready, sent=sent, whatsapp=whatsapp))) == [
        "clinic",
        "ready",
    ]
    assert _names(snapshots.usable_chain(_item("patient", patient=patient))) == ["clinic"]
    # Duas fixtures feitas só sobre clinic: a cadeia para em clinic, sem adivinhar.
    assert _names(snapshots.usable_chain(_item("ready", "scenario", ready=ready, scenario=ready))) == ["clinic"]


def test_a_fixture_that_may_touch_the_database_before_a_link_ends_the_chain_there():
    # whatsapp (da app) é montada antes de ready: ready não entra; settings (do pytest-django) não conta.
    assert _names(snapshots.usable_chain(_item("whatsapp", "ready", ready=ready, whatsapp=whatsapp))) == []
    assert _names(snapshots.usable_chain(_item("settings", "ready", ready=ready, settings=settings))) == [
        "clinic",
        "ready",
    ]


def test_without_clinic_or_with_the_variable_off_there_is_no_plan(monkeypatch):
    monkeypatch.setenv(snapshots.ENV, "1")  # The suite may run with them off.
    assert snapshots.plan(_item("whatsapp", whatsapp=whatsapp), lambda: "") is None
    monkeypatch.setenv(snapshots.ENV, "0")
    assert snapshots.plan(_item("ready", ready=ready), lambda: "") is None


def test_a_value_that_cannot_be_copied_turns_its_snapshot_off(monkeypatch):
    monkeypatch.setenv(snapshots.ENV, "1")
    monkeypatch.setattr(snapshots, "_KEPT", {})
    dumps: list[str] = []
    item = _item("ready", ready=ready)
    plan = snapshots.plan(item, lambda: dumps.append("dump") or "SQL")
    assert plan is not None and plan.seeded == () and plan.restore_sql is None
    plan.built_link(0, {"copiable": True})
    plan.built_link(1, threading.Lock())  # A lock cannot be deep-copied.
    assert dumps == ["dump"]
    assert snapshots._KEPT[plan.keys[0]] == snapshots.Snapshot("SQL", ({"copiable": True},))
    assert snapshots._KEPT[plan.keys[1]] is None
    # The next test starts from clinic's snapshot and builds ready again.
    following = snapshots.plan(_item("ready", ready=ready), lambda: "")
    assert following is not None and following.seeded == ({"copiable": True},) and following.restore_sql == "SQL"


# Retratos no banco: dois testes seguidos do mesmo worker

SEEN: dict[str, Any] = {}


def test_a_test_with_the_clinic_writes_more_rows(clinic):
    # Built here or taken from the snapshot: either way the snapshot of clinic exists after it.
    clinic.add_member(clinic.a, "extra@clinic.example.test", "reception")
    SEEN.update(clinic=clinic, organization=clinic.a.pk)


def test_the_next_test_starts_from_the_snapshot_without_what_the_first_wrote(clinic, request):
    from skeleton.accounts.models import User
    from skeleton.tenancy.context import system_context

    if "clinic" not in SEEN:
        pytest.skip("Runs right after the first test of the pair, in the same worker (--dist loadfile).")
    if not snapshots.enabled() or request.getfixturevalue("_schema_template") is None:
        pytest.skip(f"No snapshots: {snapshots.ENV}=0, or no pg_dump and every test migrates.")
    plan = request.node.stash.get(snapshots._STASH, None)
    assert plan is not None and len(plan.seeded) == 1  # The clinic came from the snapshot.
    assert clinic is not SEEN["clinic"] and clinic.a.pk == SEEN["organization"]  # A fresh copy, same rows.
    with system_context(reason="test:snapshots"):
        assert not User.objects.filter(email="extra@clinic.example.test").exists()
        assert User.objects.filter(email=clinic.a.reception.email).exists()
