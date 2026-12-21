"""Read the transactions of a bank statement in OFX (#116), 1.x (SGML) or 2.x (XML), and nothing else.

The ADR (#113, "Extrato") chose an own reader: only the ``STMTTRN`` list and the account it belongs
to, read-only, no library. The file is decoded by the charset it declares, falling back to cp1252,
because the banks here often declare one and send another. A transaction's day is the bank's day:
an ``YYYYMMDD`` without time is that day; a time with an offset (or GMT, by the spec, when there is
none) becomes the day in the clinic's zone. Amounts are centavos, positive for money in.

Nothing here touches the database; the caller decides what to keep.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal, InvalidOperation

MAX_BYTES = 2 * 1024 * 1024
MAX_TRANSACTIONS = 5000
FIELD_LIMIT = 255

_TAG = re.compile(r"<(/?)([A-Za-z0-9.]+)>([^<]*)")
_DATE = re.compile(
    r"^(\d{8})(?:(\d{2})(\d{2})(?:(\d{2})(?:\.\d{1,3})?)?)?\s*(?:\[\s*([+-]?\d{1,2}(?:\.\d{1,2})?)(?::[^\]]*)?\])?$"
)
_CHARSET = re.compile(rb"CHARSET\s*:\s*([A-Za-z0-9_-]+)")
_XML_ENCODING = re.compile(rb"<\?xml[^>]*encoding\s*=\s*[\"']([A-Za-z0-9_-]+)[\"']")
_CODEPAGES = {"1252": "cp1252", "8859-1": "latin-1", "iso-8859-1": "latin-1", "utf-8": "utf-8", "none": ""}


class InvalidStatement(ValueError):
    """The file is not an OFX bank statement this reader understands; ``code`` says why, never the content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Transaction:
    """One ``STMTTRN``: the bank's id (``FITID``), its day, centavos (signed) and the bank's text."""

    fitid: str
    posted_on: date
    amount: int
    kind: str
    name: str
    memo: str
    corrects: str = ""
    correct_action: str = ""

    @property
    def description(self) -> str:
        return " · ".join(part for part in (self.name, self.memo) if part)

    def fingerprint(self, account_key: str) -> str:
        """Day, amount and text: the second key against a bank that changes the ``FITID`` between exports."""
        text = re.sub(r"\s+", " ", self.description).strip().casefold()
        raw = f"{account_key}|{self.posted_on.isoformat()}|{self.amount}|{text}"
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Statement:
    """The account (``account_key``, a digest; ``account_hint``, its last four digits) and its transactions."""

    account_key: str
    account_hint: str
    currency: str
    start: date | None
    end: date | None
    transactions: tuple[Transaction, ...]


def decode(data: bytes) -> str:
    """The text of the file: the declared charset (OFX header or XML declaration), else UTF-8, else cp1252."""
    head = data[:2048]
    declared = ""
    match = _XML_ENCODING.search(head) or _CHARSET.search(head)
    if match:
        name = match.group(1).decode("ascii").lower()
        declared = _CODEPAGES.get(name, name)
    for encoding in (declared, "utf-8"):
        if not encoding:
            continue
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("cp1252", errors="replace")


