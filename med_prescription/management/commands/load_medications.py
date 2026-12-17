"""Load (or refresh) the global medication catalog from a catalog file (#100, ``docs/adr.md``).

The installation loads ``refdata/medicamentos_anvisa.csv`` by itself after ``migrate``; this command is
for another file in the same format (``tools/refdata_medications.py`` builds it from the Anvisa open
data). The whole file is validated before anything is written, in one transaction. A new version adds
and updates products; a product the file no longer has leaves the search (``listed``) and stays in the
table, because a prescription may point to it.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from skeleton.tenancy.context import command_context

FIELDS = (
    "product",
    "active_ingredient",
    "registration",
    "category",
    "therapeutic_class",
    "forms",
    "restriction",
    "hospital_only",
)
VERSION = re.compile(r"^[0-9]{4}-[0-9]{2}$")


class Command(BaseCommand):
    help = "Load or refresh the global medication catalog of the prescription app from a catalog CSV."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # ``--version`` is the month of the catalog here, in place of Django's "show the version" option.
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("path", type=Path)
        parser.add_argument("--version", dest="release", required=True, help="The month of the Anvisa files (AAAA-MM).")
        parser.add_argument("--confirm", action="store_true", help="Write the catalog (without it, only validate).")

    def handle(self, *args, path: Path, release: str, confirm: bool, **options):
        version = release
        from ...reference_data import ReferenceDataError, read_catalog

        if not VERSION.fullmatch(version):
            raise CommandError("The version is the month of the Anvisa files: AAAA-MM.")
        if not path.is_file():
            raise CommandError("File not found.")
        try:
            rows = read_catalog(path)
        except ReferenceDataError as error:
            raise CommandError(str(error)) from None
        if not confirm:
            self.stdout.write(f"{len(rows)} products are valid; nothing was written (use --confirm).")
            return
        from ...models import MedicationProduct
        from ...services import fold

        created = updated = 0
        # The core accepts writes to a global app table only in a system context without organization.
        with command_context(reason="med_prescription:load_medications"), transaction.atomic():
            existing = {row.key: row for row in MedicationProduct.objects.all()}
            new = []
            for row in rows:
                values = {field: row[field] for field in FIELDS}
                values["search_text"] = fold(f"{row['product']} {row['active_ingredient']}")[:820]
                values["version"] = version
                values["listed"] = True
                found = existing.pop(row["key"], None)
                if found is None:
                    new.append(MedicationProduct(key=row["key"], **values))
                    continue
                changed = {field for field, value in values.items() if getattr(found, field) != value}
                if changed:
                    for field in changed:
                        setattr(found, field, values[field])
                    found.save(update_fields=changed)
                    updated += 1
            gone = 0
            for found in existing.values():
                if found.listed:
                    found.listed = False
                    found.save(update_fields={"listed"})
                    gone += 1
            created = len(MedicationProduct.objects.bulk_create(new, batch_size=1000))
        self.stdout.write(f"{created} created, {updated} updated, {gone} no longer listed.")
