"""The public page of a request (#173): the patient answers the form, one section at a time, without an account.

The core checks the link (``/l/<org>/<token>/``: unknown, expired, used, revoked or of another
organization is its neutral page), throttles it, audits it and calls ``answer`` in
``system_context`` of the organization; a POST that is not refused (status below 400) spends one
of the link's uses. The handler never sees the request, a session or a member.

Every POST carries the birth date the patient typed first (in the body, never in the address) and
checks it again: five wrong dates block the request and (by a job) revoke its link. The core rolls back any
page answered with a 4xx, so a wrong date and the block answer 200 (and spend a use: with five
attempts a link, the hundred uses are never the limit); a step with errors answers 400 and saves
nothing, as it should. The patient's answers wait in the request's draft until the last step sends
them: then they are sealed, the link's revocation is queued and ``med_intake.form_answered`` goes out with the
request, the appointment and the patient's ids only.

Before the birth date the page shows only the clinic's name and how to talk to it; after it, the
appointment's date and the form (#229). It never shows the patient's name, a document or anything of
the registration.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from . import answering, requesting
from . import definition as spec
from .models import IntakeAnswer, IntakeRequest

TEMPLATE = "med_intake/public_answer.html"
EVENT = "med_intake.form_answered"
GONE = gettext_lazy("Este link não pode ser usado. Fale com a clínica.")
LATE = gettext_lazy(
    "A consulta já começou. Se faltou contar alguma coisa, diga durante o atendimento ou fale com a clínica."
)
BLOCKED = gettext_lazy(
    "A data de nascimento não conferiu cinco vezes e este link foi bloqueado. Fale com a clínica para receber um novo."
)
# Choices up to this many are buttons; more are a list to pick from.
RADIO_LIMIT = 5


def _page(context: dict[str, Any], status: int = 200) -> PublicLinkPage:
    return PublicLinkPage(TEMPLATE, context, status=status)


def _closed(text: Any, status: int, base: dict[str, Any] | None = None) -> PublicLinkPage:
    return _page({**(base or {}), "closed": text}, status=status)


def _notice(row: IntakeRequest) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
    except NotFound:
        return None


def clinics_of(notice: Any) -> tuple[Any, ...]:
    """The clinic at the foot of the page: the practice of the appointment when there are several, or all of them."""
    from applications.med_scheduling.service_api import SchedulingService

    found = SchedulingService().clinic_contacts(actor=None)
    if notice is None or len(found) < 2:
        return found
    wanted = tuple(" ".join(text.split()) for text in (notice.clinic_name, notice.clinic_address, notice.clinic_phone))
    return tuple(item for item in found if (item.name, item.address, item.phone) == wanted)[:1] or found


def _contact(notice: Any) -> dict[str, Any]:
    """The clinic as the page shows it, from the agenda: its name at the top and how to talk to it at the foot."""
    return {"clinic": notice.clinic_name, "clinics": clinics_of(notice)}


def _when(notice: Any) -> dict[str, str]:
    try:
        zone = ZoneInfo(notice.timezone)
    except (ValueError, KeyError):
        zone = timezone.get_current_timezone()
    local = notice.starts_at.astimezone(zone)
    return {"date": local.strftime("%d/%m/%Y"), "time": local.strftime("%H:%M")}


# ----------------------------------------------------------------------------- the fields


def _choice_rule(target: dict[str, Any], value: str) -> str:
    """The ``data-show-when`` of a question that waits for ``value`` of ``target`` on the same page."""
    if target["type"] == "single_choice" and value in target["choices"]:
        return f"{target['key']}={target['choices'].index(value)}"
    if target["type"] == "multiple_choice" and value in target["choices"]:
        return f"{target['key']}__{target['choices'].index(value)}=on"
    return f"{target['key']}={value}"


def _draft_fields(question: dict[str, Any], value: Any) -> dict[str, str]:
    """The page's fields of ``question`` filled from a saved answer."""
    key, kind = question["key"], question["type"]
    if value in (None, "", []):
        return {}
    if kind == "single_choice":
        return {key: str(question["choices"].index(value))} if value in question["choices"] else {}
    if kind == "multiple_choice":
        return {f"{key}__{question['choices'].index(item)}": "on" for item in value if item in question["choices"]}
    if kind in answering.LIST_COLUMNS:
        fields = {}
        for number, row in enumerate(value, start=1):
            for column, text in row.items():
                fields[f"{key}__{number}__{column}"] = text
        return fields
    if kind == "date":
        found = answering.parse_date(value)
        return {key: found.strftime("%d/%m/%Y") if found else str(value)}
    if kind == "number":
        return {key: str(value).replace(".", ",")}
    return {key: str(value)}


