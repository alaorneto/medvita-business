"""The DPS and the cancellation request of the national NFS-e, written as canonical XML and signed (#13, #14, #15).

A replacement (#204) is a DPS with the ``subst`` group: the access key of the NFS-e it replaces and
the layout's motive.

The layout is the national one, v1.02 (``DPS_v1.02.xsd``, Anexo I of the national NFS-e). Every
element is written by this module, so the serializer writes the C14N 1.0 form at once: one default
namespace, attributes in order, the C14N escapes, no comment and no blank between elements. The
digest of ``infDPS`` (or ``infPedReg``) and of ``SignedInfo`` are taken over that text, and the
signature is the clinic's A1 by ``SignatureService.sign_digests(algorithm="sha1")``: XMLDSig
enveloped, RSA-SHA1 and SHA-1, as the Manual Integrado asks (§6.2). No XML library is added
(``docs/adr.md``, ADR 1).

The answer of the issuer is read with the standard library, refusing any DTD or entity.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime

NFSE_NS = "http://www.sped.fazenda.gov.br/nfse"
DSIG_NS = "http://www.w3.org/2000/09/xmldsig#"
VERSION = "1.02"
APP_VERSION = "medvita-nfse-0.4"
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
CANCEL_EVENT = "101101"
CANCEL_DESCRIPTION = "Cancelamento de NFS-e"
# The national issuer's ``tpAmb``: 1 production, 2 the restricted production (tests).
ENVIRONMENTS = {"production": "1", "restricted": "2"}
# When the IBSCBS group is required, by the invoice's competence (LC 214/2025; NT 009, E0855): the
# regular regime from 01/10/2026, the Simples Nacional (MEI, ME and EPP) from 2027. A rule by date,
# never by the version of the code (#15).
IBSCBS_FROM = {"1": date(2026, 10, 1), "2": date(2027, 1, 1), "3": date(2027, 1, 1)}
MAX_XML = 1024 * 1024
_SAFE = re.compile(r"<!(DOCTYPE|ENTITY)", re.IGNORECASE)
# Characters XML 1.0 does not allow, dropped from free text (the payer's name, the description).
_INVALID = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class DpsError(Exception):
    """A DPS that cannot be written: ``code`` names the missing or invalid field, never a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------------- canonical XML


def _text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", "&#xD;")


def _attribute(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace('"', "&quot;")
        .replace("\t", "&#x9;")
        .replace("\n", "&#xA;")
        .replace("\r", "&#xD;")
    )


def el(name: str, content: str | Iterable[str | None] = "", attrs: Iterable[tuple[str, str]] = ()) -> str:
    """One element in canonical form: ``content`` is text, or the child elements already written.

    ``attrs`` come in canonical order: the namespace declaration first, then the attributes by name.
    """
    opening = name + "".join(f' {key}="{_attribute(value)}"' for key, value in attrs)
    if isinstance(content, str):
        inner = _text(content)
    else:
        inner = "".join(child for child in content if child)
    return f"<{opening}>{inner}</{name}>"


def clean(value: str, limit: int) -> str:
    """Free text for the DPS: valid XML characters, single spaces, at most ``limit`` characters."""
    text = " ".join(_INVALID.sub("", value or "").split())
    return text[:limit].strip()


def money(cents: int) -> str:
    """Centavos as the layout's decimal (``TSDec15V2``): 15000 is ``150.00``."""
    return f"{cents // 100}.{cents % 100:02d}"


def rate(hundredths: int) -> str:
    """A rate in hundredths of a percent as the layout's decimal: 200 is ``2.00``."""
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def moment(value: datetime) -> str:
    """``TSDateTimeUTC``: local time with the zone's whole-hour offset, no fraction (``-03:00``)."""
    return value.replace(microsecond=0).isoformat()


# ------------------------------------------------------------------------------------------ DPS


@dataclass(frozen=True, slots=True)
class DpsData:
    """What one DPS says, already checked by the app: the emitter, the payer, the service and the taxes."""

    environment: str
    issued_at: datetime
    competence: date
    series: str
    number: int
    municipality: str
    cnpj: str
    municipal_registration: str
    simples: str
    simples_regime: str
    special_regime: str
    payer_document: str
    payer_name: str
    service_code: str
    municipal_service_code: str
    nbs: str
    description: str
    amount: int
    iss_rate: int | None
    simples_rate: int | None
    ibs_cst: str
    ibs_class: str
    operation_code: str
    # The replacement (#204): the access key of the NFS-e replaced, the motive (cMotivo) and its text.
    replaces_key: str = ""
    replace_reason: str = ""
    replace_text: str = ""


