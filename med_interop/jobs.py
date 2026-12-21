"""The job of the Interoperabilidade app: send one dose's RIA-R to the RNDS.

It runs in the system (``run_as="system"``): it reads only the app's own rows and reaches the
clinic's A1 through ``SignatureService.tls_identity`` (``A1_APPS``). The idempotency key of the job
is the record's ``sysid`` with its attempt; the ``Bundle``'s ``identifier.value`` is the record's
``sysid`` (the replaced one's, in a correction), so the RNDS recognizes a document it already has
(``EHR-ERR866``). The token lives only in this module's local variables, for the call: never in a
row, a log, an event, an error or a URL. A network failure, a 5xx or a second expired token raise
``Unavailable`` and the core tries again; any other refusal keeps the RNDS's code and stops.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.jobs import JobService

from . import backends, services
from .fhir import ria
from .models import RndsSettings, VaccineRecord

APP_LABEL = "med_interop"
SEND_JOB = "med_interop.send"
# Retries over about 17 hours (2, 4, 8 ... 512 minutes), inside the 24 hours of the Portaria 5.663/2024.
MAX_ATTEMPTS = 10
BACKOFF = 120.0
Status = VaccineRecord.Status


def enqueue_send(actor: Any, row: VaccineRecord) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=SEND_JOB,
        payload=(("record_id", str(row.pk)),),
        idempotency_key=f"interop-send:{row.pk}:{row.attempts}",
    )


def _identity(config: RndsSettings) -> Any:
    """The A1's TLS identity, in memory; ``Conflict`` with a code when it cannot be used."""
    from applications.med_signature.service_api import SignatureService

    if config.certificate_id is None:
        raise Conflict("certificate_missing")
    try:
        return SignatureService().tls_identity(actor=None, certificate_id=config.certificate_id)
    except (NotFound, Forbidden, Conflict):
        raise Conflict("certificate_unusable") from None


def dose(row: VaccineRecord, config: RndsSettings, replaced: VaccineRecord | None, now: Any) -> ria.Dose:
    zone = ZoneInfo(row.zone or "America/Sao_Paulo")
    return ria.Dose(
        requester_id=config.requester_id,
        cnes=config.cnes,
        identifier=row.document_identifier,
        patient=row.patient_identifier,
        professional_cns=row.professional_cns,
        vaccine_code=row.vaccine_code,
        manufacturer_code=row.manufacturer_code,
        lot=row.lot,
        dose=row.dose,
        route=row.route,
        site=row.site,
        strategy=row.strategy,
        group=row.group,
        maternal=row.maternal,
        applied_at=timezone.localtime(row.applied_at, zone),
        timestamp=timezone.localtime(now, zone),
        expiry=row.expiry,
        leprosy_contact=row.leprosy_contact,
        replaces=replaced.rnds_id if replaced is not None else "",
    )


def _refused(record_id: Any, code: str) -> None:
    with transaction.atomic():
        row = VaccineRecord.objects.select_for_update().get(pk=record_id)
        if row.status == Status.SENDING:
            services.move(row, Status.REFUSED, code=code[:40])


def _sent(record_id: Any, rnds_id: str, sent: dict[str, Any], code: str = "") -> None:
    """Keep the RNDS's id and seal what was sent; a correction moves the dose it replaces to "replaced"."""
    from skeleton.common.sealing import digest

    with transaction.atomic():
        row = VaccineRecord.objects.select_for_update().get(pk=record_id)
        if row.status != Status.SENDING:
            return
        now = timezone.now()
        services.move(row, Status.SENT, rnds_id=rnds_id, sent_at=now, code=code, missing="")
        row.apply_seal(actor_id=row.author, digest=digest({"bundle": sent, "rnds_id": rnds_id}), at=now)
        row.save()
        if row.replaces_id:
            replaced = VaccineRecord.objects.select_for_update().get(pk=row.replaces_id)
            if services.can_move(replaced.status, Status.REPLACED):
                services.move(replaced, Status.REPLACED, replaced_by=row)


def send_job(*, record_id: Any) -> None:
    """Send the RIA-R of a dose "sending" and keep the RNDS's id, or the code of the refusal.

    ``EHR-ERR866`` on a dose that replaces none means the RNDS already has this document (a send
    whose answer was lost): the dose is sent, without the id the RNDS did not return. On a
    correction, which reuses the replaced one's identifier, it is a refusal (confirmed in the
    homologation, ADR 1).
    """
    row = VaccineRecord.objects.filter(pk=record_id).first()
    if row is None or row.status != Status.SENDING:
        return
    config = RndsSettings.objects.filter(book_id=row.book_id).first()
    if not services.settings_complete(config):
        services.move(row, Status.PENDING, missing="settings")
        return
    try:
        identity = _identity(config)
    except Conflict as error:
        _refused(row.pk, error.code)
        return
    replaced = VaccineRecord.objects.filter(pk=row.replaces_id).first() if row.replaces_id else None
    if row.replaces_id and (replaced is None or not replaced.rnds_id):
        _refused(row.pk, "replaced_without_id")
        return
    bundle = ria.bundle(dose(row, config, replaced, timezone.now() - timedelta(seconds=5)))
    client = backends.backend()
    environment = row.environment or config.environment
    try:
        answer = _exchange(client, environment, config.uf, identity, row.professional_cns, bundle)
    except backends.TokenRefused as error:
        _refused(row.pk, error.code)
        return
    except InvalidInput:
        _refused(row.pk, "tls_certificate")
        return
    except Forbidden as error:
        _refused(row.pk, f"outbound:{getattr(error, 'code', '')}"[:40])
        return
    if answer.status == backends.SENT:
        _sent(row.pk, answer.rnds_id, bundle)
    elif answer.status == backends.DUPLICATE and not row.replaces_id:
        _sent(row.pk, "", bundle, code=backends.DUPLICATE_CODE)
    else:
        _refused(row.pk, answer.code or "refused")


def _exchange(client: Any, environment: str, uf: str, identity: Any, cns: str, bundle: dict[str, Any]) -> Any:
    """The token and the send; an expired token is asked once more, then the job tries again later."""
    token = client.token(environment=environment, identity=identity)
    answer = client.send(environment=environment, uf=uf, token=token, professional_cns=cns, bundle=bundle)
    if answer.status == backends.UNAUTHORIZED:
        token = client.token(environment=environment, identity=identity)
        answer = client.send(environment=environment, uf=uf, token=token, professional_cns=cns, bundle=bundle)
        if answer.status == backends.UNAUTHORIZED:
            raise Unavailable()
    return answer
