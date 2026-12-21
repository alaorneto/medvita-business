"""The arithmetic of the sharing, without the database: rule choice, validity windows and exact splits.

Money is in integer centavos, percentages in basis points (10000 = 100%). Every split adds up to
the amount exactly: the centavos left by the integer division go one by one to the largest
remainders, and ties go to the earlier position (the order the caller gives, which is the members'
order), so the same inputs always split the same way (#158).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

FULL = 10000


def largest_remainder(amount: int, weights: Sequence[int]) -> list[int]:
    """Split ``amount`` by ``weights`` (non-negative integers, not all zero) into parts that add up to it.

    A negative amount splits as the positive one, with the signs flipped.
    """
    if amount < 0:
        return [-part for part in largest_remainder(-amount, weights)]
    total = sum(weights)
    if total <= 0 or any(weight < 0 for weight in weights):
        raise ValueError("weights must be non-negative and not all zero")
    parts = [amount * weight // total for weight in weights]
    rests = [amount * weight % total for weight in weights]
    left = amount - sum(parts)
    order = sorted(range(len(weights)), key=lambda index: (-rests[index], index))
    for index in order[:left]:
        parts[index] += 1
    return parts


def overlaps(start: date, end: date | None, other_start: date, other_end: date | None) -> bool:
    """Whether two validity windows (``end`` included, ``None`` open) share a day."""
    return (end is None or other_start <= end) and (other_end is None or start <= other_end)


def in_force(start: date, end: date | None, day: date) -> bool:
    return start <= day and (end is None or day <= end)


@dataclass(frozen=True, slots=True)
class Candidate:
    """A rule as the choice sees it: its dimensions and window; ``rule`` is whatever the caller keeps."""

    rule: Any
    item_code: str
    equipment_id: UUID | None
    starts_on: date
    ends_on: date | None


def specificity(item_code: str, equipment_id: UUID | None) -> int:
    """Item and equipment (3) win over the item (2), over the equipment (1), over the general rule (0)."""
    return (2 if item_code else 0) + (1 if equipment_id else 0)


def choose(candidates: Sequence[Candidate], *, item_code: str, equipment_ids: Sequence[UUID], day: date) -> Any:
    """The rule in force on ``day`` that matches the item and an equipment used, the most specific first."""
    best = None
    for candidate in candidates:
        if not in_force(candidate.starts_on, candidate.ends_on, day):
            continue
        if candidate.item_code and candidate.item_code != item_code:
            continue
        if candidate.equipment_id and candidate.equipment_id not in equipment_ids:
            continue
        rank = specificity(candidate.item_code, candidate.equipment_id)
        if best is None or rank > best[0]:
            best = (rank, candidate.rule)
    return None if best is None else best[1]


@dataclass(frozen=True, slots=True)
class Share:
    """A beneficiary of a revenue rule: ``percent`` in basis points or ``fixed`` centavos per unit."""

    key: Any
    kind: str
    value: int


def share_revenue(portion: int, *, base: int, item_total: int, quantity: int, shares: Sequence[Share]) -> list[int]:
    """What each share takes of the ``portion`` of an item paid (negative for a reversal).

    A percentage applies to ``base`` (the portion, or the portion net of the fees); a fixed amount
    per unit applies in the proportion the portion is of the item's total. Together they never
    take more than the portion; what is left stays with the clinic.
    """
    sign = -1 if portion < 0 else 1
    portion, base = abs(portion), abs(base)
    taken: list[int] = []
    left = portion
    for share in shares:
        if share.kind == "percent":
            part = base * share.value // FULL
        else:
            part = share.value * quantity * portion // item_total if item_total else 0
        part = min(part, left)
        left -= part
        taken.append(sign * part)
    return taken


def check_percentages(values: Sequence[int], *, exact: bool) -> bool:
    """Revenue shares add up to at most 100%; the shares of an expense divided by percentage to exactly 100%."""
    total = sum(values)
    return total == FULL if exact else total <= FULL