# ``TSChaveNFSe`` and ``TSCodJustSubst`` of the layout.
ACCESS_KEY = re.compile(r"[0-9]{9}[0-9A-Z]{14}[0-9]{22}[0-9A-Z]{4}[0-9]")
REPLACE_REASONS = ("01", "02", "03", "04", "05", "99")


def dps_id(municipality: str, cnpj: str, series: str, number: int) -> str:
    """``DPS`` + municipality (7) + inscription kind (2, CNPJ) + CNPJ (14) + series (5) + number (15)."""
    if not re.fullmatch(r"\d{7}", municipality) or not re.fullmatch(r"\d{14}", cnpj):
        raise DpsError("emitter")
    if not re.fullmatch(r"[0-9]{1,4}|[0-8][0-9]{4}", series) or not 0 < number < 10**15:
        raise DpsError("number")
    return f"DPS{municipality}2{cnpj}{int(series):05d}{number:015d}"


def needs_ibscbs(simples: str, competence: date) -> bool:
    """Whether the DPS carries the IBSCBS group, by the competence and the emitter's regime (#15)."""
    start = IBSCBS_FROM.get(simples)
    return start is not None and competence >= start


def _payer(data: DpsData) -> str | None:
    document = data.payer_document
    if not document:
        return None
    if len(document) == 14:
        identity = el("CNPJ", document)
    elif len(document) == 11:
        identity = el("CPF", document)
    else:
        raise DpsError("payer_document")
    name = clean(data.payer_name, 300)
    return el("toma", [identity, el("xNome", name) if name else None])


def _substitution(data: DpsData) -> str | None:
    """The ``subst`` group of a replacement: the replaced NFS-e's key and the motive (``TCSubstituicao``).

    ``xMotivo`` is optional in the layout, from 15 to 255 characters; the app asks for it with "99".
    """
    if not data.replaces_key:
        return None
    if not ACCESS_KEY.fullmatch(data.replaces_key):
        raise DpsError("replaces_key")
    if data.replace_reason not in REPLACE_REASONS:
        raise DpsError("replace_reason")
    text = clean(data.replace_text, 255)
    if (text or data.replace_reason == "99") and len(text) < 15:
        raise DpsError("replace_text")
    return el(
        "subst",
        [
            el("chSubstda", data.replaces_key),
            el("cMotivo", data.replace_reason),
            el("xMotivo", text) if text else None,
        ],
    )


def _taxes(data: DpsData) -> str:
    municipal = el(
        "tribMun",
        [
            el("tribISSQN", "1"),
            el("tpRetISSQN", "1"),
            el("pAliq", rate(data.iss_rate)) if data.iss_rate is not None else None,
        ],
    )
    if data.simples == "3":
        if data.simples_rate is None:
            raise DpsError("simples_rate")
        total = el("totTrib", [el("pTotTribSN", rate(data.simples_rate))])
    else:
        total = el("totTrib", [el("indTotTrib", "0")])
    return el("trib", [municipal, total])


def _ibscbs(data: DpsData) -> str | None:
    if not needs_ibscbs(data.simples, data.competence):
        return None
    if not (
        re.fullmatch(r"\d{3}", data.ibs_cst)
        and re.fullmatch(r"\d{6}", data.ibs_class)
        and re.fullmatch(r"\d{6}", data.operation_code)
    ):
        raise DpsError("ibscbs")
    final = "0" if len(data.payer_document) == 14 else "1"
    return el(
        "IBSCBS",
        [
            el("indFinal", final),
            el("cIndOp", data.operation_code),
            el("valores", [el("trib", [el("CST", data.ibs_cst), el("cClassTrib", data.ibs_class)])]),
        ],
    )


