"""Tables of the Convênios app: the book (container), the operators, their price tables and the guides.

The book belongs to the finance (who bills) and is read by the reception; everything else derives
from it (``access_parent``). The TUSS table is global, like the ICD-10 of the records, and written
only by ``load_insurance_tuss``. Rows of Medvita Core (the patient, the appointment, the charge) are
referenced by ``PROTECT`` foreign keys and read only through their services; the patient's health
plan card and the professional are kept by ``sysid`` and copied into the guide when it is issued,
because the guide is the document the operator receives. Money is in integer centavos. Nothing is
deleted: an operator and a table leave by ``is_active``, a price by its tombstone, a guide by its
status.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord, SystemRecord
from skeleton.service_api.app_secrets import AppSecretField


class TussProcedure(SystemRecord):
    """A procedure of the TUSS (ANS, table 22), global to the platform and written only by the load.

    The repository does not ship the table: the operator loads the file the ANS publishes.
    ``version`` is the TUSS release (``AAAAMM``) the term came from; ``listed`` turns false when a
    newer load no longer has the code, which stays for the tables and guides that use it. A guide
    bills the code in force on the day of the visit (TISS, Componente Organizacional): ``valid_from``
    and ``valid_until`` are the term's start and end of validity, empty when the file has none.
    """

    code = models.CharField(max_length=8, unique=True)
    term = models.CharField(max_length=300)
    version = models.CharField(max_length=6)
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    listed = models.BooleanField(default=True)
    search_text = models.CharField(max_length=320, db_index=True)

    class Meta(SystemRecord.Meta):
        ordering = ("code",)


class InsuranceBook(SecuredRecord):
    """The book of the operators, price tables and guides of the organization: one, made by the setup.

    It keeps the clinic as the TISS batch names it (#108): the CNPJ, the name (``nomeContratado``) and
    the CNES of the establishment. These are the app's own: Medvita Core has no CNES.
    """

    name = models.CharField(max_length=120)
    provider_cnpj = models.CharField(max_length=14, blank=True)
    provider_name = models.CharField(max_length=70, blank=True)
    cnes = models.CharField(max_length=7, blank=True)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Operator(OrganizationRecord):
    """A health plan operator the clinic bills, by its registration at the ANS (6 digits)."""

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    ans_code = models.CharField(max_length=6)
    name = models.CharField(max_length=120)
    cnpj = models.CharField(max_length=14)
    # Days from the guide to the due date of its charge: the operator's payment term.
    payment_days = models.PositiveIntegerField(default=30)
    # ``codigoPrestadorNaOperadora`` (#108): the clinic's code at this operator; empty, the CNPJ is used.
    provider_code = models.CharField(max_length=14, blank=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(ans_code__regex=r"^[0-9]{6}$"), name="med_insurance_operator_ans"),
            models.CheckConstraint(condition=Q(cnpj__regex=r"^[0-9]{14}$"), name="med_insurance_operator_cnpj"),
            models.CheckConstraint(condition=Q(payment_days__lte=180), name="med_insurance_operator_days"),
            models.UniqueConstraint(
                fields=("organization", "ans_code"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_operator_per_ans",
            ),
        ]
        ordering = ("name", "sysid")


class PriceTable(OrganizationRecord):
    """The prices an operator pays: for one plan of it (``plan_name``) or, empty, for every plan."""

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    plan_name = models.CharField(max_length=120, blank=True)
    # The plan name folded (no accents, lower case, single spaces), to match the patient's card.
    plan_key = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id", "operator_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "operator", "plan_key"),
                condition=Q(deleted_at__isnull=True, is_active=True),
                name="med_insurance_one_table_per_plan",
            ),
        ]
        ordering = ("plan_key", "name", "sysid")


class PriceItem(OrganizationRecord):
    """The value of one TUSS procedure in a table, in centavos."""

    table = models.ForeignKey(PriceTable, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=8)
    amount = models.PositiveIntegerField()
    immutable_fields = ("table_id", "code")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(code__regex=r"^[0-9]{8}$"), name="med_insurance_price_code"),
            models.CheckConstraint(condition=Q(amount__gte=1), name="med_insurance_price_amount"),
            models.UniqueConstraint(
                fields=("organization", "table", "code"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_price_per_code",
            ),
        ]
        ordering = ("code", "sysid")


class Guide(OrganizationRecord):
    """The TISS guide of one completed appointment paid by a health plan (#107).

    The consumer of ``appointment_completed`` creates it and issues it at once, without an actor:
    the card the appointment was booked by, the operator, the procedure and the price are copied,
    the charge is made and the guide gets its number (ADR 1). What cannot be completed stays
    "pending" with ``reason``, and a person who bills issues it once the cause is fixed.
    ``tried_at`` is the last attempt: the queue goes from the least recently tried, so guides
    stuck for good never hide the newer ones.
    """

    class Kind(models.TextChoices):
        CONSULTATION = "consultation", gettext_lazy("Guia de consulta")
        SADT = "sadt", gettext_lazy("Guia SP/SADT")

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("A conferir")
        ISSUED = "issued", gettext_lazy("Emitida")
        DISCARDED = "discarded", gettext_lazy("Descartada")

    class Analysis(models.TextChoices):
        """What the operator's latest statement said of an issued guide (#109); empty: no statement yet."""

        NONE = "", gettext_lazy("Sem demonstrativo")
        ANALYSIS = "analysis", gettext_lazy("Em análise")
        PAID = "paid", gettext_lazy("Paga")
        PARTIAL = "partial", gettext_lazy("Glosada em parte")
        GLOSSED = "glossed", gettext_lazy("Glosada")

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    reason = models.CharField(max_length=40, blank=True)
    # The billing code of the appointment's type: the TUSS procedure the guide bills.
    procedure_code = models.CharField(max_length=40, blank=True)
    performed_on = models.DateField()
    professional_id = models.UUIDField(null=True, blank=True)
    tried_at = models.DateTimeField(null=True, blank=True)
    # Who chose the card of a visit booked without it, or by a wrong one, and when (#107).
    card_chosen_by = models.UUIDField(null=True, blank=True)
    card_chosen_at = models.DateTimeField(null=True, blank=True)
    # Filled when issued, from the services of Medvita Core.
    number = models.CharField(max_length=20, blank=True)
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    # The operator's name as it was when the guide was issued: a frozen copy, for the events (#110).
    operator_name = models.CharField(max_length=120, blank=True)
    coverage_id = models.UUIDField(null=True, blank=True)
    # ``numeroCarteira`` of the TISS: up to 20 characters. The guide carries no beneficiary name.
    card_number = models.CharField(max_length=20, blank=True)
    plan_name = models.CharField(max_length=120, blank=True)
    card_valid_until = models.DateField(null=True, blank=True)
    procedure_term = models.CharField(max_length=300, blank=True)
    professional_name = models.CharField(max_length=200, blank=True)
    # ``conselhoProfissional`` of the TISS (06 CRM, 08 CRO...), the number and the UF in letters; the
    # IBGE code of ``dm_UF`` is the batch's conversion (#108). The consumer cannot read the council
    # (``SchedulingService.professional`` takes an actor): a person's ``issue_guides`` or batch fills it.
    council_code = models.CharField(max_length=2, blank=True)
    council_number = models.CharField(max_length=20, blank=True)
    council_state = models.CharField(max_length=2, blank=True)
    amount = models.PositiveIntegerField(default=0)
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.UUIDField(null=True, blank=True)
    # The operator's latest statement of the guide (#109): released and glossed values, in centavos.
    analysis = models.CharField(max_length=8, choices=Analysis.choices, blank=True)
    released_amount = models.PositiveIntegerField(default=0)
    glossed_amount = models.PositiveIntegerField(default=0)
    analysed_on = models.DateField(null=True, blank=True)
    # What this app registered as received from the operator in the Finance, less what was reversed (#110).
    received_amount = models.PositiveIntegerField(default=0)
    # The prior authorization of the procedure at the operator (#241): the code (``senha``), its
    # dates and the operator's own number of the guide. Frozen once the guide has been in a batch.
    authorization_code = models.CharField(max_length=20, blank=True)
    authorized_on = models.DateField(null=True, blank=True)
    authorization_valid_until = models.DateField(null=True, blank=True)
    operator_guide_number = models.CharField(max_length=20, blank=True)
    immutable_fields = ("book_id", "appointment_id", "patient_id", "performed_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_guide_per_appointment",
            ),
            models.UniqueConstraint(
                fields=("organization", "number"),
                condition=Q(deleted_at__isnull=True) & ~Q(number=""),
                name="med_insurance_one_guide_per_number",
            ),
            models.CheckConstraint(
                condition=~Q(status="issued") | (~Q(number="") & Q(operator__isnull=False) & Q(charge__isnull=False)),
                name="med_insurance_issued_guide_complete",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "status", "performed_on"), name="med_insurance_guide_queue"),
            models.Index(fields=("organization", "status", "tried_at"), name="med_insurance_guide_tries"),
        ]
        ordering = ("-performed_on", "-created_at", "sysid")


