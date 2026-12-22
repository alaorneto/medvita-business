"""How the Estoque app plugs into Medvita Core: the consumable items, the consumer of their use, the alerts and the registries.

The consumer and the daily sweep run in the system context of the organization, without an actor.
The consumer reads the item consumed only by ``RecordsService.consumption_notice`` (the encounter
and the time, never the patient) and writes only the app's own rows. The alerts carry the item's
code and name and the location, never a person.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_inventory"
BALANCE_DOMAIN = "med_inventory.balance"
COUNT_DOMAIN = "med_inventory.count"
ITEM_DOMAIN = "med_inventory.item"
SWEEP_JOB = "med_inventory.sweep"
LOW_TYPE = "med_inventory.below_minimum"
EXPIRY_TYPE = "med_inventory.lot_expiring"


def offer(*, actor: Any) -> tuple[Any, ...]:
    """The consumable provider (#34): each active item with stock in each active location."""
    from .service_api import InventoryService

    return InventoryService().consumable_items(actor=actor)


def on_items_consumed(envelope: Any) -> None:
    """``med_records.items_consumed``: the item leaves the location's stock once; a repeated event changes nothing."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import NotFound

    from .models import Item, Location, Movement, StockBook
    from .service_api import PROVIDER, parse_ref, pick_lot, record_movement, to_quantity

    data = dict(envelope.data)
    if data.get("provider") != PROVIDER:
        return
    ref = parse_ref(str(data.get("item_ref", "")))
    if ref is None:
        return
    try:
        amount = to_quantity(str(data.get("quantity", "1")))
    except Exception:  # noqa: BLE001 - the record already checks it; a bad one is ignored, never retried
        return
    with transaction.atomic():
        location = Location.objects.select_for_update().filter(pk=ref[0]).first()
        item = Item.objects.filter(pk=ref[1]).first()
        if location is None or item is None or item.book_id != location.book_id:
            return
        if Movement.objects.filter(consumption_id=envelope.record_sysid).exists():
            return
        try:
            notice = RecordsService().consumption_notice(actor=None, consumption_id=envelope.record_sysid)
        except NotFound:
            return
        from zoneinfo import ZoneInfo

        from applications.med_patients.service_api import clinic_timezone

        day = notice.occurred_at.astimezone(ZoneInfo(clinic_timezone(actor=None).name)).date()
        record_movement(
            book=StockBook.objects.get(pk=item.book_id),
            item=item,
            location=location,
            lot=pick_lot(item, location, str(data.get("lot", "") or notice.lot)),
            kind=Movement.Kind.CONSUMPTION,
            amount=-amount,
            occurred_on=day,
            consumption_id=notice.consumption_id,
            encounter_id=notice.encounter_id,
        )


def sweep() -> None:
    """Every day: tell who reads the stock of each item below its minimum and of each lot near expiry, once.

    The minimum's alert goes again only after the balance came back to it; the lot's, once in its life.
    """
    from skeleton.service_api.notifications import NotificationService, Recipients

    from .models import Item, Location, Lot, Minimum, Movement
    from .service_api import EXPIRY_DAYS, _today, balance_of, text_quantity

    today = _today()
    service = NotificationService()
    everyone = Recipients(organization=True)
    for row in Minimum.objects.select_for_update().filter(quantity__gt=0):
        item, location = Item.objects.get(pk=row.item_id), Location.objects.get(pk=row.location_id)
        left = balance_of(item, location, any_lot=True)
        if left >= row.quantity:
            if row.alerted_at is not None:
                row.alerted_at = None
                row.save(update_fields={"alerted_at"})
            continue
        if row.alerted_at is not None or not item.is_active or not location.is_active:
            continue
        service.notify(
            actor=None,
            type_code=LOW_TYPE,
            recipients=everyone,
            payload=(
                ("item", f"{item.code} {item.name}"[:150]),
                ("location", location.name),
                ("quantity", f"{text_quantity(left)} {item.unit}"),
            ),
            dedupe_key=f"{LOW_TYPE}:{row.pk}:{timezone.now().date().isoformat()}",
        )
        row.alerted_at = timezone.now()
        row.save(update_fields={"alerted_at"})
    near = today + timedelta(days=EXPIRY_DAYS)
    for lot in Lot.objects.select_for_update().filter(expiry_alerted_at__isnull=True, expires_on__lte=near):
        item = Item.objects.get(pk=lot.item_id)
        places = Movement.objects.filter(lot=lot).values_list("location_id", flat=True).distinct()
        left = sum((balance_of(item, location, lot) for location in Location.objects.filter(pk__in=places)), Decimal(0))
        if left <= 0:
            continue
        service.notify(
            actor=None,
            type_code=EXPIRY_TYPE,
            recipients=everyone,
            payload=(
                ("item", f"{item.code} {item.name}"[:150]),
                ("lot", lot.number),
                ("expires_on", lot.expires_on.strftime("%d/%m/%Y")),
            ),
            dedupe_key=f"{EXPIRY_TYPE}:{lot.pk}",
        )
        lot.expiry_alerted_at = timezone.now()
        lot.save(update_fields={"expiry_alerted_at"})


def reads_stock(user: Any, notification: Any) -> bool:
    """Re-checked at fan-out: the person reads the book (the alert went to the organization).

    The fan-out runs in system context, where a service method with the person as actor finds no
    book (#199): the access policy is checked directly.
    """
    from skeleton.access.policies import authorized_queryset

    from .models import StockBook

    return authorized_queryset(StockBook, user=user, action="read").exists()


def stock_link(row: Any) -> str:
    from django.urls import reverse

    return reverse("med_inventory:home", args=(row.organization_id,))


def setup_done(*, actor: Any) -> bool:
    from .service_api import InventoryService

    return InventoryService().is_set_up(actor=actor)


# ------------------------------------------------------------------------------------ menu and home (#232)


def _book_use(actor: Any) -> str:
    """What the book is to the person, once per request: ``writes``, ``reads``, ``sets_up`` or empty."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import InventoryService

    def load() -> str:
        try:
            return "writes" if InventoryService().book(actor=actor).writable else "reads"
        except NotFound:
            return "sets_up" if "access.manage" in AccessService().capabilities(actor=actor) else ""

    return request_memo("med_inventory.book_use", actor.pk, load)


def _at_counter(actor: Any) -> bool:
    """Whether the person receives at the desk, so Estoque is under "Balcão" and not "Gestão"."""
    from applications.med_finance.service_api import FinanceService

    return FinanceService().finance_use(actor=actor).counter


def menu_visible(*, actor: Any) -> bool:
    use = _book_use(actor)
    return bool(use) and (use == "sets_up" or not _at_counter(actor))


def counter_visible(*, actor: Any) -> bool:
    return _book_use(actor) in ("writes", "reads") and _at_counter(actor)


def registers(*, actor: Any, organization_id: Any = None) -> bool:
    return _book_use(actor) == "writes"


def _attention(actor: Any) -> tuple[int, int]:
    """How many balances are below the minimum and expired, once per request."""
    from skeleton.service_api import request_memo

    from .service_api import InventoryService

    def load() -> tuple[int, int]:
        board = InventoryService().board(actor=actor)
        return board.below_minimum, board.expired

    return request_memo("med_inventory.attention", actor.pk, load)


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": what is below the minimum and what expired with stock left; counts only."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    below, expired = _attention(actor)
    url = reverse("med_inventory:home", args=(organization_id,))
    rows = []
    if expired:
        title = ngettext(
            "%(count)d lote vencido ainda no estoque", "%(count)d lotes vencidos ainda no estoque", expired
        )
        rows.append(
            {
                "title": title % {"count": expired},
                "detail": gettext("Separe e registre o descarte como ajuste."),
                "icon": "warning",
                "tone": "warning",
                "action": {"label": gettext("Ver vencidos"), "url": f"{url}?state=expired"},
            }
        )
    if below:
        title = ngettext("%(count)d item abaixo do mínimo", "%(count)d itens abaixo do mínimo", below)
        rows.append(
            {
                "title": title % {"count": below},
                "detail": gettext("Registre a entrada quando a compra chegar."),
                "icon": "tables",
                "action": {"label": gettext("Ver itens"), "url": f"{url}?state=below"},
            }
        )
    return {"rows": rows} if rows else None


def register_all() -> None:
    """Called in ``ready()``: the registries of Medvita Core, the consumer, the sweep, the alerts and the step."""
    from applications.med_finance.service_api import BillOrigin, register_bill_origin
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from applications.med_records.service_api import register_consumable_provider
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.navigation_visibility import register_navigation_visibility
    from skeleton.system.slots import SlotContribution, contribute
    from skeleton.web.vocabulary import register_status

    from .service_api import COUNT_SEQUENCE, ITEM_SEQUENCE, PROVIDER

    register_sequence(SequenceSpec(key=ITEM_SEQUENCE, period="none", template="IT{number:06d}", owner_app=APP_LABEL))
    register_sequence(SequenceSpec(key=COUNT_SEQUENCE, period="none", template="IN{number:06d}", owner_app=APP_LABEL))
    register_consumer(
        "med_records.items_consumed", "med_inventory.stock_on_consumed", on_items_consumed, owner_app=APP_LABEL
    )
    register_consumable_provider(PROVIDER, offer)
    register_bill_origin(BillOrigin(APP_LABEL, gettext_lazy("Estoque")))
    register_job_type(JobType(code=SWEEP_JOB, handler=sweep, run_as="system", owner_app=APP_LABEL))
    register_periodic(SWEEP_JOB, SWEEP_JOB, daily_at=time(9, 0))
    register_notification_type(
        NotificationType(
            code=LOW_TYPE,
            label="Estoque abaixo do mínimo",  # A plain string: the core inbox returns it as is.
            payload_fields=("item", "location", "quantity"),
            owner_app=APP_LABEL,
            open_url=stock_link,
            authorize=reads_stock,
            description=gettext_lazy("Quando o saldo de um item num local fica abaixo do mínimo."),
            fields=(
                NotificationField("item", gettext_lazy("Item")),
                NotificationField("location", gettext_lazy("Local")),
                NotificationField("quantity", gettext_lazy("Saldo")),
            ),
            title=gettext_lazy("{item} abaixo do mínimo em {location}"),
            body=gettext_lazy("O saldo é {quantity}. Registre a compra quando o item chegar."),
        )
    )
    register_notification_type(
        NotificationType(
            code=EXPIRY_TYPE,
            label="Lote perto de vencer",
            payload_fields=("item", "lot", "expires_on"),
            owner_app=APP_LABEL,
            open_url=stock_link,
            authorize=reads_stock,
            description=gettext_lazy("Trinta dias antes de vencer um lote com saldo."),
            fields=(
                NotificationField("item", gettext_lazy("Item")),
                NotificationField("lot", gettext_lazy("Lote")),
                NotificationField("expires_on", gettext_lazy("Validade")),
            ),
            title=gettext_lazy("Lote {lot} de {item} vence em {expires_on}"),
            body=gettext_lazy("Use primeiro este lote ou registre o descarte como ajuste."),
        )
    )
    register_status(
        BALANCE_DOMAIN,
        {
            "ok": (gettext_lazy("Em dia"), "success"),
            "below_minimum": (gettext_lazy("Abaixo do mínimo"), "warning"),
            "expiring": (gettext_lazy("Vence em breve"), "warning"),
            "expired": (gettext_lazy("Vencido"), "danger"),
            "negative": (gettext_lazy("Saldo negativo"), "danger"),
        },
    )
    register_status(
        COUNT_DOMAIN,
        {"open": (gettext_lazy("Aberto"), "brand"), "closed": (gettext_lazy("Fechado"), "neutral")},
    )
    register_status(
        ITEM_DOMAIN,
        {"active": (gettext_lazy("Ativo"), "success"), "inactive": (gettext_lazy("Inativo"), "neutral")},
    )
    register_setup_step(
        SetupStep(
            "med_inventory.book",
            gettext("Estoque"),
            "med_inventory:setup",
            setup_done,
            66,
            description=gettext_lazy("Os materiais e as vacinas por local e lote, com aviso do que está acabando."),
        )
    )
    register_navigation_visibility("med_inventory:home", menu_visible)
    register_navigation_visibility("med_inventory:counter", counter_visible)
    contribute(
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_inventory.home_stock",
            owner_app=APP_LABEL,
            label=gettext_lazy("Estoque"),
            order=600,
            visible=registers,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        )
    )
