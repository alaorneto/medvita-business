"""How the Pacotes app plugs into Medvita Core: the consumer of completed visits, the cycle job and the registries.

The consumer and the job run in the system context of the organization, without an actor. The
consumer reads only this app's tables and the event's payload (the patient, the appointment type
and when it started); the job makes the cycle's charge by the finance's ``create_charge_by_origin``,
the one path the finance offers to a job.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_packages"
PACKAGE_DOMAIN = "med_packages.package"
QUOTE_DOMAIN = "med_packages.quote"
MEMBERSHIP_DOMAIN = "med_packages.membership"
TAB_CODE = "med_packages.tab"


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def on_appointment_completed(envelope: Any) -> None:
    """``med_scheduling.appointment_completed``: a session of the patient's package, if one fits (#61).

    The package that fits is active, has a session left, is not expired on the day of the visit and
    is of the visit's type (or of any type); among them, the one that expires first, then the oldest.
    A visit uses one session at most: the repeated event changes nothing.
    """
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    from .models import PatientPackage, SessionUse

    data = dict(envelope.data)
    patient = _uuid(data.get("patient"))
    kind = _uuid(data.get("appointment_type"))
    if patient is None or SessionUse.objects.filter(appointment_id=envelope.record_sysid).exists():
        return
    try:
        started = datetime.fromisoformat(str(data.get("starts_at", "")))
    except ValueError:
        started = envelope.occurred_at
    day = started.astimezone(ZoneInfo(clinic_timezone(actor=None).name)).date()
    candidates = PatientPackage.objects.select_for_update().filter(
        patient_id=patient, status=PatientPackage.Status.ACTIVE, purchased_on__lte=day
    )
    fitting = [
        row
        for row in candidates.order_by("created_at", "sysid")
        if (row.appointment_type_id is None or row.appointment_type_id == kind)
        and (row.expires_on is None or day <= row.expires_on)
        and SessionUse.objects.filter(package=row).count() < row.sessions_total
    ]
    fitting.sort(key=lambda row: (row.expires_on is None, row.expires_on or day, row.purchased_on))
    best = fitting[0] if fitting else None
    if best is None:
        return
    SessionUse(
        organization_id=envelope.organization_id, package=best, appointment_id=envelope.record_sysid, used_on=day
    ).save()


def run_cycle(*, actor: Any = None, membership_id: str) -> None:
    """The job of a membership: the charge of every cycle started by today, then the job of the next one (#62).

    A cancelled membership makes no more charges. A refusal of the finance stays on the cycle as a
    code; the cycle is not tried again on its own.
    """
    from applications.med_finance.service_api import ChargeItemInput, FinanceService
    from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

    from .models import Cycle, Membership
    from .service_api import _today, cycle_window, schedule_cycle

    membership = Membership.objects.select_for_update().filter(pk=_uuid(membership_id)).first()
    if membership is None or membership.status != Membership.Status.ACTIVE:
        return
    today = _today()
    number = Cycle.objects.filter(membership=membership).count() + 1
    while True:
        first, last = cycle_window(membership.starts_on, membership.interval_months, number)
        if first > today:
            break
        cycle = Cycle(
            organization_id=membership.organization_id,
            membership=membership,
            number=number,
            starts_on=first,
            ends_on=last,
        )
        cycle.save()
        item = ChargeItemInput(
            code=membership.product.code,
            description=gettext("%(name)s: %(start)s a %(end)s")
            % {"name": membership.name, "start": first.strftime("%d/%m/%Y"), "end": last.strftime("%d/%m/%Y")},
            unit_amount=membership.amount,
        )
        try:
            charge = FinanceService().create_charge_by_origin(
                actor=None,
                origin_app=APP_LABEL,
                origin_key=f"cycle:{membership.pk}:{number}",
                patient_id=membership.patient_id,
                items=(item,),
                due_date=max(first, today),
            )
        except InvalidInput:
            cycle.error = "refused"
        except (NotFound, Forbidden):
            cycle.error = "no_desk"
        except Conflict as error:
            cycle.error = f"finance:{error.code}"[:40]
        else:
            cycle.charge_id = charge.sysid
        cycle.save(update_fields={"charge_id", "error"})
        number += 1
    schedule_cycle(None, membership, number)


def reads_tab(*, actor: Any, patient_id: UUID) -> bool:
    """``visible`` of the "Pacotes" tab: who reads the book and the patient (NotFound hides it)."""
    from .service_api import PackagesService

    PackagesService().patient_summary(actor=actor, patient_id=patient_id)
    return True


def setup_done(*, actor: Any) -> bool:
    from .service_api import PackagesService

    return PackagesService().is_set_up(actor=actor)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_patients.tabs",
            name=TAB_CODE,
            owner_app=APP_LABEL,
            label=gettext("Pacotes"),
            order=45,
            visible=reads_tab,
            url_name="med_packages:patient",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the consumer, the job, the registries of Medvita Core and the tab."""
    from applications.med_finance.service_api import ChargeOrigin, register_charge_origin
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from .service_api import CYCLE_JOB, QUOTE_SEQUENCE

    register_consumer(
        "med_scheduling.appointment_completed",
        "med_packages.session_on_completed",
        on_appointment_completed,
        owner_app=APP_LABEL,
    )
    register_job_type(
        JobType(
            code=CYCLE_JOB,
            handler=run_cycle,
            payload_schema={"membership_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_sequence(SequenceSpec(key=QUOTE_SEQUENCE, period="none", template="OR{number:06d}", owner_app=APP_LABEL))
    register_charge_origin(ChargeOrigin(APP_LABEL, gettext_lazy("Pacotes")))
    register_status(
        PACKAGE_DOMAIN,
        {
            "active": (gettext_lazy("Ativo"), "success"),
            "exhausted": (gettext_lazy("Esgotado"), "neutral"),
            "expired": (gettext_lazy("Vencido"), "warning"),
            "cancelled": (gettext_lazy("Cancelado"), "danger"),
        },
    )
    register_status(
        "med_packages.product",
        {"on_sale": (gettext_lazy("À venda"), "success"), "off_sale": (gettext_lazy("Fora de venda"), "neutral")},
    )
    register_status(
        MEMBERSHIP_DOMAIN,
        {"active": (gettext_lazy("Ativo"), "success"), "cancelled": (gettext_lazy("Cancelado"), "neutral")},
    )
    register_status(
        QUOTE_DOMAIN,
        {
            "open": (gettext_lazy("Em aberto"), "brand"),
            "expired": (gettext_lazy("Vencido"), "warning"),
            "approved": (gettext_lazy("Aprovado"), "success"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
        },
    )
    register_setup_step(SetupStep("med_packages.book", gettext("Pacotes"), "med_packages:setup", setup_done, 64))
    for item in contributions():
        contribute(item)
