"""Tables of the Prescription app: the medication catalog and the controlled substances (global), the pad
(container) and the prescriptions.

The catalog and the controlled substances are global to the platform and written only by
``load_medications`` and ``load_controlled_substances`` (``docs/adr.md``).
The pad is the app's only container; a prescription derives from it (``access_parent``) and also
lives in a chart of the Prontuário, whose archive decides who reads and writes it: the service asks
``RecordsService`` every time. The chart, the patient and the issued document are ``PROTECT`` foreign
keys for integrity, read only through the Medvita Core's services.
"""

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord, SystemRecord


class MedicationProduct(SystemRecord):
    """A medicine with an active registration at Anvisa, by product and active ingredient (#102)."""

    key = models.CharField(max_length=820, unique=True)
    product = models.CharField(max_length=200)
    active_ingredient = models.CharField(max_length=600, blank=True)
    registration = models.CharField(max_length=20, blank=True)
    category = models.CharField(max_length=40, blank=True)
    therapeutic_class = models.CharField(max_length=200, blank=True)
    forms = models.CharField(max_length=600, blank=True)
    restriction = models.CharField(max_length=300, blank=True)
    hospital_only = models.BooleanField(default=False)
    # False once a newer load no longer has the product: it leaves the search, never the table.
    listed = models.BooleanField(default=True)
    version = models.CharField(max_length=10)
    search_text = models.CharField(max_length=820, db_index=True)

    class Meta(SystemRecord.Meta):
        ordering = ("product", "active_ingredient")


class ControlledSubstance(SystemRecord):
    """A substance of Annex I of Portaria SVS/MS 344/1998 and the prescription it asks for (#101).

    ``rule`` is the document: ``special`` (Receita de Controle Especial), ``limit`` (special up to the
    limit of an adendo, a notification above it), ``notification`` (the official paper notification,
    not issued here), ``proscribed`` (lists E and F) or ``common`` (an adendo lifts the retention).
    ``names`` are the other names a prescription may use; ``search_names`` all of them folded, ``|``
    between them, for the match of ``controls``.
    """

    class Rule(models.TextChoices):
        COMMON = "common", gettext_lazy("Receita comum")
        SPECIAL = "special", gettext_lazy("Receita de Controle Especial")
        LIMIT = "limit", gettext_lazy("Receita de Controle Especial até o limite do adendo")
        NOTIFICATION = "notification", gettext_lazy("Notificação de receita")
        PROSCRIBED = "proscribed", gettext_lazy("Uso proscrito no Brasil")

    key = models.CharField(max_length=140, unique=True)
    substance = models.CharField(max_length=120)
    list_code = models.CharField(max_length=4)
    rule = models.CharField(max_length=16, choices=Rule.choices)
    names = models.CharField(max_length=400, blank=True)
    note = models.CharField(max_length=400, blank=True)
    search_names = models.CharField(max_length=600)
    # False once a newer RDC no longer has the substance: it stops deciding, never leaves the table.
    listed = models.BooleanField(default=True)
    version = models.CharField(max_length=20)

    class Meta(SystemRecord.Meta):
        ordering = ("list_code", "substance")


class PrescriptionPad(SecuredRecord):
    """The organization's prescription pad: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class PrescriptionFavorite(OrganizationRecord):
    """A doctor's favorite (one item) or protocol (several items) (#134), applied to a new prescription.

    ``items`` has the shape of ``Prescription.items``, the prescribed medicines only: never a patient,
    a chart or a prescription. ``owner`` is the doctor who saved it, the only one who reads it. It is
    never deleted: retired, it leaves the list (``is_active``).
    """

    pad = models.ForeignKey(PrescriptionPad, on_delete=models.PROTECT, related_name="+")
    owner = models.UUIDField()
    name = models.CharField(max_length=120)
    items = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("pad_id", "owner")

    class Meta(OrganizationRecord.Meta):
        indexes = [models.Index(fields=("organization", "owner", "name"), name="med_rx_favorite_owner")]
        ordering = ("name", "sysid")


class Prescription(OrganizationRecord):
    """A structured prescription of one chart, by its author; issued, it is a clinical document of the chart (#100).

    ``items`` is the list of medicines, each a dict with ``medication``, ``product_ref``,
    ``presentation``, ``quantity``, ``route`` and ``dosage`` (``services.clean_items``): health data.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", gettext_lazy("Rascunho")
        ISSUED = "issued", gettext_lazy("Emitida")

    class Kind(models.TextChoices):
        COMMON = "common", gettext_lazy("Receita comum")
        SPECIAL = "special", gettext_lazy("Receita de Controle Especial")

    pad = models.ForeignKey(PrescriptionPad, on_delete=models.PROTECT, related_name="+")
    chart = models.ForeignKey("med_records.PatientChart", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    author = models.UUIDField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    items = models.JSONField(default=list, blank=True)
    # The kind the author chose; a controlled item makes it special whatever was chosen (#101).
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.COMMON)
    # Above the quantities of arts. 57 and 59 of Portaria 344/1998, the CID or the diagnosis (art. 60): health data.
    justification = models.CharField(max_length=500, blank=True)
    # The clinical document of the chart that carries the prescription: its draft at the review, then issued.
    document = models.ForeignKey(
        "med_records.ClinicalDocument", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    # The encounter it was written in (#230), set when it starts: only its sysid, so that discarding the encounter's
    # draft in the Prontuário is never held by a prescription; the pages go back to it and the document names it.
    encounter_id = models.UUIDField(null=True, blank=True)
    # The patient's link to the PDF (#104): a public link of the core, of which only its sysid is kept here
    # (the token exists only in the answer that issued it). A new link revokes the previous one.
    link_id = models.UUIDField(null=True, blank=True)
    link_expires_at = models.DateTimeField(null=True, blank=True)
    # When and by which channel the link went to the patient; empty when it was only handed over.
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_channel = models.CharField(max_length=16, blank=True)
    immutable_fields = ("pad_id", "chart_id", "patient_id", "author", "encounter_id")

    class Meta(OrganizationRecord.Meta):
        indexes = [models.Index(fields=("organization", "chart", "created_at"), name="med_rx_chart")]
        ordering = ("-created_at", "sysid")


class RenewalRequest(OrganizationRecord):
    """The patient's request, in the portal, to renew an issued prescription (#131); the author decides.

    Derived from the pad, like the prescription. ``note`` is what the person wrote (health data, up
    to 300 characters); ``person`` and ``access`` are the portal account and access that asked
    (the patient or the legal representative). Approved, ``renewal`` is the draft the author opened,
    pre-filled with the items of ``source``; refused, ``refusal`` is the reason shown to the person.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Aguardando o médico")
        APPROVED = "approved", gettext_lazy("Aprovado")
        REFUSED = "refused", gettext_lazy("Recusado")

    pad = models.ForeignKey(PrescriptionPad, on_delete=models.PROTECT, related_name="+")
    source = models.ForeignKey(Prescription, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    author = models.UUIDField()
    person = models.UUIDField()
    access = models.UUIDField()
    note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    decided_by = models.UUIDField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    refusal = models.CharField(max_length=200, blank=True)
    renewal = models.ForeignKey(Prescription, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = ("pad_id", "source_id", "patient_id", "author", "person", "access", "note")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("source",),
                condition=models.Q(status="pending"),
                name="med_rx_renewal_one_pending",
            )
        ]
        indexes = [models.Index(fields=("organization", "author", "status"), name="med_rx_renewal_queue")]
        ordering = ("-created_at", "sysid")
