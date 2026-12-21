"""The TISS 04.03.00 domains the batch uses, read from the versioned schema (#108).

Each domain comes from ``tissSimpleTypesV4_03_00.xsd`` itself: the values are its enumerations and
the labels the comments the ANS writes next to them. Only values that the schema enumerates are
offered, so a value the schema refuses (``tipoAtendimento`` 05, only in a comment) never is; and a
value without a label (``tipoAtendimento`` 23) is left out instead of being given an invented one.
"""

from __future__ import annotations

import re
from functools import cache

from lxml import etree

from .validation import SCHEMA_DIR, _SchemaFiles

XSD = "http://www.w3.org/2001/XMLSchema"
SIMPLE_TYPES = "tissSimpleTypesV4_03_00.xsd"

# ``dm_tipoConsulta``; the labels are the comments of the schema.
CONSULTATION_TYPES = (("1", "Primeira"), ("2", "Seguimento"), ("3", "Pré-natal"), ("4", "Por encaminhamento"))
TUSS_PROCEDURES_TABLE = "22"  # dm_tabela: TUSS, procedimentos e eventos em saúde
NOT_ACCIDENT = "9"  # dm_indicadorAcidente
OUTPATIENT = "01"  # dm_regimeAtendimento: ambulatorial
ELECTIVE = "1"  # dm_caraterAtendimento


@cache
def _simple_type(name: str) -> etree._Element:
    parser = etree.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
    parser.resolvers.add(_SchemaFiles())
    root = etree.parse(str(SCHEMA_DIR / SIMPLE_TYPES), parser).getroot()
    found = root.find(f"{{{XSD}}}simpleType[@name='{name}']")
    if found is None:
        raise LookupError(name)
    return found


def _enumerated(name: str) -> tuple[str, ...]:
    return tuple(item.get("value") for item in _simple_type(name).iter(f"{{{XSD}}}enumeration"))


def _comments(name: str) -> str:
    return "\n".join(str(node.text or "") for node in _simple_type(name).iter(etree.Comment))


@cache
def cbos() -> dict[str, str]:
    """``dm_CBOS``: the closed list of CBO-S codes, with the label of the schema's comment."""
    values = _enumerated("dm_CBOS")
    labels = dict(re.findall(r"^(\d{6})\s+(.+?)\s*$", _comments("dm_CBOS"), re.MULTILINE))
    return {code: labels.get(code, code) for code in values}


@cache
def uf_codes() -> dict[str, str]:
    """``dm_UF``: the IBGE code of each UF by its letters (``"SP"`` -> ``"35"``), from the schema's comment."""
    values = set(_enumerated("dm_UF"))
    pairs = re.findall(r"^(\d{2})\s+.+?\s([A-Z]{2})\s*$", _comments("dm_UF"), re.MULTILINE)
    return {letters: code for code, letters in pairs if code in values}


@cache
def service_types() -> tuple[tuple[str, str], ...]:
    """``dm_tipoAtendimento`` of the SP/SADT guide: the enumerated values that the schema names."""
    values = _enumerated("dm_tipoAtendimento")
    text = _comments("dm_tipoAtendimento").split("*", 1)[0]  # the inactivated ones come after
    labels = dict(re.findall(r"^(\d{2})\s+(.+?)\s*$", text, re.MULTILINE))
    return tuple((code, labels[code]) for code in values if code in labels)


@cache
def gloss_reasons() -> dict[str, str]:
    """``dm_tipoGlosa``: the TISS reason of a glosa (TUSS table 38), with the label of the schema's comment."""
    values = _enumerated("dm_tipoGlosa")
    labels = dict(re.findall(r"^(\d{4})\s+(.+?)\s*$", _comments("dm_tipoGlosa"), re.MULTILINE))
    return {code: labels.get(code, code) for code in values if code}


@cache
def protocol_situations() -> dict[str, str]:
    """``dm_statusProtocolo``: the situation of a protocol or a guide in the operator's statement."""
    values = _enumerated("dm_statusProtocolo")
    labels = dict(re.findall(r"^\s*(\d{1,2})\s*-\s*(.+?)\s*$", _comments("dm_statusProtocolo"), re.MULTILINE))
    return {code: labels.get(code, code) for code in values}
