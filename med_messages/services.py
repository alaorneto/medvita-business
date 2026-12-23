"""Rules of the Messages app that need no actor: the kinds of message and the decision of each one.

The decision is Medvita Core's: ``PatientService.contact_for`` says, for the contact purpose, whether a
notice may reach the patient and by which channel. This module only turns its answer into the
situation of a message, so that the same rule holds when a message is queued and when it is sent.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy

# The consent purpose of Medvita Core for notices about the patient's own care (reminders,
# confirmations): the app has no purpose of its own for them (#87); marketing is #129's.
CONTACT_PURPOSE = "med_patients.contact"
# The app's own consent purpose for the campaigns (#129): marketing, separate from the notices above.
MARKETING_PURPOSE = "med_messages.marketing"
CAMPAIGN_KIND = "med_messages.campaign"
# The notices other apps ask Medvita Core for (#184): the text is theirs, the app only delivers it.
NOTICE_KIND = "med_messages.notice"

# The kinds of message of the app, by code, with the label of the patient's history.
KINDS = {
    "med_messages.reminder": gettext_lazy("Lembrete da consulta"),
    "med_messages.confirmation": gettext_lazy("Confirmação da consulta"),
    "med_messages.cancellation": gettext_lazy("Cancelamento da consulta"),
    "med_messages.waitlist_offer": gettext_lazy("Vaga liberada"),
    "med_messages.survey": gettext_lazy("Pesquisa de satisfação"),
    "med_messages.return": gettext_lazy("Aviso de retorno"),
    "med_messages.campaign": gettext_lazy("Campanha"),
    "med_messages.notice": gettext_lazy("Aviso da clínica"),
}

# Why a message does not go: the reasons of ``PatientContact`` (``CONTACT_REASONS`` of Medvita Core).
REASONS = {
    "anonymized": gettext_lazy("Paciente anonimizado"),
    "deceased": gettext_lazy("Paciente falecido"),
    "restricted": gettext_lazy("Tratamento restrito"),
    "no_consent": gettext_lazy("Sem consentimento de contato"),
    "guardian_required": gettext_lazy("Sem responsável legal"),
    "no_channel": gettext_lazy("Sem contato no canal preferido"),
    # The app's own reasons (#88).
    "channel_unavailable": gettext_lazy("Canal sem envio automático"),
    "not_connected": gettext_lazy("WhatsApp da clínica não conectado"),
    "quota_exceeded": gettext_lazy("Limite de mensagens do plano"),
    "rescheduled": gettext_lazy("Consulta remarcada"),
    "appointment_cancelled": gettext_lazy("Consulta cancelada"),
    "rule_inactive": gettext_lazy("Regra de lembrete desligada"),
    "link_unavailable": gettext_lazy("Sem endereço público para o link"),
    "too_late": gettext_lazy("A consulta começou antes do envio"),
    "offer_closed": gettext_lazy("O horário não está mais disponível"),
    "survey_off": gettext_lazy("Pesquisa desligada"),
    "campaign_cancelled": gettext_lazy("Campanha cancelada"),
    "notice_gone": gettext_lazy("Aviso sem texto"),
    "access_expired": gettext_lazy("Convite ou código vencido antes do envio"),
    # The errors of a send that made it fail for good (``backends.ERRORS``).
    "rate_limited": gettext_lazy("Limite de envio do provedor"),
    "invalid_recipient": gettext_lazy("Número ou e-mail recusado pelo provedor"),
    "template_rejected": gettext_lazy("Modelo recusado pelo WhatsApp"),
    "outside_window": gettext_lazy("Fora da janela de 24 horas"),
    "provider_error": gettext_lazy("Erro do provedor"),
    "network_error": gettext_lazy("Falha de rede"),
}

# The button that opens a list of options in a conversation (#127): at most 20 characters.
LIST_LABEL = gettext_lazy("Ver opções")

# The patient's answer by the link of the message (#89).
ANSWERS = {
    "confirmed": gettext_lazy("Confirmou pelo link"),
    "cancelled": gettext_lazy("Cancelou pelo link"),
    "rescheduled": gettext_lazy("Remarcou pelo link"),
    "accepted": gettext_lazy("Aceitou o horário pelo link"),
    "declined": gettext_lazy("Recusou o horário pelo link"),
    "answered": gettext_lazy("Respondeu a pesquisa"),
    "unsubscribed": gettext_lazy("Descadastrou-se das campanhas"),
}

CHANNELS = {
    "whatsapp": gettext_lazy("WhatsApp"),
    "email": gettext_lazy("E-mail"),
    "phone": gettext_lazy("Telefone"),
}


def decision(contact: Any) -> tuple[str, str, str]:
    """The ``(status, channel, reason)`` of a message from a ``PatientContact``: queued only when allowed."""
    from .models import Message

    if contact.allowed:
        return Message.Status.QUEUED, contact.channel, ""
    return Message.Status.BLOCKED, "", contact.reason or "no_consent"


def recheck(message: Any, contact: Any) -> bool:
    """Block a queued message the patient can no longer receive (a revoked consent); True when it changed.

    The send (#88) calls it again right before the provider: a consent revoked after the message was
    queued holds for it too.
    """
    from .models import Message

    if message.status != Message.Status.QUEUED:
        return False
    status, channel, reason = decision(contact)
    if status == Message.Status.QUEUED and channel == message.channel:
        return False
    if status == Message.Status.QUEUED:
        message.channel = channel
        message.save(update_fields={"channel"})
        return True
    message.status, message.reason = status, reason
    message.save(update_fields={"status", "reason"})
    return True


# ------------------------------------------------------------------------------------ templates (#88)

# The only placeholders a template may use: when, where and with whom. Never the patient, the kind of
# appointment, a procedure or a diagnosis (``docs/spec.md``).
PLACEHOLDERS = {
    "data": gettext_lazy("data da consulta"),
    "hora": gettext_lazy("hora da consulta"),
    "local": gettext_lazy("clínica e endereço, ou teleconsulta"),
    "profissional": gettext_lazy("nome do profissional"),
    "link": gettext_lazy("link para confirmar, remarcar ou cancelar"),
    "telefone": gettext_lazy("telefone da clínica"),
    "descadastro": gettext_lazy("link para não receber mais campanhas"),
    "aviso": gettext_lazy("texto do aviso que outro aplicativo pede"),
    # #191: the one-time code of a phone invitation to the portal, only in its own kind of message.
    "codigo": gettext_lazy("código de acesso ao portal"),
}
_FIELD = re.compile(r"\{([^{}]*)\}")

RETURN_KIND = "med_messages.return"
# The placeholders of an appointment, which a campaign has none of: it may only say how to leave it.
APPOINTMENT_FIELDS = frozenset({"data", "hora", "local", "profissional", "link", "telefone"})


def kind_error(kind: str, fields: tuple[str, ...]) -> str:
    """Why ``fields`` do not fit a template of ``kind``, as a code; "" when they do.

    A campaign (#129) has no appointment: only ``{descadastro}``, which it must have, since every
    marketing message says how to stop them. ``{descadastro}`` is a campaign's only; the return
    notice (#128) has no ``{link}``. The clinic's notice (#184) has only ``{aviso}``, the text another
    app asked for, and ``{aviso}`` is its only.
    """
    if kind == NOTICE_KIND:
        return "" if set(fields) == {"aviso"} else "notice_fields"
    if "codigo" in fields and APPOINTMENT_FIELDS.intersection(fields):
        return "code_fields"
    if "aviso" in fields:
        return "notice_outside"
    if kind == CAMPAIGN_KIND:
        if APPOINTMENT_FIELDS.intersection(fields):
            return "campaign_fields"
        return "" if "descadastro" in fields else "unsubscribe_missing"
    if "descadastro" in fields:
        return "unsubscribe_outside"
    if kind == RETURN_KIND and "link" in fields:
        return "return_link"
    return ""


# The template every center starts with, per kind, and the Meta template it goes as on WhatsApp.
DEFAULT_TEMPLATES = {
    "med_messages.reminder": (
        gettext_lazy("Lembrete padrão"),
        gettext_lazy(
            "Lembrete: você tem consulta em {data}, às {hora}, com {profissional}. Local: {local}. "
            "Para confirmar ou cancelar: {link}"
        ),
        "medvita_lembrete_consulta",
    ),
    "med_messages.waitlist_offer": (
        gettext_lazy("Vaga liberada padrão"),
        gettext_lazy(
            "Abriu um horário em {data}, às {hora}, com {profissional}. Local: {local}. "
            "Se quiser, responda pelo link; o primeiro que aceitar fica com o horário: {link}"
        ),
        "medvita_vaga_liberada",
    ),
    "med_messages.survey": (
        gettext_lazy("Pesquisa padrão"),
        gettext_lazy("Como foi sua consulta com {profissional} em {data}? Responda em um minuto: {link}"),
        "medvita_pesquisa_satisfacao",
    ),
    "med_messages.return": (
        gettext_lazy("Retorno padrão"),
        gettext_lazy(
            "{profissional} pediu que você volte para um retorno por volta de {data}. "
            "Para marcar, fale com a recepção: {telefone}. Local: {local}."
        ),
        "medvita_aviso_retorno",
    ),
    "med_messages.campaign": (
        gettext_lazy("Campanha padrão"),
        gettext_lazy(
            "Faz tempo que não nos vemos! Quando quiser marcar uma consulta, fale com a recepção. "
            "Para não receber mais mensagens como esta: {descadastro}"
        ),
        "medvita_campanha",
    ),
    NOTICE_KIND: (
        gettext_lazy("Aviso padrão"),
        gettext_lazy("Aviso da clínica: {aviso} Esta é uma mensagem automática."),
        "medvita_aviso_clinica",
    ),
}

# The longest notice a WhatsApp variable takes, after the spaces are joined: Meta takes up to 1024
# characters in a template's text, the template's own words included.
NOTICE_MAX = 900
_SPACES = re.compile(r"\s+")


def notice_variable(text: str) -> str:
    """The notice as one WhatsApp variable: Meta refuses a line break, a tab or a run of spaces in one.

    ``ValueError`` for a notice with no text or longer than ``NOTICE_MAX``.
    """
    joined = _SPACES.sub(" ", text).strip()
    if not joined:
        raise ValueError("empty")
    if len(joined) > NOTICE_MAX:
        raise ValueError("too_long")
    return joined


# ------------------------------------------------------------------------------------ campaigns (#129)

# The ready-made segments: only registry and schedule data, never a diagnosis or the record.
SEGMENTS = {
    "birthday_day": gettext_lazy("Aniversariantes do dia"),
    "birthday_month": gettext_lazy("Aniversariantes do mês"),
    "inactive": gettext_lazy("Inativos há N meses"),
}
INACTIVE_MONTHS = (1, 36)
# The e-mail's subject of a campaign when the clinic's name was not readable.
CAMPAIGN_SUBJECT = gettext_lazy("Mensagem da clínica")
# How long the unsubscribe link of a campaign message answers (the core's longest).
UNSUBSCRIBE_DAYS = 90


def months_before(day: date, months: int) -> date:
    """``day`` moved back ``months`` months; the 31st of a shorter month is its last day."""
    import calendar

    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def segment_query(segment: str, months: int | None, day: date) -> dict[str, Any]:
    """The arguments of Medvita Core's list for a segment, on ``day`` (the send's day on the clinic's clock).

    Birthdays go by ``PatientService.birthday_patients`` (``month``, ``day`` and ``year``: the 29th of
    February comes on the 28th of a common year); the inactive by ``SchedulingService.inactive_patients``
    (``since``: the last appointment attended before that day, none to come).
    """
    if segment == "birthday_day":
        return {"month": day.month, "day": day.day, "year": day.year}
    if segment == "birthday_month":
        return {"month": day.month, "year": day.year}
    if segment == "inactive":
        low, high = INACTIVE_MONTHS
        if months is None or not low <= months <= high:
            raise ValueError("months")
        return {"since": months_before(day, months)}
    raise ValueError("segment")


# How many hours after the appointment a survey may go (#91), and how long its link answers.
SURVEY_HOURS = (1, 72)
SURVEY_DAYS = 7


def nps(scores: Any) -> dict[str, int]:
    """The Net Promoter Score of 0-10 scores: promoters 9-10, passives 7-8, detractors 0-6.

    ``score`` is the percentage of promoters minus that of detractors, rounded half away from
    zero (-100 to 100); with no answer it is 0 and ``answers`` says so.
    """
    values = [int(value) for value in scores]
    promoters = sum(1 for value in values if value >= 9)
    detractors = sum(1 for value in values if value <= 6)
    total = len(values)
    if not total:
        return {"answers": 0, "promoters": 0, "passives": 0, "detractors": 0, "score": 0}
    raw = 100 * (promoters - detractors) / total
    score = int(raw + 0.5) if raw >= 0 else -int(-raw + 0.5)
    return {
        "answers": total,
        "promoters": promoters,
        "passives": total - promoters - detractors,
        "detractors": detractors,
        "score": score,
    }


# How many hours before the start a reminder may go: from one hour to a week.
# The month's usage (#92). The WhatsApp category of each kind: every notice of the app is utility, tied
# to the patient's appointment (ADR 1); the campaigns (#129) are marketing.
CATEGORIES = {"utility": gettext_lazy("Utilidade"), "marketing": gettext_lazy("Marketing")}
KIND_CATEGORY: dict[str, str] = {CAMPAIGN_KIND: "marketing"}

# Meta's price per delivered template in Brazil, in reais, by the day it holds from (ADR 1, "Preço").
# A new table is a new line with its date; the months before it keep their own price. The volume tier
# (from 250 thousand a month) is left out: the estimate is the list price.
WHATSAPP_PRICES: tuple[tuple[date, dict[str, Decimal]], ...] = (
    (date(2026, 10, 1), {"utility": Decimal("0.035"), "marketing": Decimal("0.3217")}),
)


def category_of(kind: str) -> str:
    return KIND_CATEGORY.get(kind, "utility")


def whatsapp_price(category: str, day: date) -> Decimal | None:
    """Meta's price of one delivered template of ``category`` on ``day``; None before the first table."""
    price = None
    for since, prices in WHATSAPP_PRICES:
        if since <= day:
            price = prices.get(category)
    return price


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


REMINDER_HOURS = (1, 168)
# A send tries again after a transient error, up to these attempts, then fails for good.
MAX_ATTEMPTS = 5
RETRY_MINUTES = (5, 15, 60, 180)
# Errors of a send worth trying again; any other is final (``backends.ERRORS``).
TRANSIENT_ERRORS = frozenset({"rate_limited", "provider_error", "network_error"})


def template_fields(body: str) -> tuple[str, ...]:
    """The placeholders of ``body``, in order, repeated ones once; ``ValueError`` names what is not allowed."""
    if not isinstance(body, str) or not body.strip():
        raise ValueError("empty")
    found = _FIELD.findall(body)
    outside = _FIELD.sub("", body)
    if "{" in outside or "}" in outside:
        raise ValueError("unbalanced")
    unknown = sorted({name for name in found if name not in PLACEHOLDERS})
    if unknown:
        raise ValueError(",".join(unknown))
    return tuple(dict.fromkeys(found))


def notice_values(notice: Any) -> dict[str, str]:
    """The placeholder values of an appointment, in the clinic's time zone; never the kind of appointment."""
    from zoneinfo import ZoneInfo

    local = notice.starts_at.astimezone(ZoneInfo(notice.timezone or "America/Sao_Paulo"))
    if notice.modality == "telehealth":
        place = str(gettext_lazy("Teleconsulta"))
    else:
        city = "/".join(part for part in (notice.clinic_city, notice.clinic_state) if part)
        place = ", ".join(part for part in (notice.clinic_name, notice.clinic_address, city) if part)
    return {
        "data": local.strftime("%d/%m/%Y"),
        "hora": local.strftime("%H:%M"),
        "local": place,
        "profissional": notice.professional_name,
        "telefone": notice.clinic_phone,
    }


def render(body: str, values: dict[str, str]) -> tuple[str, tuple[str, ...]]:
    """The text of ``body`` filled in and the values of its placeholders, in order (the WhatsApp variables)."""
    fields = template_fields(body)
    text = _FIELD.sub(lambda match: values[match.group(1)], body)
    return text, tuple(values[name] for name in fields)


def send_time(starts_at: datetime, hours_before: int) -> datetime:
    return starts_at - timedelta(hours=hours_before)


def retry_delay(attempts: int) -> timedelta:
    """How long until the next try after ``attempts`` failed ones."""
    return timedelta(minutes=RETRY_MINUTES[min(attempts, len(RETRY_MINUTES)) - 1])
