"""How the Equipamentos app plugs into Medvita Core: the consumable items, the consumer of their use, the job,
the bill origin, the dashboard and the setup step.

The consumer runs in the system context of the event's organization, without an actor: it reads the
item consumed only by ``RecordsService.consumption_notice`` (the encounter, its professional and the
time, never the patient) and writes only the app's own rows.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_equipment"
STATUS_DOMAIN = "med_equipment.equipment"
PLAN_DOMAIN = "med_equipment.plan"
ORDER_DOMAIN = "med_equipment.order"


def offer(*, actor: Any) -> tuple[Any, ...]:
    """The consumable provider (#155): the equipment in use of the book the actor reads."""
    from .service_api import EquipmentService

    return EquipmentService().consumable_items(actor=actor)


def on_items_consumed(envelope: Any) -> None:
    """``med_records.items_consumed``: one use of the equipment per item signed; a repeated event counts once."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import NotFound
    from skeleton.service_api.events import EventService

    from .models import Equipment, EquipmentUse
    from .service_api import PROVIDER, USED_EVENT

    data = dict(envelope.data)
    if data.get("provider") != PROVIDER:
        return
    try:
        equipment_id = UUID(str(data.get("item_ref", "")))
        quantity = max(1, math.ceil(Decimal(str(data.get("quantity", "1")))))
    except (ValueError, InvalidOperation):
        return
    with transaction.atomic():
        equipment = Equipment.objects.select_for_update().filter(pk=equipment_id).first()
        if equipment is None or EquipmentUse.objects.filter(consumption_id=envelope.record_sysid).exists():
            return
        try:
            notice = RecordsService().consumption_notice(actor=None, consumption_id=envelope.record_sysid)
        except NotFound:
            return
        use = EquipmentUse(
            organization_id=equipment.organization_id,
            equipment=equipment,
            consumption_id=notice.consumption_id,
            encounter_id=notice.encounter_id,
            professional_id=notice.professional_id,
            appointment_id=notice.appointment_id,
            label=f"{equipment.name} ({equipment.code})"[:160],
            used_at=notice.occurred_at,
            quantity=quantity,
        )
        use.save()
        equipment.usage_count += quantity
        equipment.save(update_fields={"usage_count"})
        EventService().publish(
            actor=None,
            event_type=USED_EVENT,
            record_id=use.pk,
            data=(
                ("equipment", str(equipment.pk)),
                ("encounter", str(notice.encounter_id)),
                ("professional", str(notice.professional_id) if notice.professional_id else ""),
                ("appointment", str(notice.appointment_id) if notice.appointment_id else ""),
                ("label", use.label),
                ("quantity", quantity),
                ("used_at", use.used_at.isoformat()),
            ),
        )


def setup_done(*, actor: Any) -> bool:
    from .service_api import EquipmentService

    return EquipmentService().is_set_up(actor=actor)


# ------------------------------------------------------------------------------------ menu and home (#232)


def _book_use(actor: Any) -> str:
    """What the book is to the person, once per request: ``writes``, ``reads``, ``sets_up`` or empty."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import EquipmentService

    def load() -> str:
        try:
            return "writes" if EquipmentService().book(actor=actor).writable else "reads"
        except NotFound:
            return "sets_up" if "access.manage" in AccessService().capabilities(actor=actor) else ""

    return request_memo("med_equipment.book_use", actor.pk, load)


def menu_visible(*, actor: Any) -> bool:
    return bool(_book_use(actor))


def registers(*, actor: Any, organization_id: Any = None) -> bool:
    return _book_use(actor) == "writes"


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": how many are stopped and how many have the maintenance overdue; never a name."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from .service_api import EquipmentService

    board = EquipmentService().board(actor=actor)
    address = reverse("med_equipment:home", args=(organization_id,))
    rows = []
    for count, state, title in (
        (
            board.stopped,
            "stopped",
            ngettext("%(count)d equipamento parado", "%(count)d equipamentos parados", board.stopped),
        ),
        (
            board.overdue,
            "overdue",
            ngettext(
                "%(count)d equipamento com manutenção vencida",
                "%(count)d equipamentos com manutenção vencida",
                board.overdue,
            ),
        ),
    ):
        if count:
            rows.append(
                {
                    "title": title % {"count": count},
                    "icon": "tables",
                    "tone": "warning",
                    "action": {"label": gettext("Ver equipamentos"), "url": f"{address}?state={state}"},
                }
            )
    return {"rows": rows} if rows else None


def due_widget(*, request: Any, actor: Any) -> dict[str, Any]:
    """The dashboard box (#153): the plans overdue or due soon of the book the actor reads."""
    from .service_api import EquipmentService

    return {
        "plans": EquipmentService().due_plans(actor=actor, limit=8),
        "plan_domain": PLAN_DOMAIN,
        "organization_id": getattr(request, "organization_id", None) or _organization(),
    }


def _organization() -> Any:
    from skeleton.tenancy.context import current_context

    return current_context().organization_id


def register_all() -> None:
    """Called in ``ready()``: the registries of Medvita Core, the consumer, the job, the box and the step."""
    from applications.med_finance.service_api import BillOrigin, register_bill_origin
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from applications.med_records.service_api import register_consumable_provider
    from skeleton.events.registry import EventType, register_consumer, register_event_type
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.dashboard_widgets import DashboardWidget, register_dashboard_widget
    from skeleton.system.navigation_visibility import register_navigation_visibility
    from skeleton.system.slots import SlotContribution, contribute
    from skeleton.web.vocabulary import register_status

    from . import jobs
    from .service_api import COST_EVENT, EQUIPMENT_SEQUENCE, ORDER_SEQUENCE, PROVIDER, USED_EVENT

    register_sequence(
        SequenceSpec(key=EQUIPMENT_SEQUENCE, period="none", template="EQ{number:06d}", owner_app=APP_LABEL)
    )
    register_sequence(SequenceSpec(key=ORDER_SEQUENCE, period="none", template="OS{number:06d}", owner_app=APP_LABEL))
    register_event_type(
        EventType(
            code=USED_EVENT,
            table_key="med_equipment.equipmentuse",
            payload_fields=("equipment", "encounter", "professional", "appointment", "label", "quantity", "used_at"),
            owner_app=APP_LABEL,
        )
    )
    register_event_type(
        EventType(
            code=COST_EVENT,
            table_key="med_equipment.cost",
            payload_fields=("equipment", "label", "origin", "category", "amount"),
            owner_app=APP_LABEL,
        )
    )
    register_consumer(
        "med_records.items_consumed", "med_equipment.use_on_consumed", on_items_consumed, owner_app=APP_LABEL
    )
    register_job_type(
        JobType(
            code=jobs.SYNC_JOB,
            handler=jobs.sync_resource,
            payload_schema={"equipment_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_consumable_provider(PROVIDER, offer)
    register_bill_origin(BillOrigin(APP_LABEL, gettext_lazy("Equipamentos")))
    register_status(
        STATUS_DOMAIN,
        {
            "received": (gettext_lazy("Recebido"), "neutral"),
            "in_service": (gettext_lazy("Em uso"), "success"),
            "maintenance": (gettext_lazy("Em manutenção"), "warning"),
            "inactive": (gettext_lazy("Inativo"), "danger"),
            "retired": (gettext_lazy("Baixado"), "neutral"),
        },
    )
    register_status(
        PLAN_DOMAIN,
        {
            "ok": (gettext_lazy("Em dia"), "success"),
            "due_soon": (gettext_lazy("A vencer"), "warning"),
            "overdue": (gettext_lazy("Vencido"), "danger"),
            "suspended": (gettext_lazy("Suspenso"), "neutral"),
        },
    )
    register_status(
        ORDER_DOMAIN,
        {
            "open": (gettext_lazy("Aberta"), "brand"),
            "approved": (gettext_lazy("Aprovado"), "success"),
            "restricted": (gettext_lazy("Aprovado com restrição"), "warning"),
            "failed": (gettext_lazy("Reprovado"), "danger"),
        },
    )
    register_setup_step(
        SetupStep(
            "med_equipment.book",
            gettext("Equipamentos"),
            "med_equipment:setup",
            setup_done,
            60,
            description=gettext_lazy("A ficha de cada aparelho, com manutenção, calibração e ordens de serviço."),
        )
    )
    register_navigation_visibility("med_equipment", menu_visible)
    contribute(
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_equipment.home_equipment",
            owner_app=APP_LABEL,
            label=gettext_lazy("Equipamentos"),
            order=500,
            visible=registers,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        )
    )
    register_dashboard_widget(
        DashboardWidget(
            name="med_equipment.due_plans",
            owner_app=APP_LABEL,
            label=gettext_lazy("Manutenção e calibração"),
            template="med_equipment/_due_widget.html",
            context=due_widget,
            table_key="med_equipment.equipmentbook",
            action="read",
        )
    )
