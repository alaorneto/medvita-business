"""The job that keeps the equipment's resource in the schedule as the equipment is (ADR #151).

It runs in the system context of the organization, without an actor: the schedule's service takes
the block of a room and its switch from the system by this app's origin (medvita-core#432). It
reconciles, so running it twice changes nothing: the resource is on while the equipment is
received, in use or in maintenance, and blocked while an order is open.
"""

from __future__ import annotations

from typing import Any

from skeleton.service_api.jobs import JobService

from .models import Equipment, ServiceOrder

SYNC_JOB = "med_equipment.sync_resource"


def enqueue_sync(row: Equipment, actor: Any, token: str = "") -> None:
    """Ask for the reconciliation of the equipment's resource after this change (by its revision).

    The job runs as the system (``run_as="system"``); the actor only enqueues it.
    """
    JobService().enqueue(
        actor=actor,
        job_type=SYNC_JOB,
        payload=(("equipment_id", str(row.pk)),),
        idempotency_key=f"equipment-sync:{row.pk}:{row.revision}:{token}",
    )


def sync_resource(*, equipment_id: Any) -> None:
    """Switch the resource on or off by the equipment's state; block it while an order is open."""
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import InvalidInput, NotFound

    from .services import ROOM_ON

    row = Equipment.objects.filter(pk=equipment_id).first()
    if row is None or row.room_id is None:
        return
    scheduling = SchedulingService()
    try:
        scheduling.set_room_active(actor=None, room_id=row.room_id, active=row.status in ROOM_ON)
    except InvalidInput:
        pass  # Another active room took the name: the clinic turns this one on by hand.
    except NotFound:
        return
    orders = ServiceOrder.objects.filter(equipment=row)
    for order in orders.filter(status=ServiceOrder.Status.OPEN, room_block__isnull=True):
        reason = "calibration" if order.kind == ServiceOrder.Kind.CALIBRATION else "maintenance"
        block = scheduling.block_room(
            actor=None,
            room_id=row.room_id,
            starts_at=order.opened_at,
            reason=reason,
            note=order.code,
            origin_key=str(order.pk),
        )
        order.room_block_id = block.sysid
        order.save(update_fields={"room_block"})
    for order in orders.filter(status=ServiceOrder.Status.CLOSED, room_block__isnull=False):
        scheduling.release_room_block(actor=None, block_id=order.room_block_id, ends_at=order.closed_at)
