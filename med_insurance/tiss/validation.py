"""Validation of TISS 04.03.00 messages against the official schemas of the ANS (#224).

The schemas in ``schemas/`` are the ANS's, unchanged (``SOURCE.md``): they are ours and trusted,
and one of them (``xmldsig-core-schema.xsd``, of the W3C) carries a DOCTYPE with an internal
subset, so the schema loader accepts a DOCTYPE but never the network, an external DTD nor a file
outside ``schemas/``. A message to validate is untrusted (the batch we wrote, a statement an
operator sent): it is refused with any DOCTYPE, entity or processing of an external resource, and
above ``MAX_BYTES``. An error says the line, the element and the rule broken, never the value:
the value can be the patient's. The rule is written in Portuguese (``gettext``): the person who
bills reads it on the page.

``lxml`` comes with the core (``django-skeleton``), as in the Assinatura digital: the app does not
bundle it (``tests/test_dependencies.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from django.utils.translation import gettext
from lxml import etree

VERSION = "4.03.00"
NAMESPACE = "http://www.ans.gov.br/padroes/tiss/schemas"
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
ROOT_SCHEMA = "tissV4_03_00.xsd"
WS_SCHEMA = "tissWebServicesV4_03_00.xsd"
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
        where = gettext("Linha %(line)s") % {"line": self.line} if self.line else gettext("A mensagem")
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
def schema(name: str = ROOT_SCHEMA) -> etree.XMLSchema:
    """A TISS 04.03.00 schema, loaded once from ``schemas/`` (trusted: our versioned copy).

    ``ROOT_SCHEMA`` is the ``mensagemTISS`` of the files; ``WS_SCHEMA`` the webservice messages (#111).
    """
    if name not in (ROOT_SCHEMA, WS_SCHEMA):
        raise ValueError("Unknown TISS schema.")
    parser = etree.XMLParser(
        no_network=True, load_dtd=False, dtd_validation=False, resolve_entities=False, huge_tree=False
    )
    parser.resolvers.add(_SchemaFiles())
    document = etree.parse(str(SCHEMA_DIR / name), parser)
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
        rule = gettext("fora do lugar (esperado: %(names)s)") % {"names": names} if names else gettext("fora do lugar")
    elif "Missing child element" in message:
        expected = _EXPECTED.search(message)
        names = ", ".join(_NAME.findall(expected.group(1))) if expected else ""
        rule = gettext("falta o elemento %(names)s") % {"names": names} if names else gettext("falta um elemento")
    elif facet := _FACET.search(message):
        rule = gettext("o valor não segue a regra %(facet)s do esquema") % {"facet": facet.group(1)}
    elif "is not a valid value" in message:
        rule = gettext("o valor não é do tipo do elemento")
    elif "No matching global declaration" in message:
        rule = gettext("não é um elemento do esquema TISS")
    elif "attribute" in message.lower():
        rule = gettext("atributo não permitido")
    else:
        rule = gettext("não segue o esquema TISS")
    return Issue(entry.line or 0, element, rule)


def parse(content: bytes) -> etree._ElementTree:
    """Parse an untrusted message: ``TissXmlError`` for a DOCTYPE, an entity, a size above ``MAX_BYTES``
    or a malformed document."""
    if not isinstance(content, bytes):
        raise TissXmlError((Issue(0, "", gettext("envie o arquivo XML")),))
    if len(content) > MAX_BYTES:
        limit = MAX_BYTES // (1024 * 1024)
        raise TissXmlError((Issue(0, "", gettext("passa do limite de %(n)s MB") % {"n": limit}),))
    head = content[:4096].lstrip(b"\xef\xbb\xbf")
    if head.startswith((b"\xfe\xff", b"\xff\xfe")) or b"\x00" in head:
        raise TissXmlError((Issue(0, "", gettext("use a codificação ISO-8859-1 ou UTF-8")),))
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise TissXmlError((Issue(0, "", gettext("DOCTYPE e entidades não são aceitos")),))
    try:
        tree = etree.fromstring(content, _untrusted_parser()).getroottree()
    except etree.XMLSyntaxError as error:
        line = error.lineno if isinstance(error.lineno, int) else 0
        raise TissXmlError((Issue(line, "", gettext("o XML está malformado")),)) from None
    if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
        raise TissXmlError((Issue(0, "", gettext("DOCTYPE e entidades não são aceitos")),))
    return tree


def validate(content: bytes) -> etree._ElementTree:
    """Parse ``content`` as untrusted and validate it against the TISS 04.03.00 schema; return the tree.

    Raises ``TissXmlError`` with at most ``MAX_ERRORS`` issues (line, element, rule; never a value).
    """
    tree = parse(content)
    check(tree)
    return tree


def check(node: etree._ElementTree | etree._Element, name: str = ROOT_SCHEMA) -> None:
    """Validate an already parsed message (or one element of it, such as the body of a SOAP envelope)."""
    checker = schema(name)
    if checker.validate(node):
        return
    issues = tuple(_issue(entry) for entry in list(checker.error_log)[:MAX_ERRORS])
    raise TissXmlError(issues or (Issue(0, "", gettext("não segue o esquema TISS")),))
