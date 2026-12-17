"""The patient's link to the issued prescription (#104): the handler of the core's public link.

The core answers an unknown, expired or revoked link with its neutral page and hands over the
attached PDF, checked against its seal. The handler, in ``system_context`` of the organization,
checks again that the prescription is still issued and that the link is its latest one; it never
sees the request, a session or a member, and its page names no patient and no medicine.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

TEMPLATE = "med_prescription/public_unavailable.html"


def download(visit: Any) -> Any:
    from skeleton.service_api.public_links import PublicLinkDocument, PublicLinkPage

    from .models import Prescription

    row = Prescription.objects.filter(pk=visit.record_id).only("status", "link_id").first()
    if (
        row is None
        or row.status != Prescription.Status.ISSUED
        or row.link_id != visit.link_id
        or not visit.has_document
        or visit.method != "GET"
    ):
        return PublicLinkPage(TEMPLATE, {"title": gettext("Receita indisponível")}, 404)
    return PublicLinkDocument()
