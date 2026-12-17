"""Load (or refresh) the global controlled substances from a file of Annex I of Portaria 344/1998 (#101).

The installation loads ``refdata/controlados_rdc_1036_2026.csv`` by itself after ``migrate``; this
command is for the file of a newer RDC in the same format (``tools/refdata_controlled.py`` builds it
from the text of the RDC). The whole file is validated before anything is written, in one transaction.
A new version adds and updates substances; a substance the file no longer has stops deciding the
prescription (``listed``) and stays in the table.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from skeleton.tenancy.context import command_context

VERSION = re.compile(r"^RDC-[0-9]{1,5}-[0-9]{4}$")


class Command(BaseCommand):
    help = "Load or refresh the controlled substances of the prescription app from the CSV of an RDC."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # ``--version`` is the RDC here, in place of Django's "show the version" option.
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("path", type=Path)
        parser.add_argument("--version", dest="release", required=True, help="The RDC of the lists (RDC-1036-2026).")
        parser.add_argument("--confirm", action="store_true", help="Write the table (without it, only validate).")

    def handle(self, *args, path: Path, release: str, confirm: bool, **options):
        from ...reference_data import ReferenceDataError, read_controlled

        if not VERSION.fullmatch(release):
            raise CommandError("The version is the RDC of the lists: RDC-<número>-<ano>.")
        if not path.is_file():
            raise CommandError("File not found.")
        try:
            rows = read_controlled(path)
        except ReferenceDataError as error:
            raise CommandError(str(error)) from None
        if not confirm:
            self.stdout.write(f"{len(rows)} substances are valid; nothing was written (use --confirm).")
            return
        from ...models import ControlledSubstance

        created = updated = gone = 0
        # The core accepts writes to a global app table only in a system context without organization.
        with command_context(reason="med_prescription:load_controlled_substances"), transaction.atomic():
            existing = {row.key: row for row in ControlledSubstance.objects.all()}
            new = []
            for row in rows:
                values = {
                    "substance": row["substance"],
                    "list_code": row["list"],
                    "rule": row["rule"],
                    "names": row["names"],
                    "note": row["note"],
                    "search_names": row["search_names"],
                    "version": release,
                    "listed": True,
                }
                found = existing.pop(row["key"], None)
                if found is None:
                    new.append(ControlledSubstance(key=row["key"], **values))
                    continue
                changed = {field for field, value in values.items() if getattr(found, field) != value}
                if changed:
                    for field in changed:
                        setattr(found, field, values[field])
                    found.save(update_fields=changed)
                    updated += 1
            for found in existing.values():
                if found.listed:
                    found.listed = False
                    found.save(update_fields={"listed"})
                    gone += 1
            created = len(ControlledSubstance.objects.bulk_create(new, batch_size=1000))
        self.stdout.write(f"{created} created, {updated} updated, {gone} no longer listed.")
