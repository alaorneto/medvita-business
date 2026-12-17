"""The reference data that comes with the app (#102, #100, #101): reading the files and loading them after ``migrate``.

``refdata/medicamentos_anvisa.csv`` is built by ``tools/refdata_medications.py`` from the Anvisa open
data, and ``refdata/controlados_rdc_1036_2026.csv`` by ``tools/refdata_controlled.py`` from the text
of the RDC that updates Annex I of Portaria 344/1998 (``refdata/README.md``). After each
``migrate``, the app loads each one with its command (``load_medications``,
``load_controlled_substances``), the same an operator would use, when that version is not in the
database yet. Set ``MED_PRESCRIPTION_REFERENCE_DATA=off`` to keep tables of one's own.
"""

from __future__ import annotations

import csv
import io
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REFDATA = Path(__file__).resolve().parent / "refdata"
CATALOG_FILE = REFDATA / "medicamentos_anvisa.csv"
# The month of the Anvisa files the shipped catalog came from (AAAA-MM).
CATALOG_VERSION = "2026-12"
SWITCH = "MED_PRESCRIPTION_REFERENCE_DATA"
COLUMNS = (
    "product",
    "active_ingredient",
    "registration",
    "category",
    "therapeutic_class",
    "forms",
    "restriction",
    "hospital_only",
)
LIMITS = {
    "product": 200,
    "active_ingredient": 600,
    "registration": 20,
    "category": 40,
    "therapeutic_class": 200,
    "forms": 600,
    "restriction": 300,
}
MAX_ROWS = 50_000
CONTROLLED_FILE = REFDATA / "controlados_rdc_1036_2026.csv"
# The RDC that published the shipped version of Annex I.
CONTROLLED_VERSION = "RDC-1036-2026"
CONTROLLED_COLUMNS = ("substance", "list", "rule", "names", "note")
CONTROLLED_LISTS = ("A1", "A2", "A3", "B1", "B2", "C1", "C2", "C3", "C5", "E", "F1", "F2", "F3", "F4")
CONTROLLED_RULES = ("common", "special", "limit", "notification", "proscribed")
CONTROLLED_LIMITS = {"substance": 120, "names": 400, "note": 400}
MAX_SUBSTANCES = 5_000


class ReferenceDataError(ValueError):
    """A catalog file that does not follow the format; the message names the line."""


def read_catalog(path: Path) -> list[dict[str, Any]]:
    """The rows of a catalog file (UTF-8, ``;``, the header of ``COLUMNS``), validated as a whole."""
    from .services import fold

    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ReferenceDataError("The header must be: " + ";".join(COLUMNS) + ".")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ReferenceDataError(f"Line {number}: wrong number of columns.")
            values = {column: " ".join(row[column].split()) for column in COLUMNS}
            if not values["product"]:
                raise ReferenceDataError(f"Line {number}: product is empty.")
            for column, size in LIMITS.items():
                if len(values[column]) > size:
                    raise ReferenceDataError(f"Line {number}: {column} has more than {size} characters.")
            if values["hospital_only"] not in {"0", "1"}:
                raise ReferenceDataError(f"Line {number}: hospital_only is 0 or 1.")
            key = f"{fold(values['product'])}|{fold(values['active_ingredient'])}"
            if key in seen:
                raise ReferenceDataError(f"Line {number}: repeated product and active ingredient.")
            seen.add(key)
            rows.append({**values, "key": key, "hospital_only": values["hospital_only"] == "1"})
            if len(rows) > MAX_ROWS:
                raise ReferenceDataError(f"More than {MAX_ROWS} products.")
    return rows


def read_controlled(path: Path) -> list[dict[str, Any]]:
    """The rows of a controlled-substance file (UTF-8, ``;``, the header of ``CONTROLLED_COLUMNS``), validated."""
    from .services import fold

    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        if tuple(reader.fieldnames or ()) != CONTROLLED_COLUMNS:
            raise ReferenceDataError("The header must be: " + ";".join(CONTROLLED_COLUMNS) + ".")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ReferenceDataError(f"Line {number}: wrong number of columns.")
            values = {column: " ".join(row[column].split()) for column in CONTROLLED_COLUMNS}
            if not values["substance"]:
                raise ReferenceDataError(f"Line {number}: substance is empty.")
            if values["list"] not in CONTROLLED_LISTS:
                raise ReferenceDataError(f"Line {number}: list is one of " + ", ".join(CONTROLLED_LISTS) + ".")
            if values["rule"] not in CONTROLLED_RULES:
                raise ReferenceDataError(f"Line {number}: rule is one of " + ", ".join(CONTROLLED_RULES) + ".")
            for column, size in CONTROLLED_LIMITS.items():
                if len(values[column]) > size:
                    raise ReferenceDataError(f"Line {number}: {column} has more than {size} characters.")
            key = f"{values['list']}|{fold(values['substance'])}"
            if key in seen:
                raise ReferenceDataError(f"Line {number}: repeated substance in the list.")
            seen.add(key)
            names = [values["substance"], *(name.strip() for name in values["names"].split("|") if name.strip())]
            search = "|".join(dict.fromkeys(fold(name) for name in names))
            rows.append({**values, "key": key[:140], "search_names": search[:600]})
            if len(rows) > MAX_SUBSTANCES:
                raise ReferenceDataError(f"More than {MAX_SUBSTANCES} substances.")
    return rows


def missing() -> bool:
    """Whether the installation lacks the shipped version of the catalog."""
    from .models import MedicationProduct

    return CATALOG_FILE.is_file() and not MedicationProduct.objects.filter(version=CATALOG_VERSION).exists()


def controlled_missing() -> bool:
    """Whether the installation lacks the shipped version of the controlled substances."""
    from .models import ControlledSubstance

    return CONTROLLED_FILE.is_file() and not ControlledSubstance.objects.filter(version=CONTROLLED_VERSION).exists()


def load_missing() -> bool:
    """Load the shipped catalog and controlled substances whose version is missing; whether any was loaded."""
    from django.core.management import call_command

    loaded = False
    # The commands open the system context the core accepts for a global table (only they may).
    if missing():
        call_command(
            "load_medications", str(CATALOG_FILE), "--version", CATALOG_VERSION, "--confirm", stdout=io.StringIO()
        )
        loaded = True
    if controlled_missing():
        call_command(
            "load_controlled_substances",
            str(CONTROLLED_FILE),
            "--version",
            CONTROLLED_VERSION,
            "--confirm",
            stdout=io.StringIO(),
        )
        loaded = True
    return loaded


def load_after_migrate(sender: Any = None, using: str = "default", verbosity: int = 1, **kwargs: Any) -> None:
    """``post_migrate`` of the app: load the shipped catalog when missing, unless turned off."""
    if os.environ.get(SWITCH, "").strip().lower() in {"off", "0", "false", "no"}:
        return
    if using != "default":
        return
    if load_missing() and verbosity:
        logger.info(
            "med_prescription.reference_data_loaded",
            extra={"version": CATALOG_VERSION, "controlled_version": CONTROLLED_VERSION},
        )
