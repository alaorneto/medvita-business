"""The medication catalog that comes with the app (#102, #100): reading the file and loading it after ``migrate``.

``refdata/medicamentos_anvisa.csv`` is built by ``tools/refdata_medications.py`` from the Anvisa open
data (``refdata/README.md``). After each ``migrate``, the app loads it with ``load_medications``, the
same command an operator would use, when that version is not in the database yet. Set
``MED_PRESCRIPTION_REFERENCE_DATA=off`` to keep a catalog of one's own.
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


def missing() -> bool:
    """Whether the installation lacks the shipped version of the catalog."""
    from .models import MedicationProduct

    return CATALOG_FILE.is_file() and not MedicationProduct.objects.filter(version=CATALOG_VERSION).exists()


def load_missing() -> bool:
    """Load the shipped catalog when its version is missing; whether it was loaded."""
    from django.core.management import call_command

    if not missing():
        return False
    # The command opens the system context the core accepts for a global table (only it may).
    call_command("load_medications", str(CATALOG_FILE), "--version", CATALOG_VERSION, "--confirm", stdout=io.StringIO())
    return True


def load_after_migrate(sender: Any = None, using: str = "default", verbosity: int = 1, **kwargs: Any) -> None:
    """``post_migrate`` of the app: load the shipped catalog when missing, unless turned off."""
    if os.environ.get(SWITCH, "").strip().lower() in {"off", "0", "false", "no"}:
        return
    if using != "default":
        return
    if load_missing() and verbosity:
        logger.info("med_prescription.reference_data_loaded", extra={"version": CATALOG_VERSION})
