"""Forwarding a conversation to a professional, and the pages of who receives it (#228)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from ..models import ConversationForward
from ..service_api import InboxService
from . import scenario, test_inbox
from .test_inbox import WA_PATIENT, WA_STRANGER, conversations, deliver, received, text

ready = scenario.ready
whatsapp = scenario.whatsapp
box = test_inbox.box


def client_of(user):
    client = Client()
    client.force_login(user)
    return client


def url(box, route, *args):
    return reverse(f"med_messages:{route}", args=(box.clinic.org_a.pk, *args))


@pytest.fixture
def talk(box, whatsapp):
    """The conversation of the patient, open and waiting: (scenario, patient, conversation)."""
    patient = box.patient()
    deliver(box, received(text("wamid.1", WA_PATIENT, "Posso trocar o pão?")))
    (item,) = conversations(box)
    return box, patient, item


def forward(box, item, *, by=None, to=None, note="", revision=None):
    with box.clinic.as_user(by or box.side.reception) as actor:
        return InboxService().forward(
            actor=actor,
            conversation_id=item.sysid,
            to_user_id=to,
            note=note,
            expected_revision=item.revision if revision is None else revision,
        )


def current(box, item):
    with box.clinic.as_user(box.side.reception) as actor:
        return InboxService().conversation(actor=actor, conversation_id=item.sysid)


def test_a_professional_reads_and_answers_only_what_was_forwarded(talk, whatsapp):
    """Acceptance (#228): the forward opens one conversation, tells the professional and gives it back."""
    box, patient, item = talk
    deliver(box, received(text("wamid.2", WA_STRANGER, "Bom dia")))
    other = next(row for row in conversations(box) if row.phone == WA_STRANGER)
    doctor = box.side.doctor
    service = InboxService()
    with box.clinic.as_user(doctor) as actor:
        assert service.can_receive(actor=actor) and service.forwarded(actor=actor, status="all") == ()
        with pytest.raises(NotFound):
            service.thread(actor=actor, conversation_id=item.sysid)
    with box.clinic.as_user(box.side.reception) as actor:
        (target,) = service.forward_targets(actor=actor, conversation_id=item.sysid)
    assert (target.user_id, target.name) == (doctor.pk, "Dra. Ana")
    item = forward(box, item, to=doctor.pk, note="Ela quer saber do jantar também.")
    assert item.assignee_id == doctor.pk
    with box.clinic.as_user(doctor) as actor:
        (mine,) = service.forwarded(actor=actor)
        assert mine.sysid == item.sysid and service.waiting_count(actor=actor) == 1
        (row,) = service.forwards(actor=actor, conversation_id=item.sysid)
        assert (row.by_user_id, row.to_user_id, row.live) == (box.side.reception.pk, doctor.pk, True)
        with pytest.raises(NotFound):
            service.thread(actor=actor, conversation_id=other.sysid)
        with pytest.raises(NotFound):
            service.conversations(actor=actor)
        service.reply(actor=actor, conversation_id=item.sysid, text="Pode, na mesma medida.", idempotency_key="d1")
        assert service.forwarded(actor=actor) == () and service.waiting_count(actor=actor) == 0
        assert [row.sysid for row in service.forwarded(actor=actor, status="answered")] == [item.sysid]
    box.at(timezone.now() + timedelta(seconds=5))
    assert [sent.text for sent in whatsapp.sessions] == ["Pode, na mesma medida."]
    # Back to the reception: the professional reads it no more, and the clinic keeps who had it.
    item = forward(box, current(box, item), by=doctor, note="Pode marcar o retorno.")
    assert item.assignee_id is None
    with box.clinic.as_user(doctor) as actor, pytest.raises(NotFound):
        service.conversation(actor=actor, conversation_id=item.sysid)
    with box.clinic.as_user(box.side.reception) as actor:
        (row,) = service.forwards(actor=actor, conversation_id=item.sysid)
    assert (row.live, row.returned, row.return_note) == (False, True, "Pode marcar o retorno.")


def test_who_may_not_forward_or_receive(talk):
    box, patient, item = talk
    with pytest.raises(Conflict) as stale:
        forward(box, item, to=box.side.doctor.pk, revision=item.revision - 1)
    assert stale.value.code == "stale_revision"
    with pytest.raises(Conflict) as nobody:
        forward(box, item)
    assert nobody.value.code == "not_forwarded"
    for person in (box.side.finance.pk, box.clinic.b.doctor.pk, "nada"):
        with pytest.raises(InvalidInput):
            forward(box, item, to=person)
    with pytest.raises(InvalidInput):
        forward(box, item, to=box.side.doctor.pk, note="x" * 501)
    for by in (box.side.finance, box.side.doctor):
        with pytest.raises(NotFound):
            forward(box, item, by=by, to=box.side.doctor.pk)
    with box.clinic.as_user(box.clinic.b.reception, box.clinic.org_b) as actor, pytest.raises((NotFound, Forbidden)):
        InboxService().forward(
            actor=actor, conversation_id=item.sysid, to_user_id=None, expected_revision=item.revision
        )
    with box.clinic.as_system():
        assert not ConversationForward.objects.exists()
    with box.clinic.as_user(box.side.reception) as actor:
        InboxService().set_status(
            actor=actor, conversation_id=item.sysid, status="resolved", expected_revision=item.revision
        )
    with pytest.raises(Conflict) as resolved:
        forward(box, current(box, item), to=box.side.doctor.pk)
    assert resolved.value.code == "conversation_resolved"


def test_a_resolved_conversation_written_again_goes_to_the_reception(talk):
    box, patient, item = talk
    forward(box, item, to=box.side.doctor.pk)
    with box.clinic.as_user(box.side.doctor) as actor:
        item = InboxService().conversation(actor=actor, conversation_id=item.sysid)
        InboxService().set_status(
            actor=actor, conversation_id=item.sysid, status="resolved", expected_revision=item.revision
        )
        assert [row.sysid for row in InboxService().forwarded(actor=actor, status="resolved")] == [item.sysid]
    deliver(box, received(text("wamid.9", WA_PATIENT, "Outra coisa")))
    again = current(box, item)
    assert again.status == "open" and again.waiting_since is not None and again.assignee_id is None
    with box.clinic.as_user(box.side.doctor) as actor, pytest.raises(NotFound):
        InboxService().thread(actor=actor, conversation_id=item.sysid)


def test_the_notice_carries_nothing_of_the_patient(talk):
    from skeleton.service_api.notifications import NotificationService

    box, patient, item = talk
    forward(box, item, to=box.side.doctor.pk, note="Assunto delicado.")
    run_pending_jobs()
    with box.clinic.as_user(box.side.doctor) as actor:
        found = NotificationService().inbox(actor=actor).items
    (notice,) = [row for row in found if row.type_code == "med_messages.conversation_forwarded"]
    shown = repr(notice)
    assert "Um paciente espera sua resposta em Mensagens." in shown
    assert not any(word in shown for word in ("Maria", WA_PATIENT, "Assunto", "pão"))


def test_the_pages_of_the_reception_and_of_the_professional(talk):
    """Acceptance (#228): the list, the conversation with its side, the forward and the professional's list."""
    box, patient, item = talk
    booked = box.book(patient)
    reception, doctor = client_of(box.side.reception), client_of(box.side.doctor)
    page = reception.get(url(box, "inbox")).content.decode()
    assert "Quem espera há mais tempo vem primeiro." in page and "Posso trocar o pão?" in page
    assert "Sem responsável" in page and "Maria" in page and "(61) 99999-0000" in page
    assert reception.get(url(box, "inbox"), {"filter": "mine"}).context["rows"] == []
    assert len(reception.get(url(box, "inbox"), {"filter": "unassigned"}).context["rows"]) == 1
    page = reception.get(url(box, "conversation", item.sysid)).content.decode()
    assert "Ninguém" in page and "Abrir cadastro" in page and "Assumir conversa" in page and "Encaminhar" in page
    assert reverse("med_scheduling:reschedule", args=(box.clinic.org_a.pk, booked.sysid)) in page
    target = url(box, "conversation_forward", item.sysid)
    form = reception.get(target)
    html = form.content.decode()
    assert "Última mensagem: Posso trocar o pão?" in html and "Dra. Ana" in html
    assert "Tem consulta com" in html and "Volta para a fila de todos" not in html
    assert doctor.get(url(box, "conversation", item.sysid)).status_code == 404
    assert doctor.get(target).status_code == 404 and client_of(box.side.finance).get(target).status_code == 404
    data = {"to": str(box.side.doctor.pk), "note": "Dúvida do plano.", "expected_revision": "1"}
    assert reception.post(target, {**data, "to": str(box.side.finance.pk)}).status_code == 400
    assert reception.post(target, {**data, "expected_revision": "999"}).status_code == 400
    revision = current(box, item).revision
    done = reception.post(target, {**data, "expected_revision": str(revision)}, follow=True).content.decode()
    assert "Conversa encaminhada para Dra. Ana." in done

    listing = doctor.get(url(box, "forwarded")).content.decode()
    assert "As conversas que a recepção encaminhou para você." in listing and "Maria" in listing
    assert "Esperando resposta" in listing and "Sem responsável" not in listing
    page = doctor.get(url(box, "conversation", item.sysid)).content.decode()
    assert "Dúvida do plano." in page and "encaminhou para" in page and "Resolver conversa" in page
    assert "Assumir conversa" not in page and "Volta para a fila de todos" in doctor.get(target).content.decode()
    assert doctor.get(url(box, "inbox")).status_code == 404
    assert client_of(box.side.finance).get(url(box, "forwarded")).status_code == 404
    revision = current(box, item).revision
    back = doctor.post(target, {"to": "reception", "note": "", "expected_revision": str(revision)}, follow=True)
    assert "Conversa devolvida para a recepção." in back.content.decode()
    assert doctor.get(url(box, "conversation", item.sysid)).status_code == 404


def test_the_menu_shows_one_entry_by_use(talk):
    from ..menu import forwarded_visible, inbox_visible, waiting

    box, patient, item = talk
    seen = {}
    for name in ("reception", "admin", "doctor", "finance"):
        with box.clinic.as_user(getattr(box.side, name)) as actor:
            seen[name] = (inbox_visible(actor=actor), forwarded_visible(actor=actor), waiting(actor=actor))
    assert seen == {
        "reception": (True, False, 1),
        "admin": (True, False, 1),
        "doctor": (False, True, None),
        "finance": (False, False, None),
    }


def test_the_start_page_asks_who_reads_the_inbox_to_answer(talk, subtests):
    """ "Precisa de você" (#228): the count, only while somebody waits, for who reads the inbox of the organization."""
    from skeleton.testing.slots import resolve_slot_for

    box, patient, item = talk

    def shown(person, organization=None):
        organization = organization or box.clinic.org_a
        found = resolve_slot_for(
            "med_patients.home_pending", actor=person, organization=organization, organization_id=organization.pk
        )
        return [row.data for row in found if row.contribution.name == "med_messages.home_waiting"]

    with subtests.test("who reads the inbox"):
        (data,) = shown(box.side.reception)
        (row,) = data["rows"]
        assert row["title"] == "1 conversa sem resposta" and row["action"]["url"] == url(box, "inbox")
        assert "Maria" not in repr(data) and WA_PATIENT not in repr(data)
    with subtests.test("who does not"):
        assert shown(box.side.doctor) == shown(box.side.finance) == []
    with subtests.test("another organization"):
        assert shown(box.clinic.b.reception, box.clinic.org_b) == []
    with subtests.test("on the page"):
        widget = reverse("web:dashboard-widget", args=(box.clinic.org_a.pk, "med_patients.home_pending_box"))
        drawn = client_of(box.side.reception).get(widget, headers={"X-Skeleton-Fragment": "1"})
        assert drawn.status_code == 200 and "1 conversa sem resposta" in drawn.content.decode()
    with subtests.test("nobody waits"):
        with box.clinic.as_user(box.side.reception) as actor:
            revision = InboxService().conversation(actor=actor, conversation_id=item.sysid).revision
            InboxService().set_status(
                actor=actor, conversation_id=item.sysid, status="resolved", expected_revision=revision
            )
        assert shown(box.side.reception) == []


def test_a_number_without_a_registry_and_a_closed_window(box, whatsapp):
    """Acceptance (#228): who is not a patient yet, and the way back after 24 hours."""
    old = timezone.now() - timedelta(hours=25)
    deliver(box, received(text("wamid.old", WA_STRANGER, "Vocês atendem sábado?", at=old)))
    (item,) = conversations(box)
    reception = client_of(box.side.reception)
    page = reception.get(url(box, "conversation", item.sysid)).content.decode()
    assert "Ainda não é paciente" in page and "Cadastrar paciente" in page and "Copiar telefone" in page
    # The number goes to the registry by the clipboard, never by the address.
    assert 'data-copy="11912345678"' in page and f"={WA_STRANGER}" not in page and "=11912345678" not in page
    assert "Passaram 24 horas da última mensagem do paciente." in page and "Responder pelo WhatsApp" not in page
    assert "Enviar modelo para retomar" not in page and "Peça a quem administra a clínica." in page
    with box.clinic.as_user(box.side.admin) as admin:
        inbox = InboxService().inbox(actor=admin)
        InboxService().configure(
            actor=admin, booking_assistant=False, reopen_template="retomar_conversa", expected_revision=inbox.revision
        )
    assert "Enviar modelo para retomar" in reception.get(url(box, "conversation", item.sysid)).content.decode()


def test_the_note_of_a_forward_is_wiped_with_the_texts(talk):
    from .. import inbox

    box, patient, item = talk
    forward(box, item, to=box.side.doctor.pk, note="Recado interno.")
    with box.clinic.as_system(), test_inbox._clock(timezone.now() + timedelta(days=800)):
        inbox.retention_job()
        assert ConversationForward.objects.get().note == ""
