"""Snapshots of the test database right after ``clinic`` and the fixtures built only on it (#163).

Every database test recreates schema ``skeleton`` from the ``pg_dump`` of the migrated schema
(``skeleton_db`` in ``conftest.py``) and then almost every one builds the same rows again: ``clinic``
(two organizations, eight people, the four Medvita Core apps) and the ``ready`` or ``scenario`` of its
module (the app activated and set up). That costs seconds per test; the test body, hundredths.

Here the first test of a worker that builds such a chain of fixtures keeps, after each link, a
``pg_dump`` of the schema and a copy of the values built so far. The next tests of the worker that
ask for the same chain recreate the schema from the deepest snapshot they can use, instead of from
the empty template, and get a fresh copy of the values without running those fixtures.

Every test still starts from a schema recreated from scratch by ``skeleton_owner``; only the rows it
starts with are the ones the fixtures would have written. A fixture is a link only when:

- it is ``clinic``, whose only argument is ``skeleton_db``, or a function-scoped fixture without
  ``yield``, ``params`` or ``async`` whose only argument is the previous link (``ready(clinic)``,
  ``scenario(clinic)``): nothing outside the database is left behind, and nothing else changes what
  it builds;
- every fixture set up before it in the test is a previous link or one that never touches the
  database or the clock (``QUIET``, from pytest, pytest-django and xdist, plus the database
  fixtures themselves), or a value of ``@pytest.mark.parametrize``.

Anything else runs as before. A value that cannot be deep-copied turns that link's snapshot off.
``MED_TEST_SNAPSHOTS=0`` turns them all off. The snapshots live in the memory of the worker only.
"""

from __future__ import annotations

import copy
import inspect
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

ENV = "MED_TEST_SNAPSHOTS"
ROOT = "clinic"
ROOT_ARGUMENT = "skeleton_db"
# Set up before the links without touching the database or the clock: pytest's own, pytest-django's
# (its autouse fixtures act only on markers this suite never uses), xdist's and the database's.
QUIET = frozenset(
    {
        "request",
        "monkeypatch",
        "tmp_path",
        "tmp_path_factory",
        "subtests",
        "settings",
        "capsys",
        "capfd",
        "caplog",
        "recwarn",
        "django_db_blocker",
        "django_test_environment",
        "_django_db_marker",
        "_django_setup_unittest",
        "_dj_autoclear_mailbox",
        "_django_clear_site_cache",
        "_django_isolate_apps",
        "_django_set_urlconf",
        "_fail_for_invalid_template_variable",
        "_template_string_if_invalid_marker",
        "_live_server_helper",
        "skeleton_db",
        "_schema_template",
    }
)
QUIET_MODULES = ("_pytest.", "pytest_django.", "xdist.", "conftest")
_PARAMETRIZE = "get_direct_param_fixture_func"


def enabled() -> bool:
    return os.environ.get(ENV, "1") != "0"


@dataclass(frozen=True)
class Snapshot:
    sql: str
    values: tuple[Any, ...]


# This worker's snapshots: the identities of a chain's links, up to one link -> its snapshot, or
# None when that link has none (no pg_dump, or a value that cannot be copied).
_KEPT: dict[tuple[str, ...], Snapshot | None] = {}
_STASH = pytest.StashKey["Plan"]()


@dataclass
class Plan:
    """One test's chain: which links come from a snapshot and which are built, and kept, now."""

    links: tuple[Any, ...]
    keys: tuple[tuple[str, ...], ...]
    dump: Callable[[], str | None]
    seeded: tuple[Any, ...] = ()
    built: list[Any] = field(default_factory=list)

    @property
    def restore_sql(self) -> str | None:
        """The SQL to recreate the schema from, or None for the empty template."""
        if not self.seeded:
            return None
        kept = _KEPT.get(self.keys[len(self.seeded) - 1])
        return kept.sql if kept else None

    def position(self, fixturedef: Any) -> int | None:
        return next((index for index, link in enumerate(self.links) if link is fixturedef), None)

    def built_link(self, position: int, value: Any) -> None:
        """Note the value of link ``position``; the first time the worker builds it, keep its snapshot."""
        if position != len(self.built):
            return  # Never expected: a snapshot out of order would be wrong, so none is kept.
        self.built.append(value)
        key = self.keys[position]
        if position < len(self.seeded) or key in _KEPT:
            return
        try:
            values = copy.deepcopy(tuple(self.built))
        except Exception:  # noqa: BLE001 - a value that cannot be copied only turns this snapshot off
            _KEPT[key] = None
            return
        sql = self.dump()
        _KEPT[key] = Snapshot(sql, values) if sql is not None else None


def _fixturedef(item: Any, name: str) -> Any:
    definitions = item._fixtureinfo.name2fixturedefs.get(name)
    return definitions[-1] if definitions else None


