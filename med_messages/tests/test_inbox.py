"""The patients' conversations (#125, #126): the receipt by the webhook, the inbox and the answers.

The receipt runs as the webhook's job does (``deliveries.handle_whatsapp`` in ``system_context``);
the answers go by the send job to the WhatsApp double of ``scenario``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, NotFound

from .. import deliveries, inbox
from ..backends import SessionMessage
from ..backends.whatsapp import parse_messages, session_payload
from ..models import ConversationMessage
from ..service_api import InboxService, MessagesService
from . import scenario
from .test_deliveries import NUMBER, connect, payload, post, status

ready = scenario.ready
whatsapp = scenario.whatsapp
WA_PATIENT = "5561999990000"  # scenario.PHONE as WhatsApp sends it
WA_STRANGER = "5511912345678"


def received(*items, number=NUMBER, names=()):
    body = payload(number=number)
    value = body["entry"][0]["changes"][0]["value"]
    value.pop("statuses")
    value["contacts"] = [{"profile": {"name": name}, "wa_id": phone} for phone, name in names]
    value["messages"] = list(items)
    return body


def text(provider_id, phone, words, at=None):
    at = at or timezone.now()
    return {
        "from": phone,
        "id": provider_id,
        "timestamp": str(int(at.timestamp())),
        "type": "text",
        "text": {"body": words},
    }


def choice(provider_id, phone, key, title="Opção", at=None):
    at = at or timezone.now()
    return {
        "from": phone,
        "id": provider_id,
        "timestamp": str(int(at.timestamp())),
        "type": "interactive",
        "interactive": {"type": "button_reply", "button_reply": {"id": key, "title": title}},
    }


def setup_inbox(ready):
    groups = ready.side.groups
    with ready.clinic.as_user(ready.side.admin) as admin:
        return InboxService().setup(
            actor=admin, writer_group_ids=(groups["reception"], groups["clinic_admins"]), idempotency_key="inbox"
        )


def deliver(ready, body):
    with ready.clinic.as_system():
        return deliveries.handle_whatsapp(body, phone_number_id=NUMBER)


def conversations(ready, user=None, **filters):
    with ready.clinic.as_user(user or ready.side.reception) as actor:
        return InboxService().conversations(actor=actor, **filters)


def thread(ready, conversation_id):
    with ready.clinic.as_user(ready.side.reception) as actor:
        return InboxService().thread(actor=actor, conversation_id=conversation_id)


@pytest.fixture
def box(ready):
    """The inbox, with the clinic's number at Meta (the verifier and the backend read it)."""
    setup_inbox(ready)
    with ready.clinic.as_user(ready.side.admin) as admin:
        center = MessagesService().center(actor=admin)
        MessagesService().connect_whatsapp(
            actor=admin, phone_number_id=NUMBER, business_account_id="987654321", expected_revision=center.revision
        )
    return ready


def test_reading_the_patients_messages():
    at = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    stamp = str(int(at.timestamp()))
    found = parse_messages(
        received(
            text("wamid.a", "+55 61 99999-0000", "Bom dia, quero marcar"),
            choice("wamid.b", WA_PATIENT, "a:book", "Marcar consulta"),
            {
                "from": WA_PATIENT,
                "id": "wamid.c",
                "timestamp": stamp,
                "type": "image",
                "image": {"id": "1", "caption": "o exame"},
            },
            {
                "from": WA_PATIENT,
                "id": "wamid.d",
                "timestamp": stamp,
                "type": "button",
                "button": {"payload": "ok", "text": "Confirmo"},
            },
            {"from": WA_PATIENT, "id": "wamid.e", "timestamp": stamp, "type": "reaction", "reaction": {"emoji": "👍"}},
            {"from": WA_PATIENT, "id": "wamid.f", "timestamp": "nope", "type": "text", "text": {"body": "x"}},
            {"from": WA_PATIENT, "id": "wamid.g", "timestamp": stamp, "type": "order"},
            names=((WA_PATIENT, "Cida"),),
        )
    )
    assert [(item.provider_id, item.kind, item.text, item.media_type, item.choice) for item in found] == [
        ("wamid.a", "text", "Bom dia, quero marcar", "", ""),
        ("wamid.b", "choice", "Marcar consulta", "", "a:book"),
        ("wamid.c", "media", "o exame", "image", ""),
        ("wamid.d", "choice", "Confirmo", "", "ok"),
        ("wamid.g", "media", "", "other", ""),
    ]
    assert found[0].phone == "5561999990000" and found[1].name == "Cida"
    assert parse_messages({"object": "page"}) == ()


