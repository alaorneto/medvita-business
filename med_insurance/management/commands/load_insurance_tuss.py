"""Load (or refresh) the global TUSS procedures of the Convênios app from a ``code;term[;from;until]`` file (#106).

The operator downloads table 22 (procedures and events) of the TUSS from the ANS and points the
command at it, as ``load_icd10`` of the records does with the ICD-10. The whole file is validated
before anything is written, in one transaction: a bad line refuses all of it. A new version adds
and updates procedures; a code the file no longer has stops being offered (``listed``) and stays in
the table, for the prices and guides that use it.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from skeleton.tenancy.context import command_context

VERSION = re.compile(r"^[0-9]{4}(0[1-9]|1[0-2])$")


class Command(BaseCommand):
    help = "Load or refresh the TUSS procedures of the Convênios app from a code;term[;valid_from;valid_until] file of the ANS."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # ``--version`` is the TUSS release here, in place of Django's "show the version" option.
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("path", type=Path)
        parser.add_argument("--version", dest="release", required=True, help="The TUSS release, AAAAMM (202611).")
        parser.add_argument("--confirm", action="store_true", help="Write the table (without it, only validate).")

    def handle(self, *args, path: Path, release: str, confirm: bool, **options):
        from ...reference_data import ReferenceDataError, read_tuss

        if not VERSION.fullmatch(release):
            raise CommandError("The version is the TUSS release: AAAAMM.")
        if not path.is_file():
            raise CommandError("File not found.")
        try:
            rows = read_tuss(path)
        except ReferenceDataError as error:
            raise CommandError(str(error)) from None
        if not confirm:
            self.stdout.write(f"{len(rows)} procedures are valid; nothing was written (use --confirm).")
            return
        from ...models import TussProcedure
        from ...services import fold

        created = updated = gone = 0
        # The core accepts writes to a global app table only in a system context without organization.
        with command_context(reason="med_insurance:load_insurance_tuss"), transaction.atomic():
            existing = {row.code: row for row in TussProcedure.objects.all()}
            new = []
            for code, term, start, end in rows:
                values = {
                    "term": term,
                    "version": release,
                    "valid_from": start,
                    "valid_until": end,
                    "listed": True,
                    "search_text": fold(f"{code} {term}")[:320],
                }
                found = existing.pop(code, None)
                if found is None:
                    new.append(TussProcedure(code=code, **values))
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
            created = len(TussProcedure.objects.bulk_create(new, batch_size=1000))
        self.stdout.write(f"{created} created, {updated} updated, {gone} no longer listed.")