def _identity(fixturedef: Any) -> str:
    function = fixturedef.func
    return f"{function.__module__}:{function.__qualname__}:{fixturedef.baseid}"


def _built_only_on(fixturedef: Any, argument: str) -> bool:
    function = fixturedef.func
    return (
        fixturedef.scope == "function"
        and fixturedef.params is None
        and tuple(fixturedef.argnames) == (argument,)
        and not inspect.isgeneratorfunction(function)
        and not inspect.isasyncgenfunction(function)
        and not inspect.iscoroutinefunction(function)
    )


def chain(item: Any) -> list[tuple[str, Any]]:
    """``clinic`` and, after it, each fixture of the test built only on the previous link."""
    names = list(getattr(item, "fixturenames", ()))
    root = _fixturedef(item, ROOT) if ROOT in names else None
    if root is None or not _built_only_on(root, ROOT_ARGUMENT):
        return []
    links = [(ROOT, root)]
    while True:
        taken = {name for name, _ in links}
        following = [
            (name, fixturedef)
            for name in names
            if name not in taken
            and (fixturedef := _fixturedef(item, name)) is not None
            and _built_only_on(fixturedef, links[-1][0])
        ]
        if len(following) != 1:  # None, or two candidates: the chain ends without guessing.
            return links
        links.append(following[0])


def setup_order(item: Any) -> list[str]:
    """The test's fixtures in the order pytest sets them up: each one after its own arguments."""
    order: list[str] = []
    seen: set[str] = set()

    def visit(name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        fixturedef = _fixturedef(item, name)
        for argument in fixturedef.argnames if fixturedef is not None else ():
            visit(argument)
        order.append(name)

    for name in item.fixturenames:
        visit(name)
    return order


def _quiet(item: Any, name: str) -> bool:
    fixturedef = _fixturedef(item, name)
    if fixturedef is None:
        return name == "request"
    if getattr(fixturedef.func, "__name__", "") == _PARAMETRIZE:
        return True
    return name in QUIET and fixturedef.func.__module__.startswith(QUIET_MODULES)


def usable_chain(item: Any) -> list[tuple[str, Any]]:
    """The links of the chain with nothing but quiet fixtures and earlier links set up before them."""
    order = setup_order(item)
    usable: list[tuple[str, Any]] = []
    for name, fixturedef in chain(item):
        before = order[: order.index(name)]
        earlier = {link for link, _ in usable}
        if any(other not in earlier and not _quiet(item, other) for other in before):
            break
        usable.append((name, fixturedef))
    return usable


def plan(item: Any, dump: Callable[[], str | None]) -> Plan | None:
    """The plan of ``item`` (kept in its stash): the deepest snapshot it can start from, if any."""
    if not enabled():
        return None
    links = usable_chain(item)
    if not links:
        return None
    definitions = tuple(fixturedef for _, fixturedef in links)
    identities = [_identity(fixturedef) for fixturedef in definitions]
    keys = tuple(tuple(identities[: index + 1]) for index in range(len(identities)))
    seeded: tuple[Any, ...] = ()
    for key in reversed(keys):
        kept = _KEPT.get(key)
        if kept is not None:
            seeded = copy.deepcopy(kept.values)  # A fresh copy: a test never sees another's objects.
            break
    result = Plan(links=definitions, keys=keys, dump=dump, seeded=seeded)
    item.stash[_STASH] = result
    return result


def forget(item: Any) -> None:
    if _STASH in item.stash:
        del item.stash[_STASH]


def _plan_of(request: Any) -> Plan | None:
    node = getattr(request, "node", None)
    return node.stash.get(_STASH, None) if isinstance(node, pytest.Item) else None


class Seed:
    """A link that comes from the snapshot takes its copied value instead of running."""

    @pytest.hookimpl(tryfirst=True)
    def pytest_fixture_setup(self, fixturedef: Any, request: Any) -> Any:
        current = _plan_of(request)
        position = current.position(fixturedef) if current else None
        if current is None or position is None or position >= len(current.seeded):
            return None
        for argument in fixturedef.argnames:
            request.getfixturevalue(argument)  # The previous link (or skeleton_db): set up as usual.
        value = current.seeded[position]
        fixturedef.cached_result = (value, fixturedef.cache_key(request), None)
        return value


class Keep:
    """Notes the value of each link that runs and keeps the snapshot the first time it is built."""

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef: Any, request: Any) -> Any:
        value = yield
        current = _plan_of(request)
        position = current.position(fixturedef) if current else None
        if current is not None and position is not None:
            current.built_link(position, value)
        return value


def register(pluginmanager: Any) -> None:
    if not pluginmanager.has_plugin("med-snapshots-seed"):
        pluginmanager.register(Seed(), "med-snapshots-seed")
        pluginmanager.register(Keep(), "med-snapshots-keep")