class ProfessionalCode(OrganizationRecord):
    """The CBO-S of a professional of the schedule, as the TISS guide needs it (``dm_CBOS``, #108).

    Medvita Core keeps the professional's specialty in free text; the guide needs a code of the
    closed list of the schema, so the app keeps it, one per professional (by ``sysid``).
    """

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    professional_id = models.UUIDField()
    cbos = models.CharField(max_length=6)
    immutable_fields = ("book_id", "professional_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(cbos__regex=r"^[0-9]{6}$"), name="med_insurance_cbos_digits"),
            models.UniqueConstraint(
                fields=("organization", "professional_id"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_cbos_per_professional",
            ),
        ]
        ordering = ("created_at", "sysid")


class Batch(OrganizationRecord):
    """A TISS batch (``loteGuias``) of one operator, one kind of guide and one period, closed when built.

    Closing freezes what the file writes beyond the guides (the clinic's identification, the
    transaction's day and time, the kind of care) and records the file's SHA-256 and TISS hash: the
    XML is rebuilt from this, the guides and their ``BatchGuide`` rows for each download, and must
    match (ADR 7). Cancelling it frees its guides for another batch.
    """

    class Status(models.TextChoices):
        CLOSED = "closed", gettext_lazy("Fechado")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=Guide.Kind.choices)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.CLOSED)
    number = models.CharField(max_length=12)
    period_start = models.DateField()
    period_end = models.DateField()
    operator_ans = models.CharField(max_length=6)
    provider_code = models.CharField(max_length=14, blank=True)
    provider_cnpj = models.CharField(max_length=14, blank=True)
    provider_name = models.CharField(max_length=70, blank=True)
    cnes = models.CharField(max_length=7)
    transaction_date = models.DateField()
    transaction_time = models.TimeField()
    consultation_type = models.CharField(max_length=1, blank=True)
    service_type = models.CharField(max_length=2, blank=True)
    guide_count = models.PositiveSmallIntegerField()
    total = models.PositiveBigIntegerField()
    xml_sha256 = models.CharField(max_length=64)
    tiss_hash = models.CharField(max_length=32)
    closed_by = models.UUIDField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.UUIDField(null=True, blank=True)
    immutable_fields = (
        "book_id",
        "operator_id",
        "kind",
        "number",
        "period_start",
        "period_end",
        "operator_ans",
        "provider_code",
        "provider_cnpj",
        "provider_name",
        "cnes",
        "transaction_date",
        "transaction_time",
        "consultation_type",
        "service_type",
        "guide_count",
        "total",
        "xml_sha256",
        "tiss_hash",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "number"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_batch_per_number",
            ),
            models.CheckConstraint(
                condition=Q(guide_count__gte=1, guide_count__lte=100), name="med_insurance_batch_size"
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")), name="med_insurance_batch_period"
            ),
        ]
        ordering = ("-created_at", "sysid")


