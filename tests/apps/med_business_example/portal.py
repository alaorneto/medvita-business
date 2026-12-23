"""What an app of another repository puts in the patient portal (#227), by the slots' names only.

The app keeps its own page (``runtime.portal_urls``) and offers it as cards on the portal's home
(``med_portal.home_links``); what the person has to do there goes to ``med_portal.home_tasks``. It
neither imports the portal app nor depends on it. Its authorization is the patients the portal links to
the person (``PatientService.portal_patients``), with the scope of what it shows.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

APP_LABEL = "med_business_example"


def _patients(actor: Any, scope: str) -> Any:
    from applications.med_patients.service_api import PatientService

    return PatientService().portal_patients(actor=actor, scope=scope)


def links(*, request: Any, actor: Any, organization_id: UUID) -> Any:
    """Two cards, each to a page of this app; none for who may not see the patient's documents."""
    from skeleton.system.slots import Highlight

    if not _patients(actor, "documents"):
        return None
    return (
        Highlight(label="Meu material", value="O que a clínica preparou", href_name="med_business_example_portal:home"),
        Highlight(label="Minha lista", value="Para levar", href_name="med_business_example_portal:list"),
    )


def tasks(*, request: Any, actor: Any, organization_id: UUID) -> dict[str, Any] | None:
    """One thing to do, for each patient the person acts for."""
    from django.urls import reverse

    rows = [
        {
            "title": "Ler o material novo",
            "detail": "Antes da consulta",
            "icon": "documentation",
            "patient_id": patient.sysid,
            "action": {
                "label": "Ler",
                "url": reverse("med_business_example_portal:home", args=(organization_id,)),
            },
        }
        for patient in _patients(actor, "act")
    ]
    return {"rows": rows} if rows else None


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_portal.home_links",
            name="med_business_example.pages",
            owner_app=APP_LABEL,
            label="Material do exemplo",
            order=50,
            context=links,
            icon="documentation",
        ),
        SlotContribution(
            slot="med_portal.home_tasks",
            name="med_business_example.reading",
            owner_app=APP_LABEL,
            label="Leitura do exemplo",
            order=50,
            context=tasks,
            template="skeleton/web/components/action-list.html",
        ),
    )