COLUMN_LABELS = {
    "substance": gettext_lazy("Substância"),
    "reaction": gettext_lazy("Reação"),
    "name": gettext_lazy("Medicamento"),
    "dose": gettext_lazy("Dose"),
    "frequency": gettext_lazy("De quanto em quanto tempo"),
}


def _question_view(
    question: dict[str, Any], fields: dict[str, str], errors: list[str], by_key: dict[str, dict[str, Any]], rule: str
) -> dict[str, Any]:
    key, kind = question["key"], question["type"]
    view: dict[str, Any] = {
        "key": key,
        "type": kind,
        "label": question["label"],
        "help": question["help"],
        "required": question["required"],
        "unit": question["unit"],
        "value": fields.get(key, ""),
        "errors": errors,
        "show_when": rule,
        "when": "",
    }
    if rule:
        target = by_key[question["condition"]["question"]]
        view["when"] = gettext("Responda se, em “%(question)s”, a resposta for “%(answer)s”.") % {
            "question": target["label"],
            "answer": spec.value_label(target, question["condition"]["value"]),
        }
    if kind == "yes_no":
        view["options"] = [(code, str(label), fields.get(key) == code) for code, label in spec.YES_NO.items()]
    elif kind == "single_choice":
        view["options"] = [
            (str(index), choice, fields.get(key) == str(index)) for index, choice in enumerate(question["choices"])
        ]
        view["as_list"] = len(question["choices"]) > RADIO_LIMIT
    elif kind == "multiple_choice":
        view["options"] = [
            (f"{key}__{index}", choice, bool(fields.get(f"{key}__{index}")))
            for index, choice in enumerate(question["choices"])
        ]
    elif kind == "scale":
        view["options"] = [(str(number), str(number), fields.get(key) == str(number)) for number in range(11)]
    elif kind in answering.LIST_COLUMNS:
        columns = answering.LIST_COLUMNS[kind]
        view["columns"] = [str(COLUMN_LABELS[column]) for column in columns]
        view["rows"] = [
            {
                "number": number,
                "cells": [
                    (
                        f"{key}__{number}__{column}",
                        str(COLUMN_LABELS[column]),
                        fields.get(f"{key}__{number}__{column}", ""),
                    )
                    for column in columns
                ],
            }
            for number in range(1, spec.LIST_ROWS + 1)
        ]
    return view