class BatchGuide(OrganizationRecord):
    """A guide in a batch, in its order, with the CBO-S frozen when the batch was closed.

    ``live`` is false once the batch is cancelled: a guide is in one live batch at most (database
    constraint), and the cancelled batch keeps the record of what it had.
    """

    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="+")
    guide = models.ForeignKey(Guide, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveSmallIntegerField()
    cbos = models.CharField(max_length=6)
    live = models.BooleanField(default=True)
    immutable_fields = ("batch_id", "guide_id", "position", "cbos")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "guide"),
                condition=Q(deleted_at__isnull=True, live=True),
                name="med_insurance_one_live_batch_per_guide",
            ),
            models.UniqueConstraint(
                fields=("organization", "batch", "position"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_batch_position",
            ),
        ]
        ordering = ("position", "sysid")


class Statement(OrganizationRecord):
    """An operator's statement of account analysis (``demonstrativoAnaliseConta``), imported (#109).

    One per operator and number: importing the same statement again finds it (same digest, the
    SHA-256 of its canonical XML) and changes nothing; the same number with other content is refused.
    It keeps the totals the operator wrote and how many of its guides matched this app's guides; the
    file itself is not kept.
    """

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=20)
    issued_on = models.DateField()
    informed = models.PositiveBigIntegerField()
    processed = models.PositiveBigIntegerField()
    released = models.PositiveBigIntegerField()
    glossed = models.PositiveBigIntegerField()
    guide_count = models.PositiveIntegerField()
    unmatched_count = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    imported_by = models.UUIDField(null=True, blank=True)
    immutable_fields = (
        "book_id",
        "operator_id",
        "number",
        "issued_on",
        "informed",
        "processed",
        "released",
        "glossed",
        "guide_count",
        "unmatched_count",
        "digest",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "operator", "number"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_statement_per_number",
            ),
        ]
        ordering = ("-issued_on", "-created_at", "sysid")


