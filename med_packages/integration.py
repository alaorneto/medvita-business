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
# The tab "Financeiro" of the patient, whose second level has "Contas" and "Pacotes" (#231).
FINANCE_TAB = "med_finance.account"
# "Pacotes" as a tab of its own, only for who reads the packages and no cash desk: they have no "Financeiro".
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


def reads_packages(*, actor: Any, patient_id: Any = None) -> bool:
    """``visible`` of "Pacotes" beside "Contas": who reads the book; the page also asks for the patient."""
    return _book_use(actor) in ("writes", "reads")


def reads_a_desk(actor: Any) -> bool:
    """Whether the patient has the tab "Financeiro" for the person, as ``med_finance`` decides it."""
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import Forbidden, NotFound, request_memo

    def load() -> bool:
        try:
            return bool(FinanceService().desks(actor=actor))
        except (NotFound, Forbidden):
            return False

    return request_memo("med_packages.reads_a_desk", actor.pk, load)


def needs_own_tab(*, actor: Any, patient_id: Any = None) -> bool:
    """``visible`` of the tab of its own: the packages without a cash desk, so without "Financeiro"."""
    return reads_packages(actor=actor) and not reads_a_desk(actor)


def setup_done(*, actor: Any) -> bool:
    from .service_api import PackagesService

    return PackagesService().is_set_up(actor=actor)


# ------------------------------------------------------------------------------------ menu and home (#231)


def _book_use(actor: Any) -> str:
    """What the book is to the person, once per request: ``writes``, ``reads``, ``sets_up`` or empty."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import PackagesService

    def load() -> str:
        try:
            return "writes" if PackagesService().book(actor=actor).writable else "reads"
        except NotFound:
            return "sets_up" if "access.manage" in AccessService().capabilities(actor=actor) else ""

    return request_memo("med_packages.book_use", actor.pk, load)


def _at_counter(actor: Any) -> bool:
    """Whether the person only receives at the desk, so Pacotes is under "Balcão" and not "Financeiro"."""
    from applications.med_finance.service_api import FinanceService

    return FinanceService().finance_use(actor=actor).counter


def menu_visible(*, actor: Any) -> bool:
    use = _book_use(actor)
    return bool(use) and (use == "sets_up" or not _at_counter(actor))


def counter_visible(*, actor: Any) -> bool:
    return _book_use(actor) in ("writes", "reads") and _at_counter(actor)


def sells(*, actor: Any, organization_id: Any = None) -> bool:
    return _book_use(actor) == "writes"


def _attention(actor: Any) -> tuple[int, int]:
    """How many packages are ending and expiring, once per request."""
    from skeleton.service_api import request_memo

    from .service_api import PackagesService

    def load() -> tuple[int, int]:
        found = PackagesService().sold_packages(actor=actor)
        return found.ending, found.expiring

    return request_memo("med_packages.attention", actor.pk, load)


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": the packages about to end, to call the patients; counts only, never a name."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    ending, expiring = _attention(actor)
    url = reverse("med_packages:home", args=(organization_id,))
    rows = []
    if expiring:
        title = ngettext("%(count)d pacote vence em até 7 dias", "%(count)d pacotes vencem em até 7 dias", expiring)
        rows.append(
            {
                "title": title % {"count": expiring},
                "detail": gettext("Marque as sessões que faltam antes do fim da validade."),
                "icon": "calendar",
                "tone": "warning",
                "action": {"label": gettext("Ver pacotes"), "url": f"{url}?filter=expiring"},
            }
        )
    if ending:
        title = ngettext("%(count)d pacote na última sessão", "%(count)d pacotes na última sessão", ending)
        rows.append(
            {
                "title": title % {"count": ending},
                "detail": gettext("Ofereça a renovação."),
                "icon": "billing",
                "action": {"label": gettext("Ver pacotes"), "url": f"{url}?filter=ending"},
            }
        )
    return {"rows": rows} if rows else None


def manages_money(*, actor: Any, organization_id: Any = None) -> bool:
    """The numbers of the month are for who manages the clinic or pays its bills, and reads the book."""
    from applications.med_finance.service_api import FinanceService

    if _book_use(actor) not in ("writes", "reads"):
        return False
    use = FinanceService().finance_use(actor=actor)
    return use.manages or use.pays


def month_context(*, request: Any, actor: Any, organization_id: Any) -> Any:
    """The packages sold in the month so far."""
    from applications.med_patients.service_api import clinic_today
    from skeleton.system.slots import Highlight

    from .service_api import PackagesService
    from .templatetags.med_packages_format import reais

    today = clinic_today(actor=actor)
    sales = PackagesService().sales(actor=actor, start=today.replace(day=1), end=today)
    if not sales.count:
        return None
    return (Highlight(label=gettext("Pacotes vendidos"), value=str(sales.count), detail=reais(sales.amount)),)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_finance.patient_views",
            name="med_packages.patient_view",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pacotes"),
            order=10,
            visible=reads_packages,
            url_name="med_packages:patient",
        ),
        SlotContribution(
            slot="med_patients.tabs",
            name=TAB_CODE,
            owner_app=APP_LABEL,
            label=gettext_lazy("Pacotes"),
            order=45,
            visible=needs_own_tab,
            url_name="med_packages:patient",
        ),
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_packages.home_packages",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pacotes"),
            order=400,
            visible=sells,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        ),
        SlotContribution(
            slot="med_patients.home_month",
            name="med_packages.home_month",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pacotes do mês"),
            order=30,
            visible=manages_money,
            context=month_context,
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the consumer, the job, the registries of Medvita Core and the tab."""
    from applications.med_finance.service_api import ChargeOrigin, register_charge_origin
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.navigation_visibility import register_navigation_visibility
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
            "ending": (gettext_lazy("Acabando"), "warning"),
            "exhausted": (gettext_lazy("Esgotado"), "neutral"),
            "expired": (gettext_lazy("Vencido"), "neutral"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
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
    register_setup_step(
        SetupStep(
            "med_packages.book",
            gettext("Pacotes"),
            "med_packages:setup",
            setup_done,
            64,
            description=gettext_lazy("Sessões pagas antes, planos com cobrança mensal e orçamentos de procedimentos."),
        )
    )
    register_navigation_visibility("med_packages:home", menu_visible)
    register_navigation_visibility("med_packages:counter", counter_visible)
    for item in contributions():
        contribute(item)
