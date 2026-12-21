"""Tables of the patient portal: the portal (container) and the links between a person of the portal and a patient.

The portal is the app's only container; the links derive from it (``access_parent``). A link is the
invitation the reception sent for one patient, to the patient or to a legal representative, and,
once accepted, the core's external access it admitted. The patient is referenced by a ``PROTECT``
foreign key for integrity and read only through ``PatientService``. The link keeps identifiers and
dates, never the email: the address is the registry's and the core's invitation's.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class Portal(SecuredRecord):
    """The organization's patient portal: one per organization, made by the setup step."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class PortalLink(OrganizationRecord):
    """One patient a person of the portal acts for, from the invitation to the revocation.

    ``recipient`` says to whom the invitation went: the patient or a guardian of the registry
    marked as legal representative (``guardian_id``). ``subject_ref`` of the core's invitation is
    this row's ``sysid``. ``status`` is ``invited`` until the core admits the person
    (``access_id``), then ``active`` until revoked here. Nothing is deleted.
    """

    class Recipient(models.TextChoices):
        PATIENT = "patient", gettext_lazy("Paciente")
        GUARDIAN = "guardian", gettext_lazy("Representante legal")
        COMPANION = "companion", gettext_lazy("Acompanhante")

    class Status(models.TextChoices):
        INVITED = "invited", gettext_lazy("Convidado")
        ACTIVE = "active", gettext_lazy("Ativo")
        REVOKED = "revoked", gettext_lazy("Revogado")

    portal = models.ForeignKey(Portal, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    recipient = models.CharField(max_length=12, choices=Recipient.choices)
    guardian_id = models.UUIDField(null=True, blank=True)
    # "patient" or the guardian's sysid: one live link per patient and recipient.
    recipient_key = models.CharField(max_length=40)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INVITED)
    # Empty for a link of a self signup (#192), which has no invitation.
    invitation_id = models.UUIDField(null=True, blank=True)
    invitation_revision = models.PositiveIntegerField(default=1)
    invited_until = models.DateTimeField(null=True, blank=True)
    access_id = models.UUIDField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # A companion (#193): a guardian who is not the legal representative, whom the capable patient
    # authorized at the clinic to follow them in the portal. ``scopes`` are what they see (of the
    # Medvita Core's ``PORTAL_SCOPES``, never ``act``); ``authorized_by`` is the member who recorded
    # the patient's authorization, at ``authorized_at``. Empty for the patient and the legal representative.
    scopes = models.JSONField(default=list, blank=True)
    # How the link came (#191, #192): an invitation to the registry's email or, by the Mensagens app, its
    # phone; or the patient's self signup, whose core subject is the patient. Never the address.
    channel = models.CharField(
        max_length=8, choices=(("email", "email"), ("phone", "phone"), ("signup", "signup")), default="email"
    )
    authorized_by = models.UUIDField(null=True, blank=True)
    authorized_at = models.DateTimeField(null=True, blank=True)
    # Who revoked: a member (``revoked_by``), or the patient in the portal (``revoked_in_portal``).
    revoked_by = models.UUIDField(null=True, blank=True)
    revoked_in_portal = models.BooleanField(default=False)
    immutable_fields = (
        "portal_id",
        "patient_id",
        "recipient",
        "guardian_id",
        "recipient_key",
        "scopes",
        "authorized_by",
        "authorized_at",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "patient", "recipient_key"),
                condition=Q(status__in=("invited", "active")),
                name="med_portal_one_live_link",
            ),
            models.CheckConstraint(
                condition=(Q(recipient="patient", guardian_id__isnull=True, recipient_key="patient"))
                | Q(recipient__in=("guardian", "companion"), guardian_id__isnull=False),
                name="med_portal_link_recipient",
            ),
            models.CheckConstraint(
                condition=~Q(status="active") | Q(access_id__isnull=False, accepted_at__isnull=False),
                name="med_portal_link_active",
            ),
        ]
        indexes = [models.Index(fields=("organization", "access_id", "status"), name="med_portal_link_access")]
        ordering = ("created_at", "sysid")


class PortalTerm(OrganizationRecord):
    """A term the clinic asks the patient to accept in the portal (#132), for one consent purpose of the registry.

    The text lives in its versions; ``current_version`` is the one the portal shows. A new version
    asks every patient to accept again. A term is turned off, never deleted.
    """

    portal = models.ForeignKey(Portal, on_delete=models.PROTECT, related_name="+")
    purpose = models.CharField(max_length=80)
    title = models.CharField(max_length=160)
    current_version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("portal_id", "purpose")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("organization", "purpose"), name="med_portal_one_term_per_purpose"),
        ]
        ordering = ("title", "sysid")


class PortalTermVersion(OrganizationRecord):
    """One version of a term's text: it never changes; ``digest`` is the SHA-256 of the title and the text."""

    term = models.ForeignKey(PortalTerm, on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=160)
    body = models.TextField()
    digest = models.CharField(max_length=64)
    immutable_fields = ("term_id", "number", "title", "body", "digest")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("term", "number"), name="med_portal_term_version_number"),
        ]
        ordering = ("term", "number")


class PortalTermAcceptance(OrganizationRecord):
    """The evidence of one acceptance in the portal (#132): which version, for which patient, by whom and when.

    ``access_id`` and ``user_id`` are the core's external access and account of the person who
    accepted (the patient or a legal representative); ``digest`` repeats the version's, so the
    evidence names the exact text. ``consent_id`` is the consent the registry recorded. It never changes.
    """

    version = models.ForeignKey(PortalTermVersion, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    access_id = models.UUIDField()
    user_id = models.UUIDField()
    digest = models.CharField(max_length=64)
    accepted_at = models.DateTimeField()
    consent_id = models.UUIDField()
    immutable_fields = ("version_id", "patient_id", "access_id", "user_id", "digest", "accepted_at", "consent_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("version", "patient"), name="med_portal_one_acceptance"),
        ]
        ordering = ("accepted_at", "sysid")
