"""The jobs of the NFS-e app: send the DPS, cancel the NFS-e and the hourly review of the automatic mode.

The send and the cancellation run in the system (``run_as="system"``): they only read the app's own
rows and reach the clinic's A1 through ``SignatureService`` (``A1_APPS``). The DPS number is reserved
once, under a lock on the emitter, and the signed DPS is kept, so a retry sends the same document;
an interrupted send or a duplicate (``E0014``) is recovered by the DPS's Id. The idempotency key of
each signature is the invoice's ``sysid``. A network failure raises ``Unavailable`` and the core
tries again; a rejection keeps the issuer's code, never its text.

A replacement (#204) is sent as any other DPS, with the ``subst`` group: when it is authorized, the
issuer registers the replacement on the old NFS-e and the app moves the old one to "replaced"; a
rejection leaves the old one as it was.

The review of the automatic mode runs as who turned it on (``run_as="actor"``), so it reads only the
payments that person reads, and schedules itself for the next hour while the mode lasts.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.jobs import JobService

from . import backends, dps, services
from .models import Emitter, Invoice

APP_LABEL = "med_nfse"
EMIT_JOB = "med_nfse.emit"
CANCEL_JOB = "med_nfse.cancel"
SCAN_JOB = "med_nfse.review_scan"
PURPOSE_DPS = "med_nfse.dps"
PURPOSE_CANCEL = "med_nfse.cancellation"
Status = Invoice.Status


def enqueue_emit(actor: Any, invoice: Invoice) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=EMIT_JOB,
        payload=(("invoice_id", str(invoice.pk)),),
        idempotency_key=f"nfse-emit:{invoice.pk}:{invoice.attempts}",
    )


def enqueue_send(invoice: Invoice) -> None:
    """The second step of the send, after the reservation committed: it sends the DPS kept on the row."""
    JobService().enqueue(
        actor=None,
        job_type=EMIT_JOB,
        payload=(("invoice_id", str(invoice.pk)),),
        idempotency_key=f"nfse-send:{invoice.pk}:{invoice.attempts}",
    )


def enqueue_cancel(actor: Any, invoice: Invoice) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=CANCEL_JOB,
        payload=(("invoice_id", str(invoice.pk)),),
        idempotency_key=f"nfse-cancel:{invoice.pk}:{invoice.attempts}",
    )


def schedule_scan(actor: Any, generation: Any, when: datetime) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=SCAN_JOB,
        payload=(("generation", str(generation)),),
        idempotency_key=f"nfse-scan:{generation}:{when.isoformat()}",
        run_after=when,
    )


def zone(actor: Any) -> ZoneInfo:
    """The practice's zone, for the DPS's local time; the suite's zone when the agenda is not set up."""
    from applications.med_scheduling.service_api import SchedulingService

    try:
        name = SchedulingService().practice(actor=actor).timezone
    except (NotFound, Forbidden):
        name = ""
    return ZoneInfo(name or "America/Sao_Paulo")


def _signer(certificate_id: Any, key: str, purpose: str) -> dps.Signer:
    from applications.med_signature.service_api import SignatureService

    def sign(digest: str) -> str:
        signed = SignatureService().sign_digests(
            actor=None,
            certificate_id=certificate_id,
            digests=(digest,),
            purpose=purpose,
            idempotency_key=key,
            algorithm="sha1",
        )
        return signed[0].signature

    return sign


def _credentials(emitter: Emitter) -> tuple[Any, str]:
    """The A1's TLS identity and its certificate (PEM); ``Conflict`` with a code when it cannot be used."""
    from applications.med_signature.service_api import SignatureService

    if emitter.certificate_id is None:
        raise Conflict("certificate_missing")
    service = SignatureService()
    try:
        identity = service.tls_identity(actor=None, certificate_id=emitter.certificate_id)
        chain = service.certificate_chain(actor=None, certificate_id=emitter.certificate_id)
    except (NotFound, Forbidden, Conflict):
        raise Conflict("certificate_unusable") from None
    return identity, chain.certificate