def info_dps(data: DpsData) -> tuple[str, str]:
    """The ``Id`` and the canonical ``infDPS`` (with the default namespace it inherits, as C14N renders it)."""
    identifier = dps_id(data.municipality, data.cnpj, data.series, data.number)
    if data.environment not in ENVIRONMENTS:
        raise DpsError("environment")
    if not re.fullmatch(r"\d{6}", data.service_code) or (data.nbs and not re.fullmatch(r"\d{9}", data.nbs)):
        raise DpsError("service_code")
    if data.municipal_service_code and not re.fullmatch(r"\d{3}", data.municipal_service_code):
        raise DpsError("service_code")
    description = clean(data.description, 2000)
    if not description:
        raise DpsError("description")
    if data.amount <= 0:
        raise DpsError("amount")
    if data.simples not in ("1", "2", "3") or data.special_regime not in ("0", "1", "2", "3", "4", "5", "6", "9"):
        raise DpsError("regime")
    regime = el(
        "regTrib",
        [
            el("opSimpNac", data.simples),
            el("regApTribSN", data.simples_regime) if data.simples == "3" and data.simples_regime else None,
            el("regEspTrib", data.special_regime),
        ],
    )
    provider = el(
        "prest",
        [
            el("CNPJ", data.cnpj),
            el("IM", clean(data.municipal_registration, 15)) if data.municipal_registration else None,
            regime,
        ],
    )
    service = el(
        "serv",
        [
            el("locPrest", [el("cLocPrestacao", data.municipality)]),
            el(
                "cServ",
                [
                    el("cTribNac", data.service_code),
                    el("cTribMun", data.municipal_service_code) if data.municipal_service_code else None,
                    el("cNBS", data.nbs) if data.nbs else None,
                    el("xDescServ", description),
                ],
            ),
        ],
    )
    values = el("valores", [el("vServPrest", [el("vServ", money(data.amount))]), _taxes(data)])
    body = el(
        "infDPS",
        [
            el("tpAmb", ENVIRONMENTS[data.environment]),
            el("dhEmi", moment(data.issued_at)),
            el("verAplic", APP_VERSION),
            el("serie", str(int(data.series))),
            el("nDPS", str(data.number)),
            el("dCompet", data.competence.isoformat()),
            el("tpEmit", "1"),
            el("finNFSe", "0"),
            el("cLocEmi", data.municipality),
            _substitution(data),
            provider,
            _payer(data),
            el("indDest", "0"),
            service,
            values,
            _ibscbs(data),
        ],
        attrs=(("xmlns", NFSE_NS), ("Id", identifier)),
    )
    return identifier, body


# ----------------------------------------------------------------------------------- signature


def signed_info(reference: str, canonical: str) -> str:
    """The canonical ``SignedInfo`` of an enveloped signature over the element with ``Id=reference``."""
    digest = base64.b64encode(hashlib.sha1(canonical.encode("utf-8")).digest()).decode("ascii")  # noqa: S324
    return el(
        "SignedInfo",
        [
            el("CanonicalizationMethod", attrs=(("Algorithm", C14N),)),
            el("SignatureMethod", attrs=(("Algorithm", DSIG_NS + "rsa-sha1"),)),
            el(
                "Reference",
                [
                    el(
                        "Transforms",
                        [
                            el("Transform", attrs=(("Algorithm", DSIG_NS + "enveloped-signature"),)),
                            el("Transform", attrs=(("Algorithm", C14N),)),
                        ],
                    ),
                    el("DigestMethod", attrs=(("Algorithm", DSIG_NS + "sha1"),)),
                    el("DigestValue", digest),
                ],
                attrs=(("URI", "#" + reference),),
            ),
        ],
        attrs=(("xmlns", DSIG_NS),),
    )


def certificate_body(pem: str) -> str:
    """The base64 of the DER inside a PEM certificate, for ``X509Certificate``."""
    lines = [line.strip() for line in pem.strip().splitlines()]
    return "".join(line for line in lines if line and not line.startswith("-----"))


Signer = Callable[[str], str]
"""Signs the SHA-1 (hexadecimal) of the canonical SignedInfo and gives the RAW RSA signature (base64)."""


def signature(reference: str, canonical: str, *, sign: Signer, certificate_pem: str) -> str:
    """The ``Signature`` element: the SignedInfo, the A1's signature over it and the certificate."""
    info = signed_info(reference, canonical)
    value = sign(hashlib.sha1(info.encode("utf-8")).hexdigest())  # noqa: S324
    # Inside ``Signature`` the default namespace is already the XMLDSig one: SignedInfo is written
    # without repeating it, which is what a canonicalizer of the whole document gives too.
    inner = info.replace(f'<SignedInfo xmlns="{DSIG_NS}">', "<SignedInfo>", 1)
    key = el("KeyInfo", [el("X509Data", [el("X509Certificate", certificate_body(certificate_pem))])])
    return el("Signature", [inner, el("SignatureValue", value), key], attrs=(("xmlns", DSIG_NS),))


