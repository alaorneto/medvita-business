"""Tables of the Recepção app: the desk (container), its devices, the calls to the panel and the check-ins.

The desk is the app's only container; everything else derives from it (``access_parent``). The
appointment, the patient and the room are Medvita Core's and are referenced by id only, read through
its services. A device is a public link of the core (``PublicLinkService``): the table keeps the
link's id, never its token. A call keeps the label the panel shows (the arrival number or the
initials, masked by the service) and the room's name, so that the panel reads nothing else.
Nothing is ever deleted: a device is revoked, a check-in stays as it was.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class Desk(SecuredRecord):
    """The organization's reception: one per organization, made by the setup."""

    name = models.CharField(max_length=120)
    # Whether the check-in link goes to the patient by the Mensagens app, when it is active.
    send_check_in_link = models.BooleanField(default=True)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Device(OrganizationRecord):
    """A screen or a kiosk without a session: the panel of a room, the kiosk or the reception's QR code."""

    class Kind(models.TextChoices):
        PANEL = "panel", gettext_lazy("Painel de chamada")
        KIOSK = "kiosk", gettext_lazy("Totem")
        DESK_QR = "desk_qr", gettext_lazy("QR code da recepção")

    desk = models.ForeignKey(Desk, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    name = models.CharField(max_length=80)
    # The core's room the panel shows; none: every room.
    room_id = models.UUIDField(null=True, blank=True)
    # The core's public link of the device (its token is never kept).
    link_id = models.UUIDField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"desk_id", "kind", "room_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("kind", "name", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.CheckConstraint(
                condition=Q(room_id__isnull=True) | Q(kind="panel"), name="med_reception_device_room_of_panel"
            ),
        )


class Call(OrganizationRecord):
    """The call of an appointment to the panel; calling again repeats it on the same row."""

    desk = models.ForeignKey(Desk, on_delete=models.PROTECT, related_name="+")
    appointment_id = models.UUIDField()
    room_id = models.UUIDField(null=True, blank=True)
    # What the panel shows: the room's (or the schedule's) name and the arrival number or the initials.
    room_name = models.CharField(max_length=120)
    label = models.CharField(max_length=24)
    called_at = models.DateTimeField()
    called_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    times = models.PositiveSmallIntegerField(default=1)

    immutable_fields = frozenset({"desk_id", "appointment_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("-called_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("organization", "appointment_id"), name="med_reception_one_call"),
        )
        indexes = (models.Index(fields=("organization", "called_at"), name="med_reception_call_at"),)


class CheckIn(OrganizationRecord):
    """An appointment the patient may tell the arrival of: its single-use link, when sent, and the arrival."""

    class Via(models.TextChoices):
        LINK = "link", gettext_lazy("Link da consulta")
        KIOSK = "kiosk", gettext_lazy("Totem")
        DESK_QR = "desk_qr", gettext_lazy("QR code da recepção")

    desk = models.ForeignKey(Desk, on_delete=models.PROTECT, related_name="+")
    appointment_id = models.UUIDField()
    patient_id = models.UUIDField()
    starts_at = models.DateTimeField()
    # The core's single-use link sent to the patient, and when it went.
    link_id = models.UUIDField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    via = models.CharField(max_length=10, choices=Via.choices, blank=True)

    immutable_fields = frozenset({"desk_id", "appointment_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("starts_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("organization", "appointment_id"), name="med_reception_one_check_in"),
        )
        indexes = (models.Index(fields=("organization", "starts_at"), name="med_reception_check_in_at"),)