def test_the_free_message_payload():
    plain = session_payload(SessionMessage(message_id=None, to="5561999990000", text="Olá"))
    assert plain["type"] == "text" and plain["text"]["body"] == "Olá" and plain["to"] == "5561999990000"
    buttons = session_payload(
        SessionMessage(None, "5561999990000", "Escolha", buttons=(("a:book", "Marcar consulta"),))
    )
    assert buttons["interactive"]["action"]["buttons"][0]["reply"] == {"id": "a:book", "title": "Marcar consulta"}
    rows = session_payload(
        SessionMessage(
            None, "5561999990000", "Horários", rows=(("o:0", "seg 12/01 09:00", ""),), list_label="Ver opções"
        )
    )
    assert rows["interactive"]["action"]["sections"][0]["rows"] == [{"id": "o:0", "title": "seg 12/01 09:00"}]


def test_a_message_goes_to_the_patient_of_the_number_once(box, whatsapp):
    """Acceptance (#125): the patient matched by the phone; an unknown number stays without a patient."""
    patient = box.patient()
    body = received(
        text("wamid.1", WA_PATIENT, "Oi, posso remarcar?"),
        text("wamid.2", WA_STRANGER, "Vocês atendem convênio?"),
        names=((WA_PATIENT, "Cida"), (WA_STRANGER, "Fulano")),
    )
    assert deliver(box, body) == 2
    assert deliver(box, body) == 0  # Meta's retry: nothing new.
    found = {item.phone: item for item in conversations(box)}
    assert found[WA_PATIENT].patient_id == patient.sysid and found[WA_PATIENT].contact_name == "Cida"
    assert found[WA_STRANGER].patient_id is None and found[WA_STRANGER].unread == 1
    assert found[WA_PATIENT].window_open and not found[WA_PATIENT].handed_off
    (message,) = thread(box, found[WA_PATIENT].sysid)
    assert (message.direction, message.kind, message.text, message.status) == (
        "in",
        "text",
        "Oi, posso remarcar?",
        "received",
    )
    assert whatsapp.sessions == []  # No assistant in this inbox.