def _dps_data(invoice: Invoice, emitter: Emitter, when: datetime) -> dps.DpsData:
    replaced = Invoice.objects.filter(pk=invoice.replaces_id).first() if invoice.replaces_id else None
    if invoice.replaces_id and (replaced is None or not replaced.access_key):
        raise dps.DpsError("replaces_key")
    return dps.DpsData(
        environment=invoice.environment,
        issued_at=when,
        competence=invoice.competence,
        series=invoice.series,
        number=invoice.number or 0,
        municipality=emitter.municipality,
        cnpj=emitter.cnpj,
        municipal_registration=emitter.municipal_registration,
        simples=emitter.simples,
        simples_regime=emitter.simples_regime,
        special_regime=emitter.special_regime,
        payer_document=invoice.payer_document,
        payer_name=invoice.payer_name,
        service_code=emitter.service_code,
        municipal_service_code=emitter.municipal_service_code,
        nbs=emitter.nbs,
        description=invoice.description,
        amount=invoice.amount,
        iss_rate=emitter.iss_rate,
        simples_rate=emitter.simples_rate,
        ibs_cst=emitter.ibs_cst,
        ibs_class=emitter.ibs_class,
        operation_code=emitter.operation_code,
        replaces_key=replaced.access_key if replaced is not None else "",
        replace_reason=invoice.replace_reason,
        replace_text=invoice.replace_text,
    )


def _reserve(invoice_id: Any) -> Invoice | None:
    """Give the queued invoice its DPS number and the signed DPS, once; ``None`` when it is not queued."""
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().filter(pk=invoice_id).first()
        if invoice is None or invoice.status != Status.QUEUED:
            return None
        if invoice.dps_xml:
            return invoice
        emitter = Emitter.objects.select_for_update().get(pk=invoice.emitter_id)
        if invoice.number is None:
            invoice.series, invoice.number = emitter.series, emitter.next_number
            emitter.next_number += 1
            emitter.save(update_fields={"next_number"})
        _identity, certificate = _credentials(emitter)
        when = timezone.localtime(timezone.now() - timedelta(seconds=30), zone(None))
        sign = _signer(emitter.certificate_id, f"nfse:{invoice.pk}:dps:{invoice.attempts}", PURPOSE_DPS)
        try:
            invoice.dps_id, invoice.dps_xml = dps.signed_dps(
                _dps_data(invoice, emitter, when), sign=sign, certificate_pem=certificate
            )
        except dps.DpsError as error:
            raise Conflict(f"dps_invalid:{error.code}") from None
        invoice.save(update_fields={"series", "number", "dps_id", "dps_xml"})
        return invoice


def _issued(invoice: Invoice, document: str) -> None:
    found = dps.read_nfse(document)
    if found is None:
        raise Unavailable()
    with transaction.atomic():
        # The replaced NFS-e is locked with its replacement, in one order, as the reversal locks them.
        pks = [invoice.pk] + ([invoice.replaces_id] if invoice.replaces_id else [])
        rows = {item.pk: item for item in Invoice.objects.select_for_update().filter(pk__in=pks).order_by("sysid")}
        row = rows[invoice.pk]
        if row.status != Status.QUEUED:
            return
        services.move(
            row,
            Status.ISSUED,
            access_key=found.access_key,
            nfse_number=found.number,
            nfse_xml=document,
            issued_at=timezone.now(),
            last_error="",
        )
        replaced = rows.get(row.replaces_id) if row.replaces_id else None
        # The issuer registered the replacement on the old NFS-e (e105102): the app records it.
        if replaced is not None and services.can_move(replaced.status, Status.REPLACED):
            services.move(replaced, Status.REPLACED, replaced_by=row)
        if row.cancel_requested:
            services.move(row, Status.CANCEL_PENDING)
            enqueue_cancel(None, row)


def _rejected(invoice_id: Any, code: str) -> None:
    with transaction.atomic():
        row = Invoice.objects.select_for_update().get(pk=invoice_id)
        if row.status != Status.QUEUED:
            return
        if row.cancel_requested:
            services.move(row, Status.DISCARDED, last_error=code[:80])
        else:
            services.move(row, Status.REJECTED, last_error=code[:80], dps_xml="")


