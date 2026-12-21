"""Tables of the Interoperabilidade app: the book (container), the RNDS settings, the vaccines and the doses.

The book is the app's only container; everything else derives from it (``access_parent``). A dose
also belongs to a chart of the Prontuário, read and written through ``RecordsService``: who reads
the book but not the chart's archive sees no dose. The other apps' rows are referenced by ``PROTECT``
foreign keys for integrity and read only through their services. A dose sent to the RNDS is sealed
with what was sent; a correction is a new dose that replaces it.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SealableMixin, SecuredRecord

from . import codes


class InteropBook(SecuredRecord):
    """The book of the organization's RNDS records: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class RndsSettings(OrganizationRecord):
    """The establishment at the RNDS: CNES, the requester's id, the environment, the UF and the A1.

    One per book. The CNES and the requester's id are public data of the establishment; the A1 is a
    reference to the vault of the Assinatura digital app, never a copy.
    """

    class Environment(models.TextChoices):
        HOMOLOGATION = "homologation", gettext_lazy("Homologação")
        PRODUCTION = "production", gettext_lazy("Produção")

    book = models.ForeignKey(InteropBook, on_delete=models.PROTECT, related_name="+")
    cnes = models.CharField(max_length=7)
    requester_id = models.CharField(max_length=20)
    environment = models.CharField(max_length=16, choices=Environment.choices, default=Environment.HOMOLOGATION)
    # The UF of the production services host (``{uf}-ehr-services``), from the practice's address.
    uf = models.CharField(max_length=2, blank=True)
    certificate_id = models.UUIDField(null=True, blank=True)
    immutable_fields = ("book_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "book"),
                condition=Q(deleted_at__isnull=True),
                name="med_interop_one_settings_per_book",
            ),
        ]
        ordering = ("created_at", "sysid")


class Vaccine(OrganizationRecord):
    """A vaccine the clinic applies, with its codes in the RNDS tables (``BRImunobiologico``, ``BRFabricantePNI``)."""

    book = models.ForeignKey(InteropBook, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    immunobiological_code = models.CharField(max_length=6)
    manufacturer_code = models.CharField(max_length=8)
    active = models.BooleanField(default=True)
    immutable_fields = ("book_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "book", "name"),
                condition=Q(deleted_at__isnull=True),
                name="med_interop_one_vaccine_name",
            ),
        ]
        ordering = ("name", "sysid")


class VaccineRecord(SealableMixin, OrganizationRecord):
    """One dose applied in the clinic and its RIA-R at the RNDS (#40).

    The clinical fields never change. The identifiers sent (the patient's CPF or CNS, the CNS of
    the professional) and the vaccine's codes are taken when the dose is registered and again on
    each new send, until the RNDS accepts it; then the record is sealed with what was sent. A
    correction is a new record that ``replaces`` a sent one, with the same document identifier.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("A enviar")
        SENDING = "sending", gettext_lazy("Enviando")
        SENT = "sent", gettext_lazy("Enviado")
        REFUSED = "refused", gettext_lazy("Recusado")
        REPLACED = "replaced", gettext_lazy("Substituído")

    book = models.ForeignKey(InteropBook, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    chart = models.ForeignKey("med_records.PatientChart", on_delete=models.PROTECT, related_name="+")
    # The archive of the chart, for the lists of the archives the actor reads.
    archive_id = models.UUIDField()
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    # Who registered the dose (a member of the organization): the seal names this person.
    author = models.UUIDField()
    vaccine = models.ForeignKey(Vaccine, on_delete=models.PROTECT, related_name="+")
    vaccine_name = models.CharField(max_length=120)
    lot = models.CharField(max_length=30)
    expiry = models.DateField(null=True, blank=True)
    dose = models.CharField(max_length=2, choices=codes.DOSES)
    route = models.CharField(max_length=5, choices=codes.ROUTES)
    site = models.CharField(max_length=2, choices=codes.SITES)
    strategy = models.CharField(max_length=2, choices=codes.STRATEGIES, default=codes.DEFAULT_STRATEGY)
    group = models.CharField(max_length=6, choices=codes.GROUPS, default=codes.DEFAULT_GROUP)
    maternal = models.CharField(max_length=1, choices=codes.MATERNAL, default=codes.DEFAULT_MATERNAL)
    # Only for the BCG (code 15): whether the person is a contact of leprosy.
    leprosy_contact = models.BooleanField(null=True, blank=True)
    applied_at = models.DateTimeField()
    # The clinic's zone when the dose was registered: the offset of the moments of the document.
    zone = models.CharField(max_length=64, default="America/Sao_Paulo")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    # What is missing to send, as codes (``patient_document``, ``professional_cns``, ``settings``...).
    missing = models.CharField(max_length=120, blank=True)
    # Taken on each send until it is accepted: the codes of the vaccine and the identifiers.
    vaccine_code = models.CharField(max_length=6, blank=True)
    manufacturer_code = models.CharField(max_length=8, blank=True)
    patient_identifier = models.CharField(max_length=15, blank=True)
    professional_cns = models.CharField(max_length=15, blank=True)
    environment = models.CharField(max_length=16, choices=RndsSettings.Environment.choices, blank=True)
    # The ``identifier.value`` of the document: the record's own sysid, or the replaced one's.
    document_identifier = models.CharField(max_length=36)
    attempts = models.PositiveIntegerField(default=0)
    queued_at = models.DateTimeField(null=True, blank=True)
    # The RNDS's answer: the id of the document (from ``Location``) or the refusal's code (``EHR-ERR924``).
    rnds_id = models.CharField(max_length=64, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    code = models.CharField(max_length=40, blank=True)
    replaces = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    replaced_by = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = (
        "book_id",
        "patient_id",
        "chart_id",
        "archive_id",
        "professional_id",
        "author",
        "vaccine_id",
        "vaccine_name",
        "lot",
        "expiry",
        "dose",
        "route",
        "site",
        "strategy",
        "group",
        "maternal",
        "leprosy_contact",
        "applied_at",
        "zone",
        "document_identifier",
        "replaces_id",
    )
    seal_fields = (
        "patient",
        "chart",
        "professional",
        "vaccine",
        "lot",
        "expiry",
        "dose",
        "route",
        "site",
        "strategy",
        "group",
        "maternal",
        "leprosy_contact",
        "applied_at",
        "vaccine_code",
        "manufacturer_code",
        "patient_identifier",
        "professional_cns",
        "environment",
        "document_identifier",
        "rnds_id",
        "sent_at",
        "replaces",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            # One correction per sent record besides the refused ones: once sent, the correction is
            # the record a new correction replaces; a refused one leaves room for another.
            models.UniqueConstraint(
                fields=("organization", "replaces"),
                condition=Q(deleted_at__isnull=True, replaces__isnull=False) & ~Q(status="refused"),
                name="med_interop_one_correction",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "patient"), name="med_interop_record_patient"),
            models.Index(fields=("organization", "status"), name="med_interop_record_status"),
        ]
        ordering = ("-applied_at", "sysid")