def signed_dps(data: DpsData, *, sign: Signer, certificate_pem: str) -> tuple[str, str]:
    """The ``Id`` and the whole signed DPS, ready to compress and send."""
    identifier, canonical = info_dps(data)
    body = canonical.replace(f'<infDPS xmlns="{NFSE_NS}" ', "<infDPS ", 1)
    seal = signature(identifier, canonical, sign=sign, certificate_pem=certificate_pem)
    document = f'<DPS xmlns="{NFSE_NS}" versao="{VERSION}">{body}{seal}</DPS>'
    return identifier, document


def signed_cancellation(
    *, environment: str, access_key: str, cnpj: str, when: datetime, reason: str, sign: Signer, certificate_pem: str
) -> str:
    """The ``pedRegEvento`` of the cancellation (``e101101``) of an issued NFS-e, signed (#14)."""
    if (
        not re.fullmatch(r"[0-9]{9}[0-9A-Z]{14}[0-9]{22}[0-9A-Z]{4}[0-9]", access_key)
        or environment not in ENVIRONMENTS
    ):
        raise DpsError("access_key")
    motive = clean(reason, 255)
    if len(motive) < 15:
        raise DpsError("reason")
    identifier = f"PRE{access_key}{CANCEL_EVENT}"
    canonical = el(
        "infPedReg",
        [
            el("tpAmb", ENVIRONMENTS[environment]),
            el("verAplic", APP_VERSION),
            el("dhEvento", moment(when)),
            el("CNPJAutor", cnpj),
            el("chNFSe", access_key),
            el("e101101", [el("xDesc", CANCEL_DESCRIPTION), el("cMotivo", "9"), el("xMotivo", motive)]),
        ],
        attrs=(("xmlns", NFSE_NS), ("Id", identifier)),
    )
    body = canonical.replace(f'<infPedReg xmlns="{NFSE_NS}" ', "<infPedReg ", 1)
    seal = signature(identifier, canonical, sign=sign, certificate_pem=certificate_pem)
    return f'<pedRegEvento xmlns="{NFSE_NS}" versao="{VERSION}">{body}{seal}</pedRegEvento>'


# ------------------------------------------------------------------------------------- transport


def pack(document: str) -> str:
    """GZip and base64, as the national API carries the XML in JSON."""
    return base64.b64encode(gzip.compress(document.encode("utf-8"), mtime=0)).decode("ascii")


def unpack(value: object) -> str:
    """The XML of a ``...XmlGZipB64`` field; empty when it is not one."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        data = gzip.decompress(base64.b64decode(value, validate=True))
    except (ValueError, OSError, EOFError):
        return ""
    if len(data) > MAX_XML:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def parse(document: str) -> ET.Element | None:
    """The root of an XML of the issuer, or ``None``: no DTD, no entity, at most 1 MiB."""
    if not document or len(document) > MAX_XML or _SAFE.search(document):
        return None
    try:
        return ET.fromstring(document)  # noqa: S314 - DTD and entities refused above
    except ET.ParseError:
        return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def find(root: ET.Element | None, *path: str) -> str:
    """The text of the first element at ``path`` (local names, any depth for the first), or empty."""
    if root is None:
        return ""
    nodes = [node for node in root.iter() if _local(node.tag) == path[0]]
    for name in path[1:]:
        nodes = [child for node in nodes for child in node if _local(child.tag) == name]
    return (nodes[0].text or "").strip() if nodes else ""


@dataclass(frozen=True, slots=True)
class IssuedNfse:
    """What the app keeps of an NFS-e the issuer generated: read from its XML, never trusted beyond it."""

    access_key: str
    number: str
    processed_at: str


def read_nfse(document: str) -> IssuedNfse | None:
    """The access key, the number and the time of an NFS-e XML; ``None`` when it is not one."""
    root = parse(document)
    if root is None:
        return None
    info = next((node for node in root.iter() if _local(node.tag) == "infNFSe"), None)
    identifier = info.get("Id", "") if info is not None else ""
    key = identifier[3:] if identifier.startswith("NFS") else ""
    if not re.fullmatch(r"[0-9]{9}[0-9A-Z]{14}[0-9]{22}[0-9A-Z]{4}[0-9]", key):
        return None
    number = find(info, "nNFSe")
    return IssuedNfse(key, number if re.fullmatch(r"[1-9][0-9]{0,12}", number) else "", find(info, "dhProc"))
