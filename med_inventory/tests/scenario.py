"""A clinic that keeps its stock, made through the public services of Medvita Core and of this app.

Organization A gets the finance with its payables and a supplier, and the book of the stock of the
reception and the finance, read by the professionals, with two items and two locations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientService

from ..service_api import InventoryService


@dataclass
class Scenario:
    clinic: Any
    supplier: Any
    gauze: Any
    vaccine: Any
    pharmacy: Any
    room: Any
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def as_reception(self) -> Any:
        return self.clinic.as_user(self.side.reception)

    def today(self) -> date:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("America/Sao_Paulo")).date()

    def buy(self, item: Any = None, location: Any = None, quantity: Any = "10", **values: Any) -> Any:
        data = {
            "item_id": (item or self.gauze).sysid,
            "location_id": (location or self.pharmacy).sysid,
            "quantity": quantity,
            "occurred_on": self.today(),
            "supplier_id": self.supplier.sysid,
            "amount": 5_000,
            "category": "med_finance.expense_supplies",
            "due_date": self.today() + timedelta(days=30),
            "idempotency_key": self.key("buy"),
        } | values
        with self.as_reception() as actor:
            return InventoryService().record_purchase(actor=actor, **data)

    def stock(self, **values: Any) -> Any:
        with self.as_reception() as actor:
            return InventoryService().stock(actor=actor, **values)

    def balance(self, item: Any = None, location: Any = None) -> Any:
        return sum(
            (
                row.quantity
                for row in self.stock(item_id=(item or self.gauze).sysid, location_id=(location or self.pharmacy).sysid)
            ),
            start=0,
        )

    def bills(self) -> Any:
        with self.clinic.as_user(self.side.finance) as actor:
            return FinanceService().bills(actor=actor)


def build(clinic: Any) -> Scenario:
    """Organization A ready to keep its stock, with the app active and its book."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_inventory")
    finance = FinanceService()
    service = InventoryService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        finance.setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            price_manager_group_ids=(groups["finance"],),
            idempotency_key="finance",
        )
        finance.setup_payables(
            actor=admin, writer_group_ids=(groups["reception"], groups["finance"]), idempotency_key="payables"
        )
        service.setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            reader_group_ids=(groups["professionals"], groups["physicians"]),
            idempotency_key="book",
        )
    with clinic.as_user(side.reception) as actor:
        supplier = finance.add_supplier(
            actor=actor, name="Distribuidora Hospitalar Ltda", document="11222333000181", idempotency_key="supplier"
        )
        gauze = service.add_item(actor=actor, name="Gaze estéril", unit="pct", idempotency_key="gauze")
        vaccine = service.add_item(
            actor=actor, name="Vacina influenza", unit="dose", kind="vaccine", tracks_lots=True, idempotency_key="flu"
        )
        pharmacy = service.add_location(actor=actor, name="Farmácia", idempotency_key="pharmacy")
        room = service.add_location(actor=actor, name="Sala de vacinas", idempotency_key="room")
    return Scenario(clinic, supplier, gauze, vaccine, pharmacy, room)


@pytest.fixture
def scenario(clinic):
    return build(clinic)