def parse(data: bytes, *, zone: tzinfo) -> Statement:
    """The statement in ``data``; raises InvalidStatement for anything that is not a readable bank statement."""
    if not isinstance(data, bytes | bytearray) or not data:
        raise InvalidStatement("empty")
    if len(data) > MAX_BYTES:
        raise InvalidStatement("too_large")
    text = decode(bytes(data))
    if "<OFX>" not in text.upper():
        raise InvalidStatement("not_ofx")
    account: dict[str, str] = {}
    window: dict[str, str] = {}
    currency = ""
    found: list[Transaction] = []
    current: dict[str, str] | None = None
    stack: list[str] = []
    for closing, raw_tag, raw_value in _TAG.findall(text):
        tag, value = raw_tag.upper(), raw_value.strip()
        if closing:
            if tag == "STMTTRN" and current is not None:
                found.append(_transaction(current, zone))
                current = None
                if len(found) > MAX_TRANSACTIONS:
                    raise InvalidStatement("too_many")
            if tag in stack:  # A leaf's closing tag (2.x) is never on the stack.
                while stack.pop() != tag:
                    pass
            continue
        if tag == "STMTTRN":
            if current is not None:  # An SGML file that never closes the aggregate: the next one closes it.
                found.append(_transaction(current, zone))
            current = {}
            continue
        if not value:
            stack.append(tag)
            continue
        if current is not None:
            current.setdefault(tag, value[:FIELD_LIMIT])
        elif "BANKACCTFROM" in stack or "CCACCTFROM" in stack:
            account.setdefault(tag, value[:FIELD_LIMIT])
        elif tag == "CURDEF":
            currency = value[:3].upper()
        elif tag in ("DTSTART", "DTEND") and "BANKTRANLIST" in stack:
            window.setdefault(tag, value)
    if current is not None:
        found.append(_transaction(current, zone))
    if not account.get("ACCTID"):
        raise InvalidStatement("no_account")
    if not found:
        raise InvalidStatement("no_transactions")
    if currency and currency != "BRL":
        raise InvalidStatement("currency")
    number = re.sub(r"\D", "", account["ACCTID"]) or account["ACCTID"]
    key_source = (
        f"{account.get('BANKID', '').strip()}|{account.get('BRANCHID', '').strip()}|{account['ACCTID'].strip()}"
    )
    return Statement(
        account_key=hashlib.sha256(key_source.encode()).hexdigest(),
        account_hint=number[-4:],
        currency=currency or "BRL",
        start=_day(window["DTSTART"], zone) if window.get("DTSTART") else None,
        end=_day(window["DTEND"], zone) if window.get("DTEND") else None,
        transactions=tuple(found),
    )


def _transaction(fields: dict[str, str], zone: tzinfo) -> Transaction:
    fitid = fields.get("FITID", "").strip()
    if not fitid or not fields.get("DTPOSTED") or not fields.get("TRNAMT"):
        raise InvalidStatement("incomplete_transaction")
    return Transaction(
        fitid=fitid,
        posted_on=_day(fields["DTPOSTED"], zone),
        amount=centavos(fields["TRNAMT"]),
        kind=fields.get("TRNTYPE", "").upper()[:20],
        name=fields.get("NAME", "").strip(),
        memo=fields.get("MEMO", "").strip(),
        corrects=fields.get("CORRECTFITID", "").strip(),
        correct_action=fields.get("CORRECTACTION", "").strip().upper(),
    )


def centavos(raw: str) -> int:
    """``-1.234,56``, ``1234.56`` or ``-50`` as signed centavos; InvalidStatement otherwise."""
    text = raw.strip().replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise InvalidStatement("amount") from error
    if not value.is_finite() or value != value.quantize(Decimal("0.01")) or abs(value) >= Decimal("1000000000"):
        raise InvalidStatement("amount")
    return int(value * 100)


def _day(raw: str, zone: tzinfo) -> date:
    match = _DATE.match(raw.strip())
    if not match:
        raise InvalidStatement("date")
    day, hour, minute, second, offset = match.groups()
    try:
        base = date(int(day[:4]), int(day[4:6]), int(day[6:]))
    except ValueError as error:
        raise InvalidStatement("date") from error
    if hour is None:
        return base  # The bank's day, with no time to move it across midnight.
    try:
        shift = timezone(timedelta(hours=float(offset))) if offset is not None else UTC
        moment = datetime(base.year, base.month, base.day, int(hour), int(minute), int(second or 0), tzinfo=shift)
    except ValueError as error:
        raise InvalidStatement("date") from error
    return moment.astimezone(zone).date()
