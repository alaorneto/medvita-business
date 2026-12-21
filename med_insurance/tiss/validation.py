"""Validation of TISS 04.03.00 messages against the official schemas of the ANS (#224).

The schemas in ``schemas/`` are the ANS's, unchanged (``SOURCE.md``): they are ours and trusted,
and one of them (``xmldsig-core-schema.xsd``, of the W3C) carries a DOCTYPE with an internal
subset, so the schema loader accepts a DOCTYPE but never the network, an external DTD nor a file
outside ``schemas/``. A message to validate is untrusted (the batch we wrote, a statement an
operator sent): it is refused with any DOCTYPE, entity or processing of an external resource, and
above ``MAX_BYTES``. An error says the line, the element and the rule broken, never the value:
the value can be the patient's.

``lxml`` comes with the core (``django-skeleton``), as in the Assinatura digital: the app does not
bundle it (``tests/test_dependencies.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from lxml import etree

VERSION = "4.03.00"
NAMESPACE = "http://www.ans.gov.br/padroes/tiss/schemas"
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
ROOT_SCHEMA = "tissV4_03_00.xsd"
# A batch has up to 100 guides; an SP/SADT guide with many procedures is a few kilobytes.
MAX_BYTES = 5 * 1024 * 1024
MAX_ERRORS = 20

_ELEMENT = re.compile(r"Element '(?:\{[^}]*\})?([\w.-]+)'")
_EXPECTED = re.compile(r"Expected is (?:one of )?\((.*?)\)")
_NAME = re.compile(r"(?:\{[^}]*\})?([\w.-]+)")
_FACET = re.compile(r"\[facet '(\w+)'\]")


class TissXmlError(Exception):
    """The message cannot be read or does not follow the schema; ``issues`` say where, never the value."""

    def __init__(self, issues: tuple[Issue, ...]) -> None:
        self.issues = issues
        super().__init__("; ".join(str(issue) for issue in issues))


@dataclass(frozen=True, slots=True)
class Issue:
    line: int
    element: str
    rule: str

    def __str__(self) -> str:
        where = f"Line {self.line}" if self.line else "The message"
        return f"{where}: {self.element}: {self.rule}" if self.element else f"{where}: {self.rule}"


class _SchemaFiles(etree.Resolver):
    """Only the files of ``schemas/``: nothing from the network nor elsewhere on the disk."""

    def resolve(self, system_url, public_id, context):
        name = Path(str(system_url).replace("file:///", "").replace("file://", "")).name
        local = SCHEMA_DIR / name
        if "://" in str(system_url) and not str(system_url).startswith("file:"):
            raise etree.XMLSchemaParseError(f"Refused a resource outside the schemas: {name}")
        if not local.is_file():
            raise etree.XMLSchemaParseError(f"Refused a resource outside the schemas: {name}")
        return self.resolve_filename(str(local), context)


@cache
def schema() -> etree.XMLSchema:
    """The TISS 04.03.00 schema, loaded once from ``schemas/`` (trusted: our versioned copy)."""
    parser = etree.XMLParser(
        no_network=True, load_dtd=False, dtd_validation=False, resolve_entities=False, huge_tree=False
    )
    parser.resolvers.add(_SchemaFiles())
    document = etree.parse(str(SCHEMA_DIR / ROOT_SCHEMA), parser)
    return etree.XMLSchema(document)


def _untrusted_parser() -> etree.XMLParser:
    return etree.XMLParser(
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        resolve_entities=False,
        huge_tree=False,
        remove_comments=False,
        remove_pis=False,
    )


def _issue(entry: etree._LogEntry) -> Issue:
    """The line, the element and the rule of a libxml2 error, without the quoted value."""
    message = entry.message or ""
    found = _ELEMENT.search(message)
    element = found.group(1) if found else ""
    if "This element is not expected" in message:
        expected = _EXPECTED.search(message)
        names = ", ".join(_NAME.findall(expected.group(1))) if expected else ""
        rule = f"not expected here (expected: {names})" if names else "not expected here"
    elif "Missing child element" in message:
        expected = _EXPECTED.search(message)
        names = ", ".join(_NAME.findall(expected.group(1))) if expected else ""
        rule = f"missing child element ({names})" if names else "missing child element"
    elif facet := _FACET.search(message):
        rule = f"the value breaks the rule {facet.group(1)}"
    elif "is not a valid value" in message:
        rule = "the value is not of the element's type"
    elif "No matching global declaration" in message:
        rule = "not an element of the TISS schema"
    elif "attribute" in message.lower():
        rule = "attribute not allowed"
    else:
        rule = "does not follow the TISS schema"
    return Issue(entry.line or 0, element, rule)


def parse(content: bytes) -> etree._ElementTree:
    """Parse an untrusted message: ``TissXmlError`` for a DOCTYPE, an entity, a size above ``MAX_BYTES``
    or a malformed document."""
    if not isinstance(content, bytes):
        raise TissXmlError((Issue(0, "", "the message must be bytes"),))
    if len(content) > MAX_BYTES:
        raise TissXmlError((Issue(0, "", f"the message passes the limit of {MAX_BYTES} bytes"),))
    head = content[:4096].lstrip(b"\xef\xbb\xbf")
    if head.startswith((b"\xfe\xff", b"\xff\xfe")) or b"\x00" in head:
        raise TissXmlError((Issue(0, "", "use ISO-8859-1 or UTF-8"),))
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise TissXmlError((Issue(0, "", "a DOCTYPE or an entity is not accepted"),))
    try:
        tree = etree.fromstring(content, _untrusted_parser()).getroottree()
    except etree.XMLSyntaxError as error:
        line = error.lineno if isinstance(error.lineno, int) else 0
        raise TissXmlError((Issue(line, "", "malformed XML"),)) from None
    if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
        raise TissXmlError((Issue(0, "", "a DOCTYPE or an entity is not accepted"),))
    return tree


def validate(content: bytes) -> etree._ElementTree:
    """Parse ``content`` as untrusted and validate it against the TISS 04.03.00 schema; return the tree.

    Raises ``TissXmlError`` with at most ``MAX_ERRORS`` issues (line, element, rule; never a value).
    """
    tree = parse(content)
    checker = schema()
    if checker.validate(tree):
        return tree
    issues = tuple(_issue(entry) for entry in list(checker.error_log)[:MAX_ERRORS])
    raise TissXmlError(issues or (Issue(0, "", "does not follow the TISS schema"),))
