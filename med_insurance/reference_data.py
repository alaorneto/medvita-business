"""Reading the TUSS file the operator loads with ``load_insurance_tuss`` (#106).

The file is ``code;term`` or ``code;term;valid_from;valid_until``: one TUSS procedure of table 22 of
the ANS per line, the code in eight digits, the start and end of validity of the term (TISS,
Componente Organizacional) as ``DD/MM/AAAA`` or ``AAAA-MM-DD``, the end possibly empty. ``;``
between the columns, an optional header (first column ``code`` or ``codigo``), UTF-8 (Windows-1252
accepted, as the ANS spreadsheets export). The whole file is checked before anything
is written: the first bad line refuses all of it, and the message names the line, never its text.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

from .services import is_tuss_code

MAX_ROWS = 100_000
MAX_BYTES = 20 * 1024 * 1024
HEADER = {"code", "codigo", "código"}


class ReferenceDataError(ValueError):
    """A TUSS file that does not follow the format; the message names the first bad line."""


def _text(path: Path) -> str:
    if path.stat().st_size > MAX_BYTES:
        raise ReferenceDataError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="strict")


def _day(text: str) -> date | None:
    text = text.strip()
    if not text:
        return None
    for pattern in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, pattern).date()  # noqa: DTZ007 - a calendar day, no time
        except ValueError:
            continue
    raise ValueError(text)


Row = tuple[str, str, date | None, date | None]


def read_tuss(path: Path) -> list[Row]:
    """The ``(code, term, valid_from, valid_until)`` rows of a TUSS file, or ``ReferenceDataError`` at the first bad line."""
    try:
        text = _text(path)
    except UnicodeDecodeError:
        raise ReferenceDataError("The file is neither UTF-8 nor Windows-1252.") from None
    rows: list[Row] = []
    seen: set[str] = set()
    for number, line in enumerate(csv.reader(text.splitlines(), delimiter=";"), start=1):
        if not line or not "".join(line).strip():
            continue
        if number == 1 and line[0].strip().lower() in HEADER:
            continue
        if len(line) not in (2, 4):
            raise ReferenceDataError(f"Line {number}: use code;term or code;term;valid_from;valid_until.")
        code, term = line[0].strip(), " ".join(line[1].split())
        try:
            start, end = (_day(line[2]), _day(line[3])) if len(line) == 4 else (None, None)
        except ValueError:
            raise ReferenceDataError(f"Line {number}: a date of validity is DD/MM/AAAA or AAAA-MM-DD.") from None
        if start is not None and end is not None and end < start:
            raise ReferenceDataError(f"Line {number}: the validity ends before it starts.")
        if not is_tuss_code(code):
            raise ReferenceDataError(f"Line {number}: a TUSS code has 8 digits.")
        if not term or len(term) > 300:
            raise ReferenceDataError(f"Line {number}: the term needs 1 to 300 characters.")
        if code in seen:
            raise ReferenceDataError(f"Line {number}: repeated code.")
        seen.add(code)
        rows.append((code, term, start, end))
        if len(rows) > MAX_ROWS:
            raise ReferenceDataError(f"More than {MAX_ROWS} procedures.")
    if not rows:
        raise ReferenceDataError("The file has no procedure.")
    return rows