class StatementGuide(OrganizationRecord):
    """A guide of this app in a statement: the operator's situation (``dm_statusProtocolo``) and values."""

    statement = models.ForeignKey(Statement, on_delete=models.PROTECT, related_name="+")
    guide = models.ForeignKey(Guide, on_delete=models.PROTECT, related_name="+")
    protocol = models.CharField(max_length=12, blank=True)
    operator_number = models.CharField(max_length=20, blank=True)
    situation = models.CharField(max_length=2)
    informed = models.PositiveIntegerField()
    processed = models.PositiveIntegerField()
    released = models.PositiveIntegerField()
    glossed = models.PositiveIntegerField()
    immutable_fields = (
        "statement_id",
        "guide_id",
        "protocol",
        "operator_number",
        "situation",
        "informed",
        "processed",
        "released",
        "glossed",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "statement", "guide"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_statement_guide_once",
            ),
        ]
        ordering = ("guide__number", "sysid")


class Gloss(OrganizationRecord):
    """A glosa of a guide in a statement, with its TISS reason (``dm_tipoGlosa``), and its appeal (#109).

    ``item`` is the ``sequencialItem`` of the procedure (0: a reason for the whole guide, with no
    value). The appeal is the person's justification (``st_texto500``), who wrote it and when; it is
    sent to the operator by its portal, and the answer comes in a later statement of the guide.
    """

    statement = models.ForeignKey(Statement, on_delete=models.PROTECT, related_name="+")
    statement_guide = models.ForeignKey(StatementGuide, on_delete=models.PROTECT, related_name="+")
    item = models.PositiveSmallIntegerField()
    procedure_code = models.CharField(max_length=10, blank=True)
    code = models.CharField(max_length=4)
    amount = models.PositiveIntegerField()
    appeal_text = models.CharField(max_length=500, blank=True)
    appealed_at = models.DateTimeField(null=True, blank=True)
    appealed_by = models.UUIDField(null=True, blank=True)
    immutable_fields = ("statement_id", "statement_guide_id", "item", "procedure_code", "code", "amount")

    class Meta(OrganizationRecord.Meta):
        ordering = ("statement_guide", "item", "sysid")


class GuideReceipt(OrganizationRecord):
    """What the operator deposited for a guide of a statement, registered in the Finance as a payment (#110).

    One live receipt per statement and guide (database constraint): confirming the statement again
    registers nothing more. The payment is the Finance's; when it is reversed there
    (``payment_reversed``), the receipt gets ``reversed_at``, the guide's ``received_amount`` drops by
    its amount, and the guide can be received again from the same statement (a deposit typed wrong).
    """

    guide = models.ForeignKey(Guide, on_delete=models.PROTECT, related_name="+")
    statement = models.ForeignKey(Statement, on_delete=models.PROTECT, related_name="+")
    statement_guide = models.ForeignKey(StatementGuide, on_delete=models.PROTECT, related_name="+")
    amount = models.PositiveIntegerField()
    method = models.CharField(max_length=20)
    payment_id = models.UUIDField()
    received_by = models.UUIDField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("guide_id", "statement_id", "statement_guide_id", "amount", "method", "payment_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "statement_guide"),
                condition=Q(deleted_at__isnull=True, reversed_at__isnull=True),
                name="med_insurance_one_receipt_per_statement_guide",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="med_insurance_receipt_amount"),
        ]
        ordering = ("-created_at", "sysid")


class OperatorWebservice(OrganizationRecord):
    """The operator's TISS webservice (ADR 6): the address of each operation, the login and the password.

    The eligibility (#111) always has an address; the authorization request and its situation (#241)
    have theirs when the operator offers them.

    The password is ciphered (``AppSecretField``) and only the system job reads it; it never shows
    on a page, nor goes to a log, an event, an error or a URL. One per operator (database constraint).
    """

    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    eligibility_url = models.CharField(max_length=300)
    authorization_url = models.CharField(max_length=300, blank=True)
    authorization_status_url = models.CharField(max_length=300, blank=True)
    login = models.CharField(max_length=20)
    password = AppSecretField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    immutable_fields = ("operator_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "operator"),
                condition=Q(deleted_at__isnull=True),
                name="med_insurance_one_webservice_per_operator",
            ),
        ]
        ordering = ("created_at", "sysid")