def test_only_the_reception_and_the_administration_read_the_inbox(box, whatsapp):
    deliver(box, received(text("wamid.1", WA_STRANGER, "Olá")))
    (item,) = conversations(box)
    assert [row.sysid for row in conversations(box, box.side.admin)] == [item.sysid]
    for user in (box.side.doctor, box.side.finance):
        with box.clinic.as_user(user) as actor:
            with pytest.raises(NotFound):
                InboxService().conversations(actor=actor)
            with pytest.raises(NotFound):
                InboxService().thread(actor=actor, conversation_id=item.sysid)
    with box.clinic.as_user(box.clinic.b.reception, box.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InboxService().conversation(actor=actor, conversation_id=item.sysid)
    doctor = Client()
    doctor.force_login(box.side.doctor)
    assert doctor.get(reverse("med_messages:inbox", args=(box.clinic.org_a.pk,))).status_code == 404


def test_the_webhook_puts_the_message_in_the_inbox(box, whatsapp, settings):
    """Integration (#125): a signed call of Meta with the patient's message, once."""
    connect(box, settings)
    body = received(text("wamid.hook", WA_STRANGER, "Bom dia"))
    assert post(box, body).status_code == 200
    assert post(box, body).json().get("duplicate") is True
    box.at(timezone.now() + timedelta(seconds=5))
    (item,) = conversations(box)
    assert item.phone == WA_STRANGER and len(thread(box, item.sysid)) == 1


def test_an_answer_goes_inside_the_window_and_follows_meta(box, whatsapp):
    """Acceptance (#126): a free answer in the window, its delivery; outside it only the approved template."""
    deliver(box, received(text("wamid.1", WA_PATIENT, "Oi")))
    (item,) = conversations(box)
    with box.clinic.as_user(box.side.reception) as actor:
        answer = InboxService().reply(
            actor=actor, conversation_id=item.sysid, text="Bom dia! Como ajudo?", idempotency_key="r1"
        )
        again = InboxService().reply(
            actor=actor, conversation_id=item.sysid, text="Bom dia! Como ajudo?", idempotency_key="r1"
        )
    assert answer.sysid == again.sysid and answer.status == "queued"
    box.at(timezone.now() + timedelta(seconds=5))
    (sent,) = whatsapp.sessions
    assert (sent.to, sent.text, sent.buttons, sent.rows) == (WA_PATIENT, "Bom dia! Como ajudo?", (), ())
    deliver(box, payload(status("wamid.session.1", "delivered", timezone.now())))
    states = [(row.direction, row.status, row.author_id) for row in thread(box, item.sysid)]
    assert states == [("in", "received", None), ("out", "delivered", box.side.reception.pk)]
    with box.clinic.as_user(box.side.reception) as actor:
        taken = InboxService().conversation(actor=actor, conversation_id=item.sysid)
    assert taken.assignee_id == box.side.reception.pk  # Who answers takes the conversation.

    later = timezone.now() + timedelta(hours=25)
    with box.clinic.as_user(box.side.reception) as actor, _clock(later):
        with pytest.raises(Conflict) as outside:
            InboxService().reply(actor=actor, conversation_id=item.sysid, text="Ainda aí?", idempotency_key="r2")
        assert outside.value.code == "outside_window"
        with pytest.raises(Conflict) as no_template:
            InboxService().reopen(actor=actor, conversation_id=item.sysid, idempotency_key="t1")
        assert no_template.value.code == "no_template"
    with box.clinic.as_user(box.side.admin) as admin:
        current = InboxService().inbox(actor=admin)
        InboxService().configure(
            actor=admin, booking_assistant=False, reopen_template="retomar_conversa", expected_revision=current.revision
        )
    with box.clinic.as_user(box.side.reception) as actor, _clock(later):
        InboxService().reopen(actor=actor, conversation_id=item.sysid, idempotency_key="t1")
    box.at(later + timedelta(seconds=5))
    (template,) = whatsapp.sent
    assert (template.template, template.variables, template.to) == ("retomar_conversa", (), WA_PATIENT)
    with box.clinic.as_user(box.side.reception) as actor:
        with pytest.raises(Forbidden):
            InboxService().configure(
                actor=actor, booking_assistant=True, reopen_template="", expected_revision=current.revision + 1
            )


def _clock(moment):
    from unittest import mock

    return mock.patch("django.utils.timezone.now", return_value=moment)


def test_a_conversation_is_taken_resolved_and_opened_again_by_the_patient(box, whatsapp):
    deliver(box, received(text("wamid.1", WA_STRANGER, "Olá")))
    (item,) = conversations(box)
    service = InboxService()
    with box.clinic.as_user(box.side.reception) as actor:
        item = service.take(actor=actor, conversation_id=item.sysid, expected_revision=item.revision)
        assert [row.sysid for row in service.conversations(actor=actor, mine=True)] == [item.sysid]
        with pytest.raises(Conflict):
            service.release(actor=actor, conversation_id=item.sysid, expected_revision=item.revision - 1)
        item = service.set_status(
            actor=actor, conversation_id=item.sysid, status="resolved", expected_revision=item.revision
        )
        assert item.assignee_id is None and service.conversations(actor=actor) == ()
    deliver(box, received(text("wamid.2", WA_STRANGER, "Mais uma dúvida")))
    (again,) = conversations(box)
    assert again.sysid == item.sysid and again.status == "open" and again.unread == 1


def test_the_ready_answers(box):
    with box.clinic.as_user(box.side.reception) as actor:
        made = InboxService().add_quick_reply(actor=actor, title="Endereço", text="Rua A, 10.", idempotency_key="q1")
        with pytest.raises(Conflict) as twice:
            InboxService().add_quick_reply(actor=actor, title="Endereço", text="Outro.", idempotency_key="q2")
        assert twice.value.code == "duplicate_title"
        InboxService().set_quick_reply(
            actor=actor, reply_id=made.sysid, is_active=False, expected_revision=made.revision
        )
        assert InboxService().quick_replies(actor=actor) == ()
        assert [row.title for row in InboxService().quick_replies(actor=actor, active_only=False)] == ["Endereço"]


def test_the_text_is_wiped_past_the_retention(box, whatsapp):
    old = timezone.now() - timedelta(days=731)
    deliver(box, received(text("wamid.old", WA_STRANGER, "Mensagem antiga", at=old)))
    with box.clinic.as_system():
        assert inbox.retention_job() == 1
        row = ConversationMessage.objects.get()
    assert row.text == "" and row.redacted_at is not None
    assert conversations(box) == ()  # The number went too: the conversation leaves the inbox.


def test_the_pages_of_the_inbox(box, whatsapp):
    patient = box.patient()
    assert patient
    deliver(box, received(text("wamid.1", WA_PATIENT, "Oi, tudo bem?")))
    (item,) = conversations(box)
    org = box.clinic.org_a.pk
    reception = Client()
    reception.force_login(box.side.reception)
    listing = reception.get(reverse("med_messages:inbox", args=(org,))).content.decode()
    assert "Maria" in listing and "WhatsApp" in listing and "Business" not in listing
    page = reception.get(reverse("med_messages:conversation", args=(org, item.sysid))).content.decode()
    assert "Oi, tudo bem?" in page and "Responder pelo WhatsApp" in page
    assert conversations(box)[0].unread == 0  # Opened by who answers it.
    form = reception.get(reverse("med_messages:conversation", args=(org, item.sysid))).context["form"]
    answer = reception.post(
        reverse("med_messages:conversation_reply", args=(org, item.sysid)),
        {"text": "Tudo, e você?", "idempotency_key": form.initial["idempotency_key"]},
        follow=True,
    )
    assert "Resposta na fila de envio." in answer.content.decode()
    replies = reception.post(
        reverse("med_messages:quick_reply_new", args=(org,)),
        {"title": "Horário", "text": "Atendemos das 8h às 18h.", "idempotency_key": "page-q1"},
        follow=True,
    )
    assert "Atendemos das 8h" in replies.content.decode()
    assert reception.get(reverse("med_messages:inbox_settings", args=(org,))).status_code == 404
    admin = Client()
    admin.force_login(box.side.admin)
    assert admin.get(reverse("med_messages:inbox_settings", args=(org,))).status_code == 200
