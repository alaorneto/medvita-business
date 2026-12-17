"""Tables of the Prescription app: the medication catalog (global), the pad (container) and the prescriptions.

The catalog is global to the platform and written only by ``load_medications`` (``docs/adr.md``).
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


class PrescriptionPad(SecuredRecord):
    """The organization's prescription pad: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Prescription(OrganizationRecord):
    """A structured prescription of one chart, by its author; issued, it is a clinical document of the chart (#100).

    ``items`` is the list of medicines, each a dict with ``medication``, ``product_ref``,
    ``presentation``, ``quantity``, ``route`` and ``dosage`` (``services.clean_items``): health data.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", gettext_lazy("Rascunho")
        ISSUED = "issued", gettext_lazy("Emitida")

    pad = models.ForeignKey(PrescriptionPad, on_delete=models.PROTECT, related_name="+")
    chart = models.ForeignKey("med_records.PatientChart", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    author = models.UUIDField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    items = models.JSONField(default=list, blank=True)
    # The clinical document of the chart that carries the prescription: its draft at the review, then issued.
    document = models.ForeignKey(
        "med_records.ClinicalDocument", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("pad_id", "chart_id", "patient_id", "author")

    class Meta(OrganizationRecord.Meta):
        indexes = [models.Index(fields=("organization", "chart", "created_at"), name="med_rx_chart")]
        ordering = ("-created_at", "sysid")