class EligibilityCheck(OrganizationRecord):
    """One eligibility check of the card of an appointment at the operator (#111, ADR 6).

    Made by the system job the person's request enqueues (the reception reads the book, it does not
    write it); the ``sysid`` is the idempotency of the call and its ``sequencialTransacao``. Keeps
    only what the reception needs: the result, the card's validity and the codes of a denial or a
    refusal, never the operator's answer nor the beneficiary's name.
    """

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Consultando")
        ELIGIBLE = "eligible", gettext_lazy("Elegível")
        NOT_ELIGIBLE = "not_eligible", gettext_lazy("Não elegível")
        FAILED = "failed", gettext_lazy("Sem resposta")

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    coverage_id = models.UUIDField()
    card_number = models.CharField(max_length=20)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    # The codes of the denial or of the refusal (dm_tipoGlosa, tissFault) or the app's reason of a
    # failure (unavailable, host_not_declared, invalid_answer...), comma separated.
    reason = models.CharField(max_length=120, blank=True)
    card_valid_until = models.DateField(null=True, blank=True)
    requested_by = models.UUIDField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("book_id", "operator_id", "appointment_id", "patient_id", "coverage_id", "card_number")

    class Meta(OrganizationRecord.Meta):
        ordering = ("-created_at", "sysid")


class ClinicalIndication(SecuredRecord):
    """The clinical indication a professional sends with an authorization request (#241, ADR 11).

    Health data, apart from the book on purpose: private to its owner, the professional of the
    appointment, who wrote it. The reception and who bills never read it (not even the
    organization's administrator, ``admin_reads=False``); the system job reads it once, for the message.
    """

    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    text = models.CharField(max_length=500)
    immutable_fields = ("appointment_id", "patient_id", "text")

    class Meta(SecuredRecord.Meta):
        ordering = ("-created_at", "sysid")


class Authorization(OrganizationRecord):
    """The prior authorization of the procedure of an appointment at the operator (#241, ADR 11).

    Made by the system job the person's request enqueues, like the eligibility check. ``guide_number``
    is the ``numeroGuiaPrestador`` of the request, taken from the sequence of the guides: the guide
    of the visit is issued with it. ``asked_at`` is the last call asked of the operator (the request
    or its situation) and ``answered_at`` its last answer. ``indication`` only points at the
    professional's record: its text never comes here. One open authorization per appointment
    (database constraint); the denied, the cancelled and the failed stay as history.
    """

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Pedida")
        ANALYSIS = "analysis", gettext_lazy("Em análise")
        JUSTIFICATION = "justification", gettext_lazy("Aguarda justificativa")
        DOCUMENTS = "documents", gettext_lazy("Aguarda documentos")
        APPROVED = "approved", gettext_lazy("Autorizada")
        DENIED = "denied", gettext_lazy("Negada")
        CANCELLED = "cancelled", gettext_lazy("Cancelada")
        FAILED = "failed", gettext_lazy("Sem resposta")

    book = models.ForeignKey(InsuranceBook, on_delete=models.PROTECT, related_name="+")
    operator = models.ForeignKey(Operator, on_delete=models.PROTECT, related_name="+")
    # Follows the appointment moved to another schedule, which is a new one.
    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    coverage_id = models.UUIDField()
    card_number = models.CharField(max_length=20)
    guide_number = models.CharField(max_length=20)
    procedure_code = models.CharField(max_length=8)
    procedure_term = models.CharField(max_length=300)
    professional_name = models.CharField(max_length=200, blank=True)
    council_code = models.CharField(max_length=2)
    council_number = models.CharField(max_length=20)
    council_state = models.CharField(max_length=2)
    cbos = models.CharField(max_length=6)
    indication = models.ForeignKey(
        ClinicalIndication, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    # The codes of a denial or refusal, or the app's reason of a failure, as in ``EligibilityCheck``.
    reason = models.CharField(max_length=120, blank=True)
    operator_guide_number = models.CharField(max_length=20, blank=True)
    # ``senha`` of the TISS: the code of the approval the clinic uses in the guide, not a credential.
    authorization_code = models.CharField(max_length=20, blank=True)
    authorized_on = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    requested_by = models.UUIDField(null=True, blank=True)
    asked_at = models.DateTimeField()
    answered_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = (
        "book_id",
        "operator_id",
        "patient_id",
        "coverage_id",
        "card_number",
        "guide_number",
        "procedure_code",
        "indication_id",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment"),
                condition=Q(deleted_at__isnull=True)
                & Q(status__in=("queued", "analysis", "justification", "documents", "approved")),
                name="med_insurance_one_open_authorization",
            ),
        ]
        ordering = ("-created_at", "sysid")
