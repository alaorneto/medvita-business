"""Service API of the Prescription app: the structured prescription of a chart (``docs/spec.md``, ``docs/service-api.md``).

Authorization: the pad is the container. Reading it lets a professional see the prescriptions of the
charts they read; changing it lets them prescribe. The chart decides the rest, through
``RecordsService``: a prescription is read only by who reads the chart's archive (and the read goes
to the chart's trail), and written only by its author while the chart is writable. Issued, the
prescription is a clinical document of the chart (``med_prescription.prescription``), sealed by the
Medvita Core and signed with ICP-Brasil from its panel by the Digital signature app.

A substance of Annex I of Portaria 344/1998 in an item decides the kind (#101): a substance of
lists C1 and C5 (and of the adendos that send it there) makes the prescription a Receita de
Controle Especial in two copies; a substance of a notification list or of a proscribed list keeps
it from being issued here (``docs/spec.md``).

The medication catalog is global and public: any actor of the organization with the app active
searches it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils.translation import gettext

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    Unavailable,
    as_uuid,
    service_method,
)

from . import favorites as favorite_rules
from . import services
from .models import (
    ControlledSubstance,
    MedicationProduct,
    Prescription,
    PrescriptionFavorite,
    PrescriptionPad,
    RenewalRequest,
)

APP_LABEL = "med_prescription"
PAD_TABLE = "med_prescription.prescriptionpad"
PRESCRIPTION_TABLE = "med_prescription.prescription"
# The kind of clinical document an issued prescription is (``register_document_kind``).
DOCUMENT_KIND = "med_prescription.prescription"

__all__ = [
    "DOCUMENT_KIND",
    "ControlledMatch",
    "DraftInfo",
    "DuplicateAlert",
    "FavoriteInfo",
    "ItemControl",
    "MedicationOption",
    "PadInfo",
    "PrescriptionHeader",
    "PrescriptionInfo",
    "PrescriptionItem",
    "PrescriptionReview",
    "PrescriptionService",
    "RenewableInfo",
    "RenewalInfo",
    "SharedLink",
    "SharingInfo",
]

# The public link of the patient (#104), declared in ``runtime.public_links``.
LINK_SCOPE = "download"
QUALIFIED_LINK_SCOPE = f"med_prescription.{LINK_SCOPE}"
TABLE_KEY = "med_prescription.prescription"
# The consent purpose of Medvita Core for notices to the patient, which decides the channel and the contact.
CONTACT_PURPOSE = "med_patients.contact"
# Why the link did not go: the core's ``NOTICE_REASONS`` and this one, a send the provider refused now.
SEND_FAILED = "send_failed"


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True)
class PadInfo:
    """The organization's prescription pad, and whether the actor prescribes."""

    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True)
class MedicationOption:
    """A medicine of the Anvisa catalog, as the search offers it (public data, no patient)."""

    sysid: UUID
    product: str
    active_ingredient: str
    category: str
    therapeutic_class: str
    forms: tuple[str, ...]
    restriction: str
    hospital_only: bool


@dataclass(frozen=True)
class PrescriptionItem:
    """One medicine of a prescription. ``product_ref`` is the ``sysid`` of the catalog row, empty when typed."""

    medication: str
    product_ref: str
    presentation: str
    quantity: str
    route: str
    dosage: str


@dataclass(frozen=True)
class ControlledMatch:
    """A substance of the controlled lists an item names (public data of the RDC, no patient).

    ``rule`` is the prescription it asks for in that item: ``common``, ``special``, ``limit``
    (special up to the limit of the adendo in ``note``), ``notification`` or ``proscribed``.
    """

    substance: str
    list_code: str
    rule: str
    note: str


@dataclass(frozen=True)
class ItemControl:
    """What the controlled lists say about item ``number`` (from 1): its strictest rule and the matches."""

    number: int
    rule: str
    matches: tuple[ControlledMatch, ...]


@dataclass(frozen=True)
class DuplicateAlert:
    """Item ``number`` (from 1) names a medicine already in use in the chart (#103): informative, never a block.

    ``medication_id`` is the ``sysid`` of the medicine in use (``RecordsService().medications``);
    ``name``, ``dose``, ``route`` and ``frequency`` are its text, health data like the items.
    """

    number: int
    medication_id: UUID
    name: str
    dose: str
    route: str
    frequency: str


@dataclass(frozen=True)
class FavoriteInfo:
    """A favorite (one item) or protocol (several items) of the actor (#134): the items, no patient."""

    sysid: UUID
    name: str
    items: tuple[PrescriptionItem, ...]
    revision: int


@dataclass(frozen=True)
class SharingInfo:
    """The patient's link of an issued prescription (#104), without the link itself.

    ``active`` while the link has not expired; ``channel`` is ``email`` when it went by e-mail, "" when
    it was only handed over in the page.
    """

    active: bool
    expires_at: datetime | None
    sent_at: datetime | None
    channel: str


@dataclass(frozen=True)
class SharedLink:
    """The link just issued (#104): ``url`` exists only in this answer (the core keeps only a digest).

    ``signed`` says the link hands over the PDF signed with ICP-Brasil; ``sent`` that it went to the
    patient, by ``channel``; ``reason`` why it did not (a code of ``NOTICE_REASONS`` of Medvita Core,
    or ``send_failed``).
    """

    url: str = dataclass_field(repr=False)
    expires_at: datetime | None = None
    signed: bool = False
    sent: bool = False
    channel: str = ""
    reason: str = ""


@dataclass(frozen=True)
class PrescriptionHeader:
    """A prescription without its items: what the chart's panel lists. ``kind`` is the one chosen, or issued."""

    sysid: UUID
    chart_id: UUID
    status: str
    kind: str
    author_id: UUID
    item_count: int
    document_id: UUID | None
    issued_at: datetime | None
    created_at: datetime
    # The encounter it was written in (#230), when it started there.
    encounter_id: UUID | None = None
    # When its link last went to the patient; none when it never did, or was only handed over.
    sent_at: datetime | None = None


@dataclass(frozen=True)
class DraftInfo:
    """One of the actor's own draft prescriptions (#230), for "Meus rascunhos": how many medicines, never which."""

    sysid: UUID
    chart_id: UUID
    patient_id: UUID
    patient_name: str
    item_count: int
    updated_at: datetime
    # Its draft document in the chart, made at the review or by a replacement: the Prontuário lists that one itself.
    document_id: UUID | None = None


@dataclass(frozen=True)
class PrescriptionInfo:
    """A prescription with its items (health data: the read is recorded in the chart's trail).

    ``kind`` is the kind it is issued as: ``special`` when the author chose it or an item asks for
    it; ``controls`` say, item by item, what the controlled lists found; ``justification`` is the
    CID or diagnosis of art. 60 of Portaria 344/1998 (health data, like the items). ``duplicates``
    are the items that name a medicine already in use in the chart, while the draft is the actor's to
    change (#103).
    """

    header: PrescriptionHeader
    patient_id: UUID
    items: tuple[PrescriptionItem, ...]
    writable: bool
    revision: int
    kind: str
    controls: tuple[ItemControl, ...]
    justification: str
    duplicates: tuple[DuplicateAlert, ...] = ()
    # The patient's link (#104), for an issued prescription only.
    sharing: SharingInfo | None = None


@dataclass(frozen=True)
class RenewableInfo:
    """An issued prescription the person may ask to renew in the portal (#131), with the last request.

    ``medications`` are the names of the items (health data of the patient, shown only to who acts
    for them). ``request_status`` is empty with no request yet; ``refusal`` is the author's reason.
    """

    prescription_id: UUID
    patient_id: UUID
    patient_name: str
    issued_at: datetime
    medications: tuple[str, ...]
    request_id: UUID | None
    request_status: str
    refusal: str