def _section_view(
    definition: dict[str, Any],
    section: dict[str, Any],
    earlier: dict[str, Any],
    fields: dict[str, str],
    errors: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """The questions of ``section`` the page shows: a condition on another section is already decided."""
    here = {question["key"] for question in section["questions"]}
    by_key = {question["key"]: question for _, question in spec.questions(definition)}
    views = []
    for question in section["questions"]:
        condition = question.get("condition")
        rule = ""
        if condition and condition["question"] in here:
            rule = _choice_rule(by_key[condition["question"]], condition["value"])
        elif not answering.shown(question, earlier):
            continue
        views.append(_question_view(question, fields, errors.get(question["key"], []), by_key, rule))
    return views


def _keys(section: dict[str, Any]) -> set[str]:
    return {question["key"] for question in section["questions"]}


def _without(answers: dict[str, Any], section: dict[str, Any]) -> dict[str, Any]:
    keys = _keys(section)
    return {key: value for key, value in answers.items() if key not in keys}


def _fields_of(definition: dict[str, Any], section: dict[str, Any], answers: dict[str, Any]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for question in section["questions"]:
        fields.update(_draft_fields(question, answers.get(question["key"])))
    return fields


def _summary(definition: dict[str, Any], answers: dict[str, Any]) -> list[dict[str, Any]]:
    """The review before sending: each section that shows, with its answers as text."""
    result = []
    for section in answering.visible_sections(definition, answers):
        rows = []
        for question in section["questions"]:
            if not answering.shown(question, answers):
                continue
            rows.append((question["label"], answer_text(question, answers.get(question["key"]))))
        result.append({"key": section["key"], "title": section["title"], "rows": rows})
    return result


def answer_text(question: dict[str, Any], value: Any) -> str:
    if value in (None, "", []):
        return gettext("Não respondida")
    kind = question["type"]
    if kind == "yes_no":
        return str(spec.YES_NO.get(value, value))
    if kind == "multiple_choice":
        return "; ".join(value)
    if kind == "date":
        found = answering.parse_date(value)
        return found.strftime("%d/%m/%Y") if found else str(value)
    if kind == "number":
        number = str(value).replace(".", ",")
        return f"{number} {question['unit']}".strip()
    if kind in answering.LIST_COLUMNS:
        # In the columns' order: the database keeps a row's keys in an order of its own.
        columns = answering.LIST_COLUMNS[kind]
        return "; ".join(" — ".join(row.get(column) for column in columns if row.get(column)) for row in value)
    return str(value)


# ----------------------------------------------------------------------------- the handler


def answer(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the birth date. POST: the birth date again, then each section, the review and the sending."""
    rows = IntakeRequest.objects.filter(pk=visit.record_id, link_id=visit.link_id).select_related("version")
    if visit.method == "POST":
        rows = rows.select_for_update()
    row = rows.first()
    if row is None or row.status != IntakeRequest.Status.PENDING:
        return _closed(GONE, 404, {"clinics": clinics_of(None)})
    notice = _notice(row)
    if notice is None or notice.status not in requesting.SENDABLE:
        return _closed(GONE, 404, {"clinics": clinics_of(None)})
    base: dict[str, Any] = _contact(notice)
    if row.deadline <= timezone.now():
        return _closed(LATE, 410, {**base, "late": True})
    if visit.method != "POST":
        return _page({**base, "step": "birth"})
    typed = visit.form.get("birth_date", "")
    if not requesting.birth_matches(row, answering.parse_date(typed)):
        return _wrong_date(row, {**base, "typed": typed.strip()[:10]})
    return _verified(visit.form, row, {**base, **_when(notice), "birth_date": typed.strip()})


def answer_in_portal(
    row: IntakeRequest, *, when: dict[str, Any], post: bool, form: Mapping[str, str]
) -> PublicLinkPage:
    """The same steps in the patient portal (#47): the portal's link already identifies the patient.

    The caller (``portal.answer``) checked that the request is pending, of a patient the person
    acts for, before its deadline and of an appointment still to happen, and locked it for a POST.
    No birth date is asked. Sending is not a step here: ``IntakeService.submit_in_portal`` seals,
    and ``portal_sent`` draws what follows.
    """
    base: dict[str, Any] = {**when, "portal": True}
    return _verified(form if post else {}, row, base)


def portal_sent(row: IntakeRequest | None, *, when: dict[str, Any], missing: str) -> PublicLinkPage:
    """After sending in the portal: "Respostas enviadas", or the section with a required answer missing."""
    base: dict[str, Any] = {**when, "portal": True}
    if row is None or not missing:
        return _page({**base, "step": "done"})
    definition = spec.normalized(row.version.definition)
    draft = answering.answered(definition, row.draft or {})
    section = next(item for item in definition["sections"] if item["key"] == missing)
    text = gettext("Faltam respostas obrigatórias nesta parte.")
    return _show(definition, section, draft, base, message=text, status=400)


def _wrong_date(row: IntakeRequest, base: dict[str, Any]) -> PublicLinkPage:
    row.failed_attempts += 1
    if row.failed_attempts >= requesting.MAX_ATTEMPTS:
        row.status = IntakeRequest.Status.BLOCKED
        requesting.revoke_later(row)
        row.save()
        return _closed(BLOCKED, 200, base)
    row.save()
    left = requesting.MAX_ATTEMPTS - row.failed_attempts
    error = gettext("A data não confere com o cadastro da clínica. Restam %(left)s tentativas.") % {"left": left}
    return _page({**base, "step": "birth", "error": error})


def _verified(form: Mapping[str, str], row: IntakeRequest, base: dict[str, Any]) -> PublicLinkPage:
    definition = spec.normalized(row.version.definition)
    draft = answering.answered(definition, row.draft or {})
    sections = {section["key"]: section for section in definition["sections"]}
    step = form.get("step", "")
    if step == "section" and form.get("section") in sections:
        return _section_post(form, row, definition, draft, sections[form["section"]], base)
    if step == "goto" and form.get("section") in sections:
        return _show(definition, sections[form["section"]], draft, base)
    if step == "submit" and not base.get("portal"):
        return _submit(row, definition, draft, base)
    first = answering.visible_sections(definition, draft)
    if not first:
        return _review(definition, draft, base)
    return _show(definition, first[0], draft, base)


def _steps(definition: dict[str, Any], answers: dict[str, Any], section: dict[str, Any] | None) -> list[dict]:
    """The parts of the form and the review, which is the last one; without ``section``, at the review."""
    parts = [(item["key"], item["title"]) for item in answering.visible_sections(definition, answers)]
    if section is not None and section["key"] not in [key for key, _ in parts]:
        parts.append((section["key"], section["title"]))
    parts.append(("", gettext("Revisão")))
    current = [key for key, _ in parts].index(section["key"] if section is not None else "") + 1
    return [
        {"number": number, "label": title, "current": number == current, "done": number < current}
        for number, (_, title) in enumerate(parts, start=1)
    ]


def _show(
    definition: dict[str, Any],
    section: dict[str, Any],
    answers: dict[str, Any],
    base: dict[str, Any],
    *,
    fields: dict[str, str] | None = None,
    errors: dict[str, list[str]] | None = None,
    message: str = "",
    status: int = 200,
) -> PublicLinkPage:
    earlier = _without(answers, section)
    steps = _steps(definition, answers, section)
    context = {
        **base,
        "step": "section",
        "section": {"key": section["key"], "title": section["title"]},
        "questions": _section_view(
            definition,
            section,
            earlier,
            fields if fields is not None else _fields_of(definition, section, answers),
            errors or {},
        ),
        "steps": steps,
        "first": steps[0]["current"],
        "error": message or (gettext("Confira as respostas marcadas abaixo.") if errors else ""),
    }
    return _page(context, status=status)


def _neighbour(definition: dict[str, Any], section: dict[str, Any], answers: dict[str, Any], offset: int) -> Any:
    visible = answering.visible_sections(definition, answers)
    keys = [item["key"] for item in visible]
    if section["key"] not in keys:
        return visible[0] if visible and offset < 0 else None
    index = keys.index(section["key"]) + offset
    return visible[index] if 0 <= index < len(visible) else None


def _section_post(
    form: Mapping[str, str],
    row: IntakeRequest,
    definition: dict[str, Any],
    draft: dict[str, Any],
    section: dict[str, Any],
    base: dict[str, Any],
) -> PublicLinkPage:
    earlier = _without(draft, section)
    going_back = form.get("go") == "back"
    # Back keeps what is right on the page; a blank required answer is asked for on the way forward.
    values, errors = answering.read_section(section, form, earlier, require=not going_back)
    if going_back:
        if not errors:
            draft = answering.answered(definition, {**earlier, **values})
            row.draft = draft
            row.save()
        previous = _neighbour(definition, section, draft, -1)
        return _show(definition, previous or section, draft, base)
    if errors:
        fields = {name: value for name, value in form.items() if name not in ("birth_date", "step", "section")}
        return _show(definition, section, draft, base, fields=fields, errors=errors, status=400)
    draft = answering.answered(definition, {**earlier, **values})
    row.draft = draft
    row.save()
    following = _neighbour(definition, section, draft, 1)
    if following is None:
        return _review(definition, draft, base)
    return _show(definition, following, draft, base)


def _review(definition: dict[str, Any], answers: dict[str, Any], base: dict[str, Any]) -> PublicLinkPage:
    return _page(
        {
            **base,
            "step": "review",
            "summary": _summary(definition, answers),
            "steps": _steps(definition, answers, None),
        }
    )


def _submit(
    row: IntakeRequest, definition: dict[str, Any], draft: dict[str, Any], base: dict[str, Any]
) -> PublicLinkPage:
    gap = seal_answers(row, definition, draft)
    if gap is not None:
        text = gettext("Faltam respostas obrigatórias nesta parte.")
        return _show(definition, gap, draft, base, message=text, status=400)
    return _page({**base, "step": "done"})


def seal_answers(
    row: IntakeRequest, definition: dict[str, Any], draft: dict[str, Any], *, actor: Any = None
) -> dict[str, Any] | None:
    """Seal the answers and close the request; the first section with a required answer missing, or ``None``.

    By the public page (``actor=None``, in ``system_context``) the link's revocation goes to a job;
    in the portal (#47) the consumer of ``med_intake.form_answered`` revokes it, because the portal
    does not queue jobs. ``med_intake.form_answered`` names the actor: none by the link, the person
    in the portal.
    """
    from skeleton.common.sealing import digest
    from skeleton.service_api.events import EventService

    gap = answering.missing(definition, draft)
    if gap is not None:
        return next(item for item in definition["sections"] if item["key"] == gap)
    now = timezone.now()
    answers = answering.answered(definition, draft)
    sealed = IntakeAnswer(organization_id=row.organization_id, request=row, answers=answers)
    payload = {"request": str(row.pk), "version": str(row.version_id), "answers": answers}
    # No member answers: the seal names the patient, the person who sent the answers.
    sealed.apply_seal(actor_id=row.patient_id, digest=digest(payload), at=now)
    sealed.save()
    row.registry_pending = any(
        q["destination"].startswith(("patient.", "coverage.")) and answers.get(q["key"])
        for _, q in spec.questions(definition)
    )
    if actor is None:
        requesting.revoke_later(row)
    row.status, row.answered_at, row.draft = IntakeRequest.Status.ANSWERED, now, {}
    row.save()
    EventService().publish(
        actor=actor,
        event_type=EVENT,
        record_id=row.pk,
        data=(("appointment", str(row.appointment_id)), ("patient", str(row.patient_id))),
    )
    return None


__all__ = ["answer", "answer_in_portal", "portal_sent", "seal_answers"]