def emit_job(*, invoice_id: Any) -> None:
    """Send the DPS of a queued invoice and keep the NFS-e, or the code of the rejection.

    Two steps, because the core rolls a job back when it fails: the first reserves the number and
    keeps the signed DPS, and enqueues the second, which sends it. A send the network interrupted
    is tried again with the same document, and the issuer recognizes it by its Id.
    """
    invoice = Invoice.objects.filter(pk=invoice_id).first()
    if invoice is None or invoice.status != Status.QUEUED:
        return
    if not invoice.dps_xml:
        try:
            reserved = _reserve(invoice_id)
        except Conflict as error:
            _rejected(invoice_id, error.code)
            return
        if reserved is not None:
            enqueue_send(reserved)
        return
    emitter = Emitter.objects.get(pk=invoice.emitter_id)
    try:
        identity, _certificate = _credentials(emitter)
    except Conflict as error:
        _rejected(invoice.pk, error.code)
        return
    issuer = backends.backend()
    try:
        answer = issuer.submit(environment=invoice.environment, identity=identity, signed_dps=invoice.dps_xml)
    except (InvalidInput, Forbidden):
        _rejected(invoice.pk, "tls_certificate")
        return
    if answer.status == backends.ISSUED:
        _issued(invoice, answer.nfse_xml)
        return
    if answer.status == backends.DUPLICATE:
        key = issuer.find_dps(environment=invoice.environment, identity=identity, dps_id=invoice.dps_id)
        document = issuer.fetch(environment=invoice.environment, identity=identity, access_key=key) if key else ""
        if not document:
            raise Unavailable()
        _issued(invoice, document)
        return
    _rejected(invoice.pk, services.error_code(answer.codes))


def cancel_job(*, invoice_id: Any) -> None:
    """Register the cancellation of an issued NFS-e whose payment was reversed (#14)."""
    invoice = Invoice.objects.filter(pk=invoice_id).first()
    if invoice is None or invoice.status != Status.CANCEL_PENDING:
        return
    emitter = Emitter.objects.get(pk=invoice.emitter_id)
    try:
        identity, certificate = _credentials(emitter)
        when = timezone.localtime(timezone.now() - timedelta(seconds=30), zone(None))
        sign = _signer(emitter.certificate_id, f"nfse:{invoice.pk}:cancel:{invoice.attempts}", PURPOSE_CANCEL)
        event = dps.signed_cancellation(
            environment=invoice.environment,
            access_key=invoice.access_key,
            cnpj=emitter.cnpj,
            when=when,
            reason=services.CANCEL_REASON,
            sign=sign,
            certificate_pem=certificate,
        )
    except (Conflict, dps.DpsError) as error:
        services.move(invoice, Status.CANCEL_REFUSED, last_error=getattr(error, "code", "dps_invalid")[:80])
        return
    try:
        answer = backends.backend().register_event(
            environment=invoice.environment, identity=identity, access_key=invoice.access_key, signed_event=event
        )
    except (InvalidInput, Forbidden):
        services.move(invoice, Status.CANCEL_REFUSED, last_error="tls_certificate")
        return
    with transaction.atomic():
        row = Invoice.objects.select_for_update().get(pk=invoice.pk)
        if row.status != Status.CANCEL_PENDING:
            return
        if answer.status == backends.REGISTERED:
            services.move(row, Status.CANCELLED, cancelled_at=timezone.now(), last_error="")
        else:
            services.move(row, Status.CANCEL_REFUSED, last_error=services.error_code(answer.codes))


def scan(*, actor: Any, generation: Any) -> None:
    """The hourly review of the automatic mode, as who turned it on; it stops when the mode changes."""
    from .service_api import NfseService

    emitter = Emitter.objects.order_by("created_at").first()
    if (
        emitter is None
        or not emitter.enabled
        or emitter.mode != Emitter.Mode.AUTOMATIC
        or str(emitter.scan_generation) != str(generation)
    ):
        return
    try:
        NfseService().review_payments(actor=actor)
    except (NotFound, Forbidden):
        return  # Who turned it on no longer changes the book: the mode waits for someone who does.
    schedule_scan(actor, generation, timezone.now() + timedelta(hours=1))


def new_generation() -> uuid.UUID:
    return uuid.uuid4()