@dataclass(frozen=True)
class RenewalInfo:
    """A renewal request in the author's queue (#131): the source prescription, the patient and the note."""

    sysid: UUID
    source_id: UUID
    chart_id: UUID
    patient_id: UUID
    patient_name: str
    medications: tuple[str, ...]
    note: str
    status: str
    created_at: datetime
    renewal_id: UUID | None
    revision: int
    source_issued_at: datetime | None = None


@dataclass(frozen=True)
class PrescriptionReview:
    """The prescription ready to issue: its draft document and the active allergies its text cites.

    ``allergy_ids`` are the ``sysid`` of the allergies to confirm in ``issue_prescription``; the
    substances are read with ``RecordsService().allergies``, never carried here.
    """

    prescription: PrescriptionInfo
    allergy_ids: tuple[UUID, ...]


# ----------------------------------------------------------------------------------- helpers


def _key(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 120:
        raise InvalidInput({"idempotency_key": [gettext("Use uma chave de 1 a 120 caracteres.")]})
    return value


def _revision(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    return value


def _pad(actor: Any, *, write: bool = False) -> PrescriptionPad:
    """The organization's pad: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(PrescriptionPad, user=actor, action="read").first()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    if write and not _writes(actor, found):
        raise Forbidden(gettext("Você não prescreve nesta organização."))
    return found


def _writes(actor: Any, pad: PrescriptionPad) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(PrescriptionPad, user=actor, action="update").filter(pk=pad.pk).exists()
    except PermissionDenied:
        return False


def _records() -> Any:
    from applications.med_records.service_api import RecordsService

    return RecordsService()


def _row(actor: Any, prescription_id: Any) -> tuple[PrescriptionPad, Prescription, Any]:
    """The pad, the prescription and its chart (``ChartInfo``): NotFound when any is unreadable."""
    pk = as_uuid(prescription_id, field="prescription_id")
    pad = _pad(actor)
    row = Prescription.objects.filter(pk=pk, pad=pad).first()
    if row is None:
        raise NotFound()
    chart = _records().chart(actor=actor, chart_id=row.chart_id)
    return pad, row, chart


def _own_draft(actor: Any, prescription_id: Any, expected_revision: Any) -> tuple[Prescription, Any]:
    revision = _revision(expected_revision)
    pad, row, chart = _row(actor, prescription_id)
    if not _writes(actor, pad) or not chart.writable or row.author != actor.pk:
        raise Forbidden(gettext("Só o autor altera a receita."))
    if row.status != Prescription.Status.DRAFT:
        raise Conflict("issued", gettext("A receita já foi emitida e não muda."))
    if row.revision != revision:
        raise Conflict("stale_revision", gettext("A receita mudou desde que a página abriu."))
    return row, chart


def _replacement_id(actor: Any, pad: PrescriptionPad, document_id: UUID) -> UUID:
    """The one replacement the actor writes of an issued document: asking twice goes on with the same draft."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"med-prescription:replacement:{pad.pk}:{actor.pk}:{document_id}")


def _replaced(actor: Any, document_id: UUID | None) -> str:
    """The code of the issued document that took the place of this one; empty while it stands."""
    return _records().document_header(actor=actor, document_id=document_id).replaced_by_code if document_id else ""


def _favorite_info(row: PrescriptionFavorite) -> FavoriteInfo:
    return FavoriteInfo(row.pk, row.name, _items(row), row.revision)


def _own_favorite(actor: Any, pad: PrescriptionPad, favorite_id: Any) -> PrescriptionFavorite:
    """The actor's active favorite: anyone else's, or a retired one, is NotFound."""
    row = PrescriptionFavorite.objects.filter(
        pk=as_uuid(favorite_id, field="favorite_id"), pad=pad, owner=actor.pk, is_active=True
    ).first()
    if row is None:
        raise NotFound()
    return row


def _items(row: Any) -> tuple[PrescriptionItem, ...]:
    return tuple(
        PrescriptionItem(
            medication=item.get("medication", ""),
            product_ref=item.get("product_ref", ""),
            presentation=item.get("presentation", ""),
            quantity=item.get("quantity", ""),
            route=item.get("route", ""),
            dosage=item.get("dosage", ""),
        )
        for item in row.items or ()
    )


def _header(row: Prescription) -> PrescriptionHeader:
    return PrescriptionHeader(
        sysid=row.sysid,
        chart_id=row.chart_id,
        status=row.status,
        kind=row.kind,
        author_id=row.author,
        item_count=len(row.items or ()),
        document_id=row.document_id,
        issued_at=row.issued_at,
        created_at=row.created_at,
        encounter_id=row.encounter_id,
        sent_at=row.sent_at,
    )


def _substances() -> list[Any]:
    """The listed controlled substances, compiled for ``services.matches``."""
    rows = ControlledSubstance.objects.filter(listed=True).values_list(
        "substance", "list_code", "rule", "search_names", "note"
    )
    return services.compile_substances(
        services.Substance(substance, list_code, rule, tuple(name for name in names.split("|") if name), note)
        for substance, list_code, rule, names, note in rows
    )


def _item_texts(items: list[dict[str, str]]) -> list[str]:
    """Item by item, the medicine as written and, from the catalog, the active ingredient of its product."""
    refs = {}
    for number, item in enumerate(items, start=1):
        try:
            refs[number] = uuid.UUID(item.get("product_ref", "")) if item.get("product_ref") else None
        except ValueError:
            refs[number] = None
    ingredients = dict(
        MedicationProduct.objects.filter(pk__in=[ref for ref in refs.values() if ref]).values_list(
            "pk", "active_ingredient"
        )
    )
    return [
        f"{item.get('medication', '')} {ingredients.get(refs[number], '')}".strip()
        for number, item in enumerate(items, start=1)
    ]


def _controls(items: list[dict[str, str]]) -> tuple[ItemControl, ...]:
    """Item by item, the controlled substances named by the medicine and, from the catalog, its active ingredient."""
    compiled = _substances()
    controls = []
    for number, (item, text) in enumerate(zip(items, _item_texts(items), strict=True), start=1):
        found = services.matches(text, item.get("route", ""), compiled) if compiled else ()
        controls.append(
            ItemControl(
                number=number,
                rule=services.strictest(match.rule for match in found),
                matches=tuple(
                    ControlledMatch(match.substance, match.list_code, match.rule, match.note) for match in found
                ),
            )
        )
    return tuple(controls)


def _duplicates(actor: Any, row: Prescription) -> tuple[DuplicateAlert, ...]:
    """The items that name a medicine in use in the chart (#103), read through ``RecordsService``."""
    items = row.items or []
    if not items:
        return ()
    in_use = [item for item in _records().medications(actor=actor, chart_id=row.chart_id) if item.status == "active"]
    alerts = []
    for number, (item, text) in enumerate(zip(items, _item_texts(items), strict=True), start=1):
        for medication in in_use:
            if services.duplicates(text, item.get("medication", ""), medication.name):
                alerts.append(
                    DuplicateAlert(
                        number,
                        medication.sysid,
                        medication.name,
                        medication.dose,
                        medication.route,
                        medication.frequency,
                    )
                )
    return tuple(alerts)


def _sharing(row: Prescription) -> SharingInfo | None:
    if row.status != Prescription.Status.ISSUED or row.link_id is None:
        return None
    from django.utils import timezone

    active = row.link_expires_at is not None and row.link_expires_at > timezone.now()
    return SharingInfo(active, row.link_expires_at, row.sent_at, row.sent_channel)


def _patient_pdf(actor: Any, row: Prescription) -> tuple[UUID, bool]:
    """The PDF the patient gets: the newest signed one (a PDF the core derived), else the newest one.

    Without an available PDF, it is queued and the share is refused until the core renders it.
    """
    from skeleton.service_api.documents import DocumentService

    pdfs = [
        pdf for pdf in _records().document_pdfs(actor=actor, document_id=row.document_id) if pdf.state == "available"
    ]
    if not pdfs:
        if not any(
            pdf.state == "pending" for pdf in _records().document_pdfs(actor=actor, document_id=row.document_id)
        ):
            _records().issue_document_pdf(
                actor=actor, document_id=row.document_id, idempotency_key=f"med_prescription:{row.pk}"
            )
        raise Conflict("pdf_pending")
    documents = DocumentService()
    for pdf in pdfs:
        if documents.get(actor=actor, document_id=pdf.sysid).derived_from is not None:
            return pdf.sysid, True
    return pdfs[0].sysid, False


def _clinic_date(actor: Any, moment: datetime) -> str:
    """The date in the clinic's zone (Medvita Core), not the active one: outside a page it is UTC."""
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return moment.astimezone(ZoneInfo(clinic_timezone(actor=actor).name)).strftime("%d/%m/%Y")


def _kind(row: Prescription, controls: tuple[ItemControl, ...]) -> str:
    if row.status == Prescription.Status.ISSUED:
        return row.kind
    if row.kind == Prescription.Kind.SPECIAL:
        return Prescription.Kind.SPECIAL
    return services.required_kind(control.rule for control in controls)


def _info(actor: Any, pad: PrescriptionPad, row: Prescription, chart: Any) -> PrescriptionInfo:
    writable = (
        row.status == Prescription.Status.DRAFT and row.author == actor.pk and chart.writable and _writes(actor, pad)
    )
    controls = _controls(row.items or [])
    return PrescriptionInfo(
        header=_header(row),
        patient_id=row.patient_id,
        items=_items(row),
        writable=writable,
        revision=row.revision,
        kind=_kind(row, controls),
        controls=controls,
        justification=row.justification,
        duplicates=_duplicates(actor, row) if writable else (),
        sharing=_sharing(row),
    )


# The issued prescriptions the portal offers to renew (#131): common ones of the last year, at most this many.
RENEWABLE_DAYS = 365
RENEWABLES = 20
RENEWAL_NOTE_LIMIT = 300
REFUSAL_LIMIT = 200
RENEWAL_EVENT = "med_prescription.renewal_requested"
RENEWAL_TABLE = "med_prescription.renewalrequest"


def _medications(row: Prescription) -> tuple[str, ...]:
    return tuple(item.get("medication", "") for item in row.items or () if item.get("medication"))


def _renewables(actor: Any, *, only: UUID | None = None) -> list[tuple[Prescription, Any]]:
    """The common prescriptions issued in the last year to the patients the person acts for, newest first.

    A prescription with an item of a controlled list is never offered (#131: out of scope).
    """
    from django.utils import timezone

    from applications.med_patients.service_api import PatientService
    from skeleton.tenancy.context import current_context

    if not current_context().external:
        raise Forbidden()
    patients = {item.sysid: item for item in PatientService().portal_patients(actor=actor, scope="act")}
    if not patients:
        return []
    rows = Prescription.objects.filter(
        patient_id__in=tuple(patients),
        status=Prescription.Status.ISSUED,
        kind=Prescription.Kind.COMMON,
        issued_at__gte=timezone.now() - timedelta(days=RENEWABLE_DAYS),
    )
    if only is not None:
        rows = rows.filter(pk=only)
    found = []
    for row in rows.order_by("-issued_at", "sysid")[:RENEWABLES]:
        if _kind(row, _controls(row.items or [])) == Prescription.Kind.COMMON:
            found.append((row, patients[row.patient_id]))
    return found


def _renewable_info(row: Prescription, patient: Any, request: RenewalRequest | None) -> RenewableInfo:
    return RenewableInfo(
        prescription_id=row.pk,
        patient_id=row.patient_id,
        patient_name=patient.display_name,
        issued_at=row.issued_at,
        medications=_medications(row),
        request_id=request.pk if request else None,
        request_status=request.status if request else "",
        refusal=request.refusal if request else "",
    )


def _renewal_info(row: RenewalRequest, patient_name: str) -> RenewalInfo:
    return RenewalInfo(
        sysid=row.pk,
        source_id=row.source_id,
        chart_id=row.source.chart_id,
        patient_id=row.patient_id,
        patient_name=patient_name,
        medications=_medications(row.source),
        note=row.note,
        status=row.status,
        created_at=row.created_at,
        renewal_id=row.renewal_id,
        revision=row.revision,
        source_issued_at=row.source.issued_at,
    )


def _patient_names(actor: Any, patient_ids: Any) -> dict[UUID, str]:
    """The names of the patients the actor reads, in one read; whoever is missing is not readable."""
    from applications.med_patients.service_api import PatientService

    ids = tuple(dict.fromkeys(patient_ids))
    if not ids:
        return {}
    return {item.sysid: item.display_name for item in PatientService().summaries(actor=actor, patient_ids=ids)}


def _own_requests(actor: Any, pad: PrescriptionPad) -> Any:
    """The pending requests of the prescriptions the actor issued, with the source prescription."""
    return RenewalRequest.objects.select_related("source").filter(
        pad=pad, author=actor.pk, status=RenewalRequest.Status.PENDING
    )


def _pending_renewal(actor: Any, request_id: Any, expected_revision: Any) -> RenewalRequest:
    """A pending request of the actor's own prescription, locked; anyone else's is NotFound."""
    revision = _revision(expected_revision)
    pad = _pad(actor, write=True)
    row = (
        RenewalRequest.objects.select_for_update()
        .select_related("source")
        .filter(pk=as_uuid(request_id, field="request_id"), pad=pad, author=actor.pk)
        .first()
    )
    if row is None:
        raise NotFound()
    if row.status != RenewalRequest.Status.PENDING:
        raise Conflict("renewal_decided", gettext("O pedido já foi respondido."))
    if row.revision != revision:
        raise Conflict("stale_revision", gettext("O pedido mudou desde que a página abriu."))
    return row


def _record_read(actor: Any, row: Prescription) -> None:
    _records().record_read(
        actor=actor, chart_id=row.chart_id, target_app=APP_LABEL, target_table=PRESCRIPTION_TABLE, target_id=row.pk
    )


def _check_products(items: list[dict[str, str]], errors: dict[str, list[str]]) -> None:
    """A ``product_ref`` must be a listed product of the catalog; a typed medicine leaves it empty."""
    refs = {}
    for number, item in enumerate(items, start=1):
        if item["product_ref"]:
            try:
                refs[number] = uuid.UUID(item["product_ref"])
            except ValueError:
                errors.setdefault(f"items.{number}.product_ref", []).append(
                    gettext("Escolha um medicamento do catálogo.")
                )
    found = set(MedicationProduct.objects.filter(pk__in=refs.values(), listed=True).values_list("pk", flat=True))
    for number, ref in refs.items():
        if ref not in found:
            errors.setdefault(f"items.{number}.product_ref", []).append(gettext("Escolha um medicamento do catálogo."))


def _address(actor: Any, row: Prescription) -> str:
    """The patient's full address from the registry, empty when missing or unreadable (art. 55, b)."""
    from applications.med_patients.service_api import PatientService

    try:
        return services.address_lines(PatientService().get(actor=actor, patient_id=row.patient_id))
    except (NotFound, Forbidden):
        return ""


def _check_issuable(actor: Any, row: Prescription, controls: tuple[ItemControl, ...], kind: str) -> str:
    """Refuse what cannot be issued here; the patient's address of a special prescription, else empty.

    The messages name the item numbers, never the substance: the refusal may reach a log.
    """
    if not row.items:
        raise InvalidInput({"items": [gettext("Inclua ao menos um medicamento.")]})
    proscribed = [str(control.number) for control in controls if control.rule == "proscribed"]
    if proscribed:
        raise Conflict(
            "proscribed",
            gettext("Item %(items)s: substância de uso proscrito no Brasil (Portaria SVS/MS 344/1998, listas E e F).")
            % {"items": ", ".join(proscribed)},
        )
    notified = [str(control.number) for control in controls if control.rule == "notification"]
    if notified:
        raise Conflict(
            "notification_required",
            gettext(
                "Item %(items)s: a substância pede a notificação de receita do talonário oficial, em papel; "
                "esta receita não é emitida aqui."
            )
            % {"items": ", ".join(notified)},
        )
    if kind != Prescription.Kind.SPECIAL:
        return ""
    if len(services.c1_substances(control.matches for control in controls)) > services.MAX_C1 and not row.justification:
        raise InvalidInput(
            {
                "justification": [
                    gettext(
                        "Mais de 3 substâncias da lista C1 (art. 57): escreva a justificativa com o CID ou o "
                        "diagnóstico (Portaria SVS/MS 344/1998, art. 60)."
                    )
                ]
            }
        )
    errors = {
        f"items.{number}.quantity": [
            gettext("Escreva a quantidade em algarismos e por extenso, como 30 (trinta) comprimidos.")
        ]
        for number, item in enumerate(row.items, start=1)
        if not services.quantity_in_words(item["quantity"])
    }
    if errors:
        raise InvalidInput(errors)
    address = _address(actor, row)
    if not address:
        raise Conflict(
            "address_required",
            gettext("A receita de controle especial leva o endereço completo do paciente: complete o cadastro."),
        )
    return address


def _document_text(actor: Any, row: Prescription, kind: str, address: str) -> tuple[str, str]:
    """The title and the text of the clinical document of the prescription."""
    from applications.med_patients.service_api import PatientService

    name = PatientService().header(actor=actor, patient_id=row.patient_id).full_name
    if kind != Prescription.Kind.SPECIAL:
        return gettext("Receita"), services.body(row.items).replace("{{patient_name}}", name)
    text = services.special_body(row.items, address, row.justification).replace("{{patient_name}}", name)
    if len(text) > services.MAX_BODY:
        raise InvalidInput(
            {"items": [gettext("A receita ficou longa demais para as duas vias: divida-a em duas receitas.")]}
        )
    return gettext("Receita de controle especial"), text


def _live_encounter(actor: Any, row: Prescription) -> UUID | None:
    """The encounter the document names (#230): none when its draft was discarded meanwhile."""
    if row.encounter_id is None:
        return None
    try:
        return _records().encounter(actor=actor, encounter_id=row.encounter_id).header.sysid
    except NotFound:
        return None


def _sync_document(actor: Any, row: Prescription, kind: str, address: str) -> Any:
    """The draft clinical document of the prescription, made or brought up to date with the items."""
    records = _records()
    title, text = _document_text(actor, row, kind, address)
    if row.document_id is None:
        document = records.draft_document(
            actor=actor,
            chart_id=row.chart_id,
            kind=DOCUMENT_KIND,
            title=title,
            body=text,
            encounter_id=_live_encounter(actor, row),
            idempotency_key=f"med_prescription:{row.pk}",
        )
        row.document_id = document.header.sysid
        row.save(update_fields={"document"})
        return document
    document = records.document(actor=actor, document_id=row.document_id)
    if document.header.issued:
        raise Conflict("issued", gettext("A receita já foi emitida e não muda."))
    if document.body != text or document.header.title != title:
        document = records.update_document(
            actor=actor,
            document_id=row.document_id,
            title=title,
            body=text,
            expected_revision=document.header.revision,
        )
    return document


# ----------------------------------------------------------------------------------- service


class PrescriptionService(ServiceAPI):
    """The pad, the medication catalog and the prescriptions of the charts."""

    app_label = APP_LABEL

    # ------------------------------------------------------------------ pad

    @service_method(read_only=False, since="0.1.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> PadInfo:
        """Create the organization's pad: the writers prescribe, the readers see the prescriptions.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do receituário.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um receituário criado com outra chave.
        Efeitos: cria o receituário e concede leitura (e alteração aos escritores) aos grupos. A mesma
        chave devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        groups: dict[UUID, tuple[str, ...]] = {}
        for field, value, actions in (
            ("writer_group_ids", writer_group_ids, ("read", "update")),
            ("reader_group_ids", reader_group_ids, ("read",)),
        ):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({field: [gettext("Informe até 20 grupos.")]})
            for item in value:
                groups.setdefault(as_uuid(item, field=field), actions)
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(PrescriptionPad, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-prescription:pad:{organization}:{idempotency_key}")
        existing = PrescriptionPad.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up", gettext("A Prescrição já foi configurada nesta organização."))
            return PadInfo(existing.sysid, existing.name, True, existing.revision)
        pad = PrescriptionPad(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Receituário"),
        )
        pad.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=PAD_TABLE, record_id=pad.pk, action=action, group_id=group
                )
        return PadInfo(pad.sysid, pad.name, True, pad.revision)

    @service_method(read_only=True, since="0.1.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the pad, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return PrescriptionPad.objects.exists()

    @service_method(read_only=True, since="0.1.0")
    def pad(self, *, actor: Any) -> PadInfo:
        """The organization's pad, and whether the actor prescribes.

        Autorização: leitura do receituário.
        Erros: NotFound sem receituário legível.
        Efeitos: nenhum.
        """
        found = _pad(actor)
        return PadInfo(found.sysid, found.name, _writes(actor, found), found.revision)

    # ------------------------------------------------------------------ catalog

    @service_method(read_only=True, since="0.1.0")
    def search_medications(self, *, actor: Any, query: str, limit: int = 20) -> tuple[MedicationOption, ...]:
        """Medicines of the Anvisa catalog whose product or active ingredient has every word of ``query``.

        Sem acento nem caixa; parte de palavra vale ("amoxi"). Só os produtos da última carga
        (``listed``), por nome. Sem catálogo carregado, devolve vazio: a receita aceita o medicamento
        digitado.
        Autorização: qualquer ator da organização com a app ativa (o catálogo é público e global).
        Erros: InvalidInput para busca de menos de 2 ou mais de 100 caracteres, ou limite fora de 1 a 50.
        Efeitos: nenhum.
        """
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 100:
            raise InvalidInput({"query": [gettext("Informe de 2 a 100 caracteres.")]})
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidInput({"limit": [gettext("Use um limite de 1 a 50.")]})
        rows = MedicationProduct.objects.filter(listed=True)
        for word in services.fold(query).split()[:6]:
            rows = rows.filter(search_text__contains=word)
        return tuple(
            MedicationOption(
                sysid=row.sysid,
                product=row.product,
                active_ingredient=row.active_ingredient,
                category=row.category,
                therapeutic_class=row.therapeutic_class,
                forms=tuple(form for form in row.forms.split(" | ") if form),
                restriction=row.restriction,
                hospital_only=row.hospital_only,
            )
            for row in rows.order_by("product", "active_ingredient")[:limit]
        )

    @service_method(read_only=True, since="0.1.0")
    def catalog_version(self, *, actor: Any) -> str:
        """The month of the Anvisa files of the catalog loaded (``AAAA-MM``), empty without one.

        Autorização: qualquer ator da organização com a app ativa.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        row = MedicationProduct.objects.filter(listed=True).order_by("-version").values_list("version", flat=True)
        return row.first() or ""

    # ------------------------------------------------------------------ prescriptions

    @service_method(read_only=False, since="0.1.0")
    def start_prescription(
        self, *, actor: Any, chart_id: UUID, encounter_id: UUID | None = None, idempotency_key: str
    ) -> PrescriptionInfo:
        """Start an empty prescription of the chart, written by the actor.

        ``encounter_id`` (desde 0.6.0) é o atendimento em que ela é escrita: as páginas voltam a ele e
        o documento emitido fica entre os que o atendimento deu ao paciente.
        Autorização: alteração no receituário e no arquivo do prontuário.
        Erros: NotFound para receituário, prontuário ou atendimento ilegível; Forbidden para quem não
        prescreve ou não escreve no prontuário; InvalidInput para chave inválida ou atendimento de
        outro prontuário.
        Efeitos: cria o rascunho. A mesma chave do mesmo ator devolve o mesmo rascunho.
        """
        key = _key(idempotency_key)
        pad = _pad(actor, write=True)
        chart = _records().chart(actor=actor, chart_id=as_uuid(chart_id, field="chart_id"))
        if not chart.writable:
            raise Forbidden(gettext("Você não escreve neste prontuário."))
        encounter = None
        if encounter_id is not None:
            header = _records().encounter(actor=actor, encounter_id=as_uuid(encounter_id, field="encounter_id")).header
            if header.chart_id != chart.sysid:
                raise InvalidInput({"encounter_id": [gettext("O atendimento é de outro prontuário.")]})
            encounter = header.sysid
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-prescription:prescription:{pad.pk}:{actor.pk}:{key}")
        row = Prescription.objects.filter(pk=sysid).first()
        if row is None:
            row = Prescription(
                sysid=sysid,
                organization_id=pad.organization_id,
                pad=pad,
                chart_id=chart.sysid,
                patient_id=chart.patient_id,
                author=actor.pk,
                encounter_id=encounter,
                items=[],
            )
            row.save()
        elif row.chart_id != chart.sysid:
            raise InvalidInput({"idempotency_key": [gettext("A chave já foi usada em outro prontuário.")]})
        return _info(actor, pad, row, chart)

    @service_method(read_only=True, since="0.1.0")
    def prescriptions(self, *, actor: Any, chart_id: UUID) -> tuple[PrescriptionHeader, ...]:
        """The prescriptions of a chart, newest first: issued ones and the actor's own drafts.

        Autorização: leitura do receituário e do arquivo do prontuário.
        Erros: NotFound para receituário ou prontuário ilegível.
        Efeitos: nenhum (sem itens, nada vai para a trilha).
        """
        from django.db.models import Q

        pad = _pad(actor)
        chart = _records().chart(actor=actor, chart_id=as_uuid(chart_id, field="chart_id"))
        rows = Prescription.objects.filter(pad=pad, chart_id=chart.sysid).filter(
            Q(status=Prescription.Status.ISSUED) | Q(author=actor.pk)
        )
        return tuple(_header(row) for row in rows.order_by("-created_at", "sysid")[:100])

    @service_method(read_only=True, since="0.6.0")
    def own_drafts(self, *, actor: Any, limit: int = 50) -> tuple[DraftInfo, ...]:
        """The actor's own draft prescriptions with something written, latest change first (#230).

        Um rascunho sem nenhum medicamento não aparece: não há o que continuar. Só a contagem dos
        medicamentos, nunca quais são: os itens são lidos em ``prescription``, que grava a trilha.
        Autorização: alteração no receituário; só os rascunhos do próprio ator, de pacientes com
        prontuário em um arquivo que ele lê.
        Erros: NotFound sem receituário legível; Forbidden para quem não prescreve; InvalidInput para
        ``limit`` fora de 1 a 100.
        Efeitos: nenhum.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidInput({"limit": [gettext("Informe um limite de 1 a 100.")]})
        pad = _pad(actor, write=True)
        rows = list(
            Prescription.objects.filter(pad=pad, author=actor.pk, status=Prescription.Status.DRAFT)
            .exclude(items=[])
            .order_by("-updated_at", "sysid")[:limit]
        )
        if not rows:
            return ()
        patients = tuple(dict.fromkeys(row.patient_id for row in rows))
        charted = set(_records().charted_patients(actor=actor, patient_ids=patients))
        names = _patient_names(actor, patients)
        return tuple(
            DraftInfo(
                row.sysid,
                row.chart_id,
                row.patient_id,
                names.get(row.patient_id, ""),
                len(row.items or ()),
                row.updated_at,
                row.document_id,
            )
            for row in rows
            if row.patient_id in charted
        )

    @service_method(read_only=True, since="0.6.0")
    def draft_for_document(self, *, actor: Any, document_id: UUID) -> PrescriptionHeader | None:
        """The actor's own draft that writes a clinical document of the chart, for the editor of the kind (#230).

        De um documento em rascunho, a receita que o escreve; de um emitido, a substituição que o ator
        já começou. ``None`` sem nenhuma: o rascunho foi escrito no editor comum, ou nada foi começado.
        Autorização: leitura do receituário e do arquivo do prontuário; só o rascunho do próprio ator.
        Erros: NotFound para receituário ou documento ilegível, ou de outra organização.
        Efeitos: nenhum (sem itens, nada vai para a trilha).
        """
        from django.db.models import Q

        pad = _pad(actor)
        document = _records().document_header(actor=actor, document_id=as_uuid(document_id, field="document_id"))
        row = Prescription.objects.filter(
            Q(document_id=document.sysid) | Q(pk=_replacement_id(actor, pad, document.sysid)),
            pad=pad,
            author=actor.pk,
            status=Prescription.Status.DRAFT,
        ).first()
        return None if row is None else _header(row)

    @service_method(read_only=False, since="0.6.0")
    def replace_prescription(self, *, actor: Any, document_id: UUID) -> PrescriptionInfo:
        """Start the draft that replaces an issued prescription document, with the same items (#230).

        A receita emitida não muda: a nova passa por revisão e emissão, com os mesmos avisos e regras,
        e só então o documento antigo consta como substituído. Um documento emitido pelo editor comum
        não tem itens: a substituição começa em branco.
        Autorização: alteração no receituário e no arquivo do prontuário, e o que o Prontuário pede para
        substituir (``DocumentInfo.can_replace``): ser o autor ou gerir o acesso do arquivo.
        Erros: NotFound para documento ilegível, de outra organização ou de outro tipo; Forbidden para
        quem não prescreve ou não pode substituir; Conflict("not_issued") para rascunho;
        Conflict("already_replaced") quando outro documento já o substituiu.
        Efeitos: cria a receita e o rascunho do documento, que cita o substituído. Pedir de novo devolve o
        mesmo rascunho.
        """
        pad = _pad(actor, write=True)
        original = _records().document(actor=actor, document_id=as_uuid(document_id, field="document_id"))
        header = original.header
        if header.kind != DOCUMENT_KIND:
            raise NotFound()
        if not header.issued:
            raise Conflict("not_issued", gettext("Só um documento emitido é substituído."))
        if header.replaced_by_code:
            raise Conflict("already_replaced", gettext("Este documento já foi substituído por outro."))
        if not original.can_replace:
            raise Forbidden(gettext("Só o autor ou quem gere o arquivo substitui o documento."))
        chart = _records().chart(actor=actor, chart_id=header.chart_id)
        sysid = _replacement_id(actor, pad, header.sysid)
        row = Prescription.objects.filter(pk=sysid).first()
        if row is None:
            source = Prescription.objects.filter(
                pad=pad, document_id=header.sysid, status=Prescription.Status.ISSUED
            ).first()
            draft = _records().replace_document(
                actor=actor, document_id=header.sysid, idempotency_key=f"med_prescription:{sysid}"
            )
            row = Prescription(
                sysid=sysid,
                organization_id=pad.organization_id,
                pad=pad,
                chart_id=header.chart_id,
                patient_id=header.patient_id,
                author=actor.pk,
                encounter_id=header.encounter_id,
                document_id=draft.header.sysid,
                items=[dict(item) for item in source.items or ()] if source else [],
                kind=source.kind if source else Prescription.Kind.COMMON,
                justification=source.justification if source else "",
            )
            row.save()
        return _info(actor, pad, row, chart)

    @service_method(read_only=True, since="0.1.0")
    def prescription(self, *, actor: Any, prescription_id: UUID) -> PrescriptionInfo:
        """A prescription with its items: an issued one, or the actor's own draft.

        Autorização: leitura do receituário e do arquivo do prontuário; o rascunho, só o autor.
        Erros: NotFound para receita, receituário ou prontuário ilegível, e para rascunho de outra pessoa.
        Efeitos: grava a leitura na trilha do prontuário.
        """
        pad, row, chart = _row(actor, prescription_id)
        if row.status == Prescription.Status.DRAFT and row.author != actor.pk:
            raise NotFound()
        _record_read(actor, row)
        return _info(actor, pad, row, chart)

    @service_method(read_only=False, since="0.1.0")
    def update_prescription(
        self,
        *,
        actor: Any,
        prescription_id: UUID,
        items: tuple[dict[str, str], ...],
        expected_revision: int,
        kind: str | None = None,
        justification: str | None = None,
    ) -> PrescriptionInfo:
        """Replace the items of the actor's draft, and the kind when given, with CAS. A row left blank is dropped.

        Cada item: ``medication`` (até 200) e ``dosage`` (posologia, até 500) obrigatórios;
        ``presentation`` (até 120), ``quantity`` e ``route`` (até 60) e ``product_ref``, o ``sysid`` de
        um produto do catálogo ou vazio. Até 20 itens. Uma receita sem item é aceita como rascunho e
        recusada na emissão. ``kind`` é ``common`` ou ``special`` (#101): o autor pode pedir a receita de
        controle especial; um item de lista controlada a pede mesmo com ``common``. ``justification``
        (até 500) é o CID ou o diagnóstico que a receita de controle especial leva acima das
        quantidades da Portaria (art. 60), escrito nas duas vias.
        Autorização: alteração no receituário e no arquivo do prontuário; só o autor.
        Erros: NotFound; Forbidden; InvalidInput com os campos ``items.<n>.<campo>``, ``kind`` ou
        ``justification``;
        Conflict("issued") ou Conflict("stale_revision").
        Efeitos: grava os itens e o tipo.
        """
        row, chart = _own_draft(actor, prescription_id, expected_revision)
        cleaned, errors = services.clean_items(list(items) if isinstance(items, tuple | list) else items)
        _check_products(cleaned, errors)
        if kind is not None and kind not in Prescription.Kind.values:
            errors["kind"] = [gettext("Escolha receita comum ou de controle especial.")]
        if justification is not None:
            if not isinstance(justification, str) or len(justification.strip()) > services.MAX_JUSTIFICATION:
                errors["justification"] = [gettext("Use até 500 caracteres.")]
            else:
                justification = " ".join(justification.split())
        if errors:
            raise InvalidInput(errors)
        changed = set()
        if cleaned != row.items:
            row.items = cleaned
            changed.add("items")
        if kind is not None and kind != row.kind:
            row.kind = kind
            changed.add("kind")
        if justification is not None and justification != row.justification:
            row.justification = justification
            changed.add("justification")
        if changed:
            row.save(update_fields=changed)
        return _info(actor, row.pad, row, chart)

    @service_method(read_only=False, since="0.1.0")
    def review_prescription(self, *, actor: Any, prescription_id: UUID, expected_revision: int) -> PrescriptionReview:
        """Make the draft clinical document of the prescription and say which allergies its text cites.

        O documento do prontuário (``med_prescription.prescription``) recebe o paciente e os itens
        agrupados por via; a comparação com as alergias ativas é a do Prontuário (palavra inteira, sem
        acento nem caixa). A receita de controle especial sai em duas vias, com o endereço do paciente
        e os campos do comprador e do fornecedor (#101).
        Autorização: alteração no receituário e no arquivo do prontuário; só o autor.
        Erros: NotFound; Forbidden; InvalidInput({"items": ...}) sem medicamento ou longa demais;
        InvalidInput({"justification": ...}) com mais de 3 substâncias da lista C1 sem justificativa; InvalidInput({"items.<n>.quantity": ...}) sem a
        quantidade por extenso na receita de controle especial; Conflict("notification_required") ou
        Conflict("proscribed") com item de lista de notificação ou proscrita; Conflict("address_required")
        sem endereço do paciente na receita de controle especial; Conflict("issued") ou
        Conflict("stale_revision").
        Efeitos: cria ou atualiza o rascunho do documento no prontuário.
        """
        row, chart = _own_draft(actor, prescription_id, expected_revision)
        controls = _controls(row.items or [])
        kind = _kind(row, controls)
        address = _check_issuable(actor, row, controls, kind)
        document = _sync_document(actor, row, kind, address)
        alerts = _records().document_allergy_alerts(actor=actor, document_id=document.header.sysid)
        row.refresh_from_db()
        return PrescriptionReview(
            prescription=_info(actor, row.pad, row, chart), allergy_ids=tuple(item.sysid for item in alerts)
        )

    @service_method(read_only=False, since="0.1.0")
    def issue_prescription(
        self,
        *,
        actor: Any,
        prescription_id: UUID,
        expected_revision: int,
        confirmed_allergy_ids: tuple[UUID, ...] = (),
        limits_confirmed: bool = False,
    ) -> PrescriptionInfo:
        """Issue the actor's draft: the clinical document of the chart is issued and sealed by the Prontuário.

        Depois de emitida, a receita é o documento do prontuário: o PDF e a assinatura ICP-Brasil saem
        do painel do documento (Assinatura digital).
        ``limits_confirmed`` diz que o autor conferiu que cada item de substância com limite de adendo
        (codeína, tramadol...) está dentro dele, e por isso vai na receita de controle especial.
        Autorização: alteração no receituário e no arquivo do prontuário; só o autor.
        Erros: os de ``review_prescription``; Conflict("limit_unconfirmed") com item de limite de adendo
        sem ``limits_confirmed``; Conflict("allergy") quando o texto cita uma alergia ativa que não está
        em ``confirmed_allergy_ids`` (o detalhe leva só os ``sysid``); Conflict("professional_required")
        sem ficha de profissional com conselho; Conflict("already_replaced") quando outro documento já
        substituiu o que esta receita substitui.
        Efeitos: emite o documento, publica o ``document_issued`` do Prontuário e marca a receita
        emitida, com o tipo. O link que levava a receita substituída ao paciente é revogado (0.6.0).
        """
        row, _ = _own_draft(actor, prescription_id, expected_revision)
        controls = _controls(row.items or [])
        kind = _kind(row, controls)
        address = _check_issuable(actor, row, controls, kind)
        if not limits_confirmed and any(control.rule == "limit" for control in controls):
            raise Conflict(
                "limit_unconfirmed",
                gettext("Confirme que cada item com limite de adendo está dentro dele para emitir."),
            )
        document = _sync_document(actor, row, kind, address)
        replaces = document.header.replaces_id
        if _replaced(actor, replaces):
            raise Conflict("already_replaced", gettext("Este documento já foi substituído por outro."))
        issued = _records().issue_document(
            actor=actor,
            document_id=document.header.sysid,
            expected_revision=document.header.revision,
            confirmed_allergy_ids=tuple(confirmed_allergy_ids),
        )
        row.refresh_from_db()
        row.status = Prescription.Status.ISSUED
        row.kind = kind
        row.issued_at = issued.header.issued_at
        row.save(update_fields={"status", "kind", "issued_at"})
        if replaces is not None:
            # The patient must not go on reaching the prescription this one corrects.
            for old in Prescription.objects.filter(pad_id=row.pad_id, document_id=replaces, link_id__isnull=False):
                self.revoke_link(actor=actor, prescription_id=old.pk)
        pad, row, chart = _row(actor, row.pk)
        return _info(actor, pad, row, chart)

    @service_method(read_only=True, since="0.1.0")
    def prescription_for_document(self, *, actor: Any, document_id: UUID) -> PrescriptionInfo:
        """The issued prescription that an issued clinical document of the chart carries (#104), for its panel.

        Autorização: leitura do receituário e do arquivo do prontuário.
        Erros: NotFound para documento que não é de receita emitida, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        pad = _pad(actor)
        row = Prescription.objects.filter(
            pad=pad, document_id=as_uuid(document_id, field="document_id"), status=Prescription.Status.ISSUED
        ).first()
        if row is None:
            raise NotFound()
        pad, row, chart = _row(actor, row.pk)
        return _info(actor, pad, row, chart)

    @service_method(read_only=False, since="0.1.0")
    def share_prescription(self, *, actor: Any, prescription_id: UUID) -> SharedLink:
        """Issue the patient's link to the PDF of the issued prescription and send it when allowed (#104, #183).

        O link é um link público do núcleo, com validade de 30 dias, que entrega o PDF assinado com
        ICP-Brasil quando há um (senão, o PDF do documento), conferido com o selo a cada abertura.
        A cada abertura, a app confere também que a receita segue emitida e que o link é o último:
        um link novo revoga o anterior. O aviso vai pelo ``send_notice`` do Medvita Core, com
        ``med_patients.contact``: pelo canal preferido do paciente, conferidos o contato e o
        consentimento, e por quem entrega naquele canal (o e-mail do núcleo, o WhatsApp da
        Mensagens). Ele leva só o primeiro nome, o link e a validade, nunca medicamento ou
        diagnóstico. Sem envio, o link aparece uma vez, para quem prescreve entregá-lo.
        Autorização: alteração no receituário e leitura do arquivo do prontuário e do cadastro.
        Erros: NotFound; Forbidden para quem não prescreve; Conflict("not_issued") para rascunho;
        Conflict("already_replaced") para a receita que outra substituiu (0.6.0);
        Conflict("pdf_pending") sem PDF disponível (o PDF é pedido ao núcleo);
        Conflict("link_unavailable") sem endereço público da organização.
        Efeitos: grava o link, anexa o PDF, revoga o link anterior, pede o aviso ao Medvita Core e
        guarda a validade, a data e o canal do envio na receita. O contato nunca chega aqui além do
        primeiro nome.
        """
        from django.utils import timezone

        from applications.med_patients.service_api import PatientService
        from skeleton.service_api.public_links import PublicLinkService

        pad, row, _ = _row(actor, prescription_id)
        if not _writes(actor, pad):
            raise Forbidden(gettext("Você não prescreve nesta organização."))
        if row.status != Prescription.Status.ISSUED or row.document_id is None:
            raise Conflict("not_issued")
        if _replaced(actor, row.document_id):
            raise Conflict("already_replaced", gettext("Este documento já foi substituído por outro."))
        pdf_id, signed = _patient_pdf(actor, row)
        links = PublicLinkService()
        now = timezone.now()
        link = links.issue(
            actor=actor,
            scope=LINK_SCOPE,
            table_key=TABLE_KEY,
            record_id=row.pk,
            expires_at=now + timedelta(days=services.LINK_DAYS),
        )
        if not link.url:
            raise Conflict("link_unavailable")
        links.attach_document(actor=actor, link_id=link.sysid, document_id=pdf_id)
        if row.link_id is not None:
            try:
                links.revoke(actor=actor, link_id=row.link_id)
            except NotFound:
                pass
        patients = PatientService()
        # Only the first name, for the greeting: the channel and the address stay with Medvita Core.
        contact = patients.contact_for(actor=actor, patient_id=row.patient_id, purpose=CONTACT_PURPOSE)
        sent, reason = False, contact.reason
        if contact.allowed:
            try:
                result = patients.send_notice(
                    actor=actor,
                    patient_id=row.patient_id,
                    purpose=CONTACT_PURPOSE,
                    text=services.share_text(contact.first_name, link.url, _clinic_date(actor, link.expires_at)),
                    idempotency_key=f"med_prescription:link:{link.sysid}",
                )
            except Unavailable:
                reason = SEND_FAILED
            else:
                sent, reason = result.queued, result.reason
        row.link_id = link.sysid
        row.link_expires_at = link.expires_at
        row.sent_at = now if sent else None
        row.sent_channel = contact.channel if sent else ""
        row.save(update_fields={"link_id", "link_expires_at", "sent_at", "sent_channel"})
        return SharedLink(link.url, link.expires_at, signed, sent, row.sent_channel, reason)

    @service_method(read_only=False, since="0.1.0")
    def revoke_link(self, *, actor: Any, prescription_id: UUID) -> PrescriptionInfo:
        """Revoke the patient's link of the prescription (#104): it stops handing over the PDF at once.

        Autorização: alteração no receituário e leitura do arquivo do prontuário.
        Erros: NotFound; Forbidden para quem não prescreve.
        Efeitos: revoga o link no núcleo e o apaga da receita; sem link, nada muda.
        """
        from skeleton.service_api.public_links import PublicLinkService

        pad, row, chart = _row(actor, prescription_id)
        if not _writes(actor, pad):
            raise Forbidden(gettext("Você não prescreve nesta organização."))
        if row.link_id is not None:
            try:
                PublicLinkService().revoke(actor=actor, link_id=row.link_id)
            except NotFound:
                pass
            row.link_id = None
            row.link_expires_at = None
            row.save(update_fields={"link_id", "link_expires_at"})
        return _info(actor, pad, row, chart)

    # ------------------------------------------------------------------ favorites and protocols (#134)

    @service_method(read_only=True, since="0.1.0")
    def favorites(self, *, actor: Any) -> tuple[FavoriteInfo, ...]:
        """The actor's own favorites and protocols, by name (#134); nobody else's.

        Autorização: alteração no receituário (quem prescreve).
        Erros: NotFound sem receituário legível; Forbidden para quem não prescreve.
        Efeitos: nenhum.
        """
        pad = _pad(actor, write=True)
        rows = PrescriptionFavorite.objects.filter(pad=pad, owner=actor.pk, is_active=True).order_by("name", "sysid")
        return tuple(_favorite_info(row) for row in rows[: favorite_rules.MAX_FAVORITES])

    @service_method(read_only=False, since="0.1.0")
    def save_favorite(self, *, actor: Any, name: str, items: tuple[Any, ...], idempotency_key: str) -> FavoriteInfo:
        """Save items as the actor's favorite (one item) or protocol (several) (#134): the items only.

        ``items`` has the shape of ``update_prescription``; nothing of the patient, the chart or the
        prescription they came from is kept.
        Autorização: alteração no receituário (quem prescreve).
        Erros: NotFound; Forbidden; InvalidInput com ``name``, ``items`` (sem item, ou mais de 20) ou
        ``items.<n>.<campo>``, ou acima de 100 favoritos ativos.
        Efeitos: grava o favorito. A mesma chave do mesmo ator devolve o mesmo favorito.
        """
        key = _key(idempotency_key)
        pad = _pad(actor, write=True)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-prescription:favorite:{pad.pk}:{actor.pk}:{key}")
        existing = PrescriptionFavorite.objects.filter(pk=sysid, owner=actor.pk).first()
        if existing is not None:
            return _favorite_info(existing)
        clean, errors = services.clean_items([dict(item) if isinstance(item, dict) else item for item in items])
        label, name_errors = favorite_rules.clean_name(name)
        if name_errors:
            errors["name"] = name_errors
        if not clean and "items" not in errors:
            errors["items"] = [gettext("Inclua ao menos um medicamento no favorito.")]
        active = PrescriptionFavorite.objects.filter(pad=pad, owner=actor.pk, is_active=True).count()
        if active >= favorite_rules.MAX_FAVORITES:
            errors.setdefault("name", []).append(
                gettext("Você já tem %(count)s favoritos: arquive um para salvar outro.")
                % {"count": favorite_rules.MAX_FAVORITES}
            )
        if errors:
            raise InvalidInput(errors)
        row = PrescriptionFavorite(
            sysid=sysid, organization_id=pad.organization_id, pad=pad, owner=actor.pk, name=label, items=clean
        )
        row.save()
        return _favorite_info(row)

    @service_method(read_only=False, since="0.1.0")
    def retire_favorite(self, *, actor: Any, favorite_id: UUID, expected_revision: int) -> FavoriteInfo:
        """Retire one of the actor's favorites (#134): it leaves the list and is kept, never deleted.

        Autorização: alteração no receituário; só quem o salvou.
        Erros: NotFound para favorito de outro, arquivado ou inexistente; Forbidden;
        Conflict("stale_revision").
        Efeitos: marca o favorito como arquivado.
        """
        revision = _revision(expected_revision)
        pad = _pad(actor, write=True)
        row = _own_favorite(actor, pad, favorite_id)
        if row.revision != revision:
            raise Conflict("stale_revision")
        row.is_active = False
        row.save(update_fields={"is_active"})
        return _favorite_info(row)

    @service_method(read_only=False, since="0.1.0")
    def apply_favorite(
        self, *, actor: Any, prescription_id: UUID, favorite_id: UUID, expected_revision: int
    ) -> PrescriptionInfo:
        """Add the items of one of the actor's favorites to the actor's draft, after its own (#134).

        Um item igual, campo a campo, a um que o rascunho já tem não se repete. O médico confere e
        ajusta a quantidade e a posologia antes de emitir.
        Autorização: a do ``update_prescription`` e, no favorito, só quem o salvou.
        Erros: os de ``update_prescription``; NotFound para favorito de outro, arquivado ou inexistente;
        InvalidInput({"items": ...}) quando a soma passa de 20 itens.
        Efeitos: grava os itens no rascunho.
        """
        pad = _pad(actor, write=True)
        favorite = _own_favorite(actor, pad, favorite_id)
        row, _ = _own_draft(actor, prescription_id, expected_revision)
        merged = favorite_rules.applied(row.items or [], favorite.items or [])
        if not favorite_rules.fits(merged):
            raise InvalidInput(
                {"items": [gettext("Envie até %(count)s medicamentos.") % {"count": services.MAX_ITEMS}]}
            )
        return self.update_prescription(
            actor=actor, prescription_id=row.pk, items=tuple(merged), expected_revision=expected_revision
        )

    # ---------------------------------------------------------------- renewal from the portal (#131)

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_renewables(self, *, actor: Any) -> tuple[RenewableInfo, ...]:
        """In the portal: the common prescriptions issued in the last year to the person's patients, with the last request.

        Newest first, at most 20. A prescription of special control is never listed.
        Autorização: só no portal, pelo vínculo do paciente (``PatientService.portal_patients``).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        found = _renewables(actor)
        latest: dict[UUID, RenewalRequest] = {}
        for request in RenewalRequest.objects.filter(source_id__in=[row.pk for row, _ in found]).order_by(
            "-created_at", "sysid"
        ):
            latest.setdefault(request.source_id, request)
        return tuple(_renewable_info(row, patient, latest.get(row.pk)) for row, patient in found)

    @service_method(read_only=False, since="0.4.0", allow_external=True)
    def request_renewal(self, *, actor: Any, prescription_id: UUID, note: str = "") -> RenewableInfo:
        """In the portal: ask the author to renew a listed prescription; a pending request is returned as it is.

        ``note`` (até 300 caracteres) é o que a pessoa quer dizer ao médico.
        Autorização: só no portal, pelo vínculo do paciente.
        Erros: Forbidden fora do portal; NotFound para receita fora da lista; InvalidInput para nota longa.
        Efeitos: grava o pedido para o autor e publica ``med_prescription.renewal_requested``, que o avisa.
        """
        from skeleton.service_api.events import EventService
        from skeleton.service_api.external import ExternalAccessService

        if not isinstance(note, str) or len(note) > RENEWAL_NOTE_LIMIT or "\x00" in note:
            raise InvalidInput({"note": [gettext("Escreva até 300 caracteres.")]})
        found = _renewables(actor, only=as_uuid(prescription_id, field="prescription_id"))
        if not found:
            raise NotFound()
        source, patient = found[0]
        row = (
            RenewalRequest.objects.select_for_update()
            .filter(source=source, status=RenewalRequest.Status.PENDING)
            .first()
        )
        if row is None:
            access = ExternalAccessService().me(actor=actor)
            row = RenewalRequest(
                organization_id=source.organization_id,
                pad_id=source.pad_id,
                source=source,
                patient_id=source.patient_id,
                author=source.author,
                person=actor.pk,
                access=access.sysid,
                note=note.strip(),
            )
            row.save()
            EventService().publish(
                actor=actor, event_type=RENEWAL_EVENT, record_id=row.pk, data=(("source", str(source.pk)),)
            )
        return _renewable_info(source, patient, row)

    @service_method(read_only=True, since="0.4.0")
    def renewal_requests(self, *, actor: Any) -> tuple[RenewalInfo, ...]:
        """The pending renewal requests of the actor's own prescriptions, oldest first (at most 50).

        Autorização: alteração no receituário; só os pedidos das receitas que o ator emitiu.
        Erros: NotFound para receituário ilegível; Forbidden para quem não prescreve.
        Efeitos: nenhum (os itens só vão para a trilha quando a receita é aberta).
        """
        rows = list(_own_requests(actor, _pad(actor, write=True)).order_by("created_at", "sysid")[:50])
        names = _patient_names(actor, (row.patient_id for row in rows))
        return tuple(_renewal_info(row, names.get(row.patient_id, "")) for row in rows)

    @service_method(read_only=True, since="0.6.0")
    def renewal_request(self, *, actor: Any, request_id: UUID) -> RenewalInfo:
        """One pending request of a prescription the actor issued (#230), for the page that refuses it.

        Autorização: alteração no receituário; só o autor da receita.
        Erros: NotFound para pedido de outro autor, já respondido ou inexistente; Forbidden para quem
        não prescreve.
        Efeitos: nenhum.
        """
        pad = _pad(actor, write=True)
        row = _own_requests(actor, pad).filter(pk=as_uuid(request_id, field="request_id")).first()
        if row is None:
            raise NotFound()
        return _renewal_info(row, _patient_names(actor, (row.patient_id,)).get(row.patient_id, ""))

    @service_method(read_only=True, since="0.6.0")
    def pending_renewals(self, *, actor: Any) -> int:
        """How many renewal requests wait for the actor (#230), for the home: no patient and no medicine.

        Autorização: alteração no receituário; só os pedidos das receitas que o ator emitiu.
        Erros: NotFound para receituário ilegível; Forbidden para quem não prescreve.
        Efeitos: nenhum.
        """
        return _own_requests(actor, _pad(actor, write=True)).count()

    @service_method(read_only=False, since="0.4.0")
    def approve_renewal(self, *, actor: Any, request_id: UUID, expected_revision: int) -> PrescriptionInfo:
        """Approve a renewal request: a new draft of the same chart, with the items of the source prescription.

        O médico confere e emite a receita nova pelo fluxo normal (revisão, emissão e assinatura).
        Aprovar de novo o mesmo pedido não acontece: ele deixa a fila.
        Autorização: só o autor da receita, que prescreve e escreve no prontuário.
        Erros: NotFound; Forbidden; Conflict("renewal_decided", "stale_revision").
        Efeitos: cria o rascunho e grava a aprovação, com a receita nova.
        """
        from django.utils import timezone

        row = _pending_renewal(actor, request_id, expected_revision)
        draft = self.start_prescription(actor=actor, chart_id=row.source.chart_id, idempotency_key=f"renewal-{row.pk}")
        items = tuple(dict(item) for item in row.source.items or ())
        renewed = self.update_prescription(
            actor=actor, prescription_id=draft.header.sysid, items=items, expected_revision=draft.revision
        )
        row.status, row.decided_by, row.decided_at = RenewalRequest.Status.APPROVED, actor.pk, timezone.now()
        row.renewal_id = renewed.header.sysid
        row.save()
        return renewed

    @service_method(read_only=False, since="0.4.0")
    def refuse_renewal(self, *, actor: Any, request_id: UUID, reason: str, expected_revision: int) -> RenewalInfo:
        """Refuse a renewal request with the reason the person reads in the portal (até 200 caracteres).

        Autorização: só o autor da receita.
        Erros: NotFound; Forbidden; InvalidInput sem motivo; Conflict("renewal_decided", "stale_revision").
        Efeitos: grava a recusa e o motivo.
        """
        from django.utils import timezone

        if not isinstance(reason, str) or not reason.strip() or len(reason) > REFUSAL_LIMIT:
            raise InvalidInput({"reason": [gettext("Escreva o motivo (até 200 caracteres).")]})
        row = _pending_renewal(actor, request_id, expected_revision)
        row.status, row.decided_by, row.decided_at = RenewalRequest.Status.REFUSED, actor.pk, timezone.now()
        row.refusal = reason.strip()
        row.save()
        return _renewal_info(row, "")
