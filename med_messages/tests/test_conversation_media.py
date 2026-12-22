"""The file the patient sends in a conversation (#211): downloaded by a job, kept for who reads the inbox.

The provider is always the core's ``outbound_double``: the job talks to Meta through the real
WhatsApp backend, the CI never reaches the network. The receipt runs as the webhook's job does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import NotFound
from skeleton.service_api.files import FileService
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

from .. import inbox
from ..backends.whatsapp import media_id_of, parse_messages
from ..models import ConversationMessage
from . import scenario, test_inbox
from .test_inbox import WA_PATIENT, WA_STRANGER, conversations, deliver, received, thread

ready = scenario.ready
box = test_inbox.box
TOKEN = "token-de-teste"  # noqa: S105 - a test value
GRAPH = "https://graph.facebook.com/v23.0"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 300
PDF = b"%PDF-1.7\n" + b"0" * 300


def media(provider_id, phone, kind, media_id, *, at=None, caption="", mime="image/jpeg"):
    at = at or timezone.now()
    body = {"id": media_id, "mime_type": mime, **({"caption": caption} if caption else {})}
    return {"from": phone, "id": provider_id, "timestamp": str(int(at.timestamp())), "type": kind, kind: body}


def lookaside(media_id):
    return f"https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid={media_id}&ext=1&hash=abc"


def meta_serves(outbound, media_id, content, *, mime="image/jpeg", size=None):
    """Meta's two answers: the description of the media id, then the file at its URL."""
    outbound.respond(
        "GET",
        f"{GRAPH}/{media_id}",
        json={"id": media_id, "url": lookaside(media_id), "mime_type": mime, "file_size": size or len(content)},
    )
    outbound.respond("GET", lookaside(media_id), body=content, headers={"content-type": mime})


@pytest.fixture
def connected(box, settings):
    """The inbox with the clinic's token at Meta, which the media job sends to Meta."""
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    box.clinic.write_app_secret("med_messages", "whatsapp_token", TOKEN)
    return box


def only_message(ready):
    (item,) = conversations(ready, status="all")
    (message,) = thread(ready, item.sysid)
    return item, message


def files_of(ready, message_id, user=None):
    with ready.clinic.as_user(user or ready.side.reception) as actor:
        return FileService().list(actor=actor, table_key=inbox.MESSAGE_TABLE, record_id=message_id).items


def body_of(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


def test_reading_the_media_id():
    at = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    found = parse_messages(
        received(
            media("wamid.a", WA_PATIENT, "image", "1234567890", at=at, caption="o exame"),
            media("wamid.b", WA_PATIENT, "audio", "222", at=at, mime="audio/ogg; codecs=opus"),
            media("wamid.c", WA_PATIENT, "document", "../../me?x=1", at=at, mime="application/pdf"),
            media("wamid.d", WA_PATIENT, "sticker", "444", at=at, mime="image/webp"),
            {
                "from": WA_PATIENT,
                "id": "wamid.e",
                "timestamp": str(int(at.timestamp())),
                "type": "location",
                "location": {"id": "555", "latitude": -15.8, "longitude": -47.9},
            },
        )
    )
    assert [(item.media_type, item.media_id, item.text) for item in found] == [
        ("image", "1234567890", "o exame"),
        ("audio", "222", ""),
        ("document", "", ""),  # Not a plain id: it never goes into a URL.
        ("sticker", "444", ""),
        ("location", "", ""),  # A location has no file.
    ]
    assert media_id_of(None) == "" and media_id_of({"id": 12}) == "12"


def test_a_received_image_is_kept_once_for_the_reception(connected, settings):
    """Acceptance (#211): the image appears once in the conversation, for the reception only."""
    box = connected
    deliver(box, received(media("wamid.img", WA_STRANGER, "image", "1001", caption="o exame")))
    item, message = only_message(box)
    assert (message.media_status, message.attachment_id) == ("pending", None)
    with outbound_double() as outbound:
        meta_serves(outbound, "1001", JPEG)
        run_pending_jobs()
        outbound.assert_all_used()
        with box.clinic.as_system():
            # The job again (a retry after the commit): the message is no longer pending, nothing is asked.
            assert inbox.fetch_media(message.sysid) == "stored"
    assert [request.url for request in outbound.requests] == [f"{GRAPH}/1001", lookaside("1001")]
    assert all(request.headers["Authorization"] == f"Bearer {TOKEN}" for request in outbound.requests)
    assert not any(TOKEN in request.url for request in outbound.requests)
    _item, message = only_message(box)
    assert message.media_status == "stored" and message.text == "o exame"
    (kept,) = files_of(box, message.sysid)
    assert kept.sysid == message.attachment_id and kept.content_type == "image/jpeg"
    assert kept.filename == f"midia-{message.sysid.hex[:12]}.jpg"

    org = box.clinic.org_a.pk
    reception = Client()
    reception.force_login(box.side.reception)
    with box.clinic.as_user(box.side.reception) as actor:
        url = FileService().download_url(actor=actor, attachment_id=message.attachment_id)

    page = reception.get(reverse("med_messages:conversation", args=(org, item.sysid))).content.decode()
    assert "Imagem" in page and "Abrir o arquivo" in page and url in page and "o exame" in page
    assert TOKEN not in page and "Business" not in page
    opened = reception.get(url)
    assert opened.status_code == 200 and body_of(opened) == JPEG

    doctor = Client()
    doctor.force_login(box.side.doctor)
    assert doctor.get(url).status_code == 404
    with box.clinic.as_user(box.side.doctor) as actor:
        with pytest.raises(NotFound):
            FileService().download_url(actor=actor, attachment_id=message.attachment_id)
    other = Client()
    other.force_login(box.clinic.b.reception)
    assert other.get(url).status_code in (403, 404)
    with box.clinic.as_user(box.clinic.b.reception, box.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            FileService().download_url(actor=actor, attachment_id=message.attachment_id)


def test_a_voice_note_is_kept_by_the_type_meta_gives(connected):
    box = connected
    deliver(box, received(media("wamid.audio", WA_STRANGER, "audio", "1002", mime="audio/ogg; codecs=opus")))
    _item, message = only_message(box)
    with outbound_double() as outbound:
        meta_serves(outbound, "1002", b"OggS\x00\x02" + b"\x00" * 200, mime="audio/ogg; codecs=opus")
        run_pending_jobs()
    _item, message = only_message(box)
    (kept,) = files_of(box, message.sysid)
    assert message.media_status == "stored" and kept.content_type == "audio/ogg" and kept.filename.endswith(".ogg")


def test_a_file_too_large_or_of_another_type_is_only_recorded(connected, settings, subtests):
    """Negative (#211): only the code stays on the message, no file, and the job does not try again."""
    box = connected
    settings.SKELETON_UPLOAD_MAX_BYTES = 1024  # The core's limit caps the app's 16 MiB.
    cases = (
        # Meta says it is larger than the limit: the file is never asked.
        ("2001", JPEG, "image/jpeg", 5000, "too_large", 1),
        # Meta gives no size, and the file comes cut at the limit.
        ("2002", b"\xff\xd8\xff" + b"\x00" * 2000, "image/jpeg", "", "too_large", 2),
        # A type the inbox does not keep.
        ("2003", b"PK\x03\x04" + b"\x00" * 100, "application/zip", None, "unsupported", 2),
        # A PDF that Meta calls an image: the core proves the type by the content.
        ("2004", PDF, "image/jpeg", None, "unsupported", 2),
    )
    for position, (media_id, content, mime, size, code, requests) in enumerate(cases):
        with subtests.test(code=code, media_id=media_id):
            deliver(box, received(media(f"wamid.big{position}", WA_STRANGER, "document", media_id, mime=mime)))
            with outbound_double() as outbound:
                outbound.respond(
                    "GET",
                    f"{GRAPH}/{media_id}",
                    json={"id": media_id, "url": lookaside(media_id), "mime_type": mime, "file_size": size},
                )
                if requests == 2:
                    outbound.respond("GET", lookaside(media_id), body=content)
                run_pending_jobs()
                outbound.assert_all_used()
            (item,) = conversations(box, status="all")
            message = thread(box, item.sysid)[-1]
            assert (message.media_status, message.attachment_id) == (code, None)
            assert files_of(box, message.sysid) == ()
            assert len(outbound.requests) == requests
            with outbound_double(), box.clinic.as_system():
                assert inbox.fetch_media(message.sysid) == code  # Never asked again.


def test_meta_refusing_the_file_is_recorded(connected, subtests):
    box = connected
    for position, (status, code) in enumerate(((404, "failed"), (401, "failed"))):
        with subtests.test(status=status):
            media_id = f"300{position}"
            deliver(box, received(media(f"wamid.gone{position}", WA_STRANGER, "video", media_id, mime="video/mp4")))
            with outbound_double() as outbound:
                outbound.respond("GET", f"{GRAPH}/{media_id}", status=status, json={"error": {"code": 100}})
                run_pending_jobs()
            (item,) = conversations(box, status="all")
            assert thread(box, item.sysid)[-1].media_status == code
    deliver(box, received(media("wamid.elsewhere", WA_STRANGER, "image", "3100")))
    with outbound_double() as outbound:
        # A URL on another host never receives the token.
        outbound.respond("GET", f"{GRAPH}/3100", json={"url": "https://example.test/x.jpg", "mime_type": "image/jpeg"})
        run_pending_jobs()
    assert [request.url for request in outbound.requests] == [f"{GRAPH}/3100"]
    (item,) = conversations(box, status="all")
    assert thread(box, item.sysid)[-1].media_status == "failed"


def test_a_network_failure_is_tried_again(connected):
    """The core's job tries again after a network failure or a 5xx of Meta, and keeps the file once."""
    box = connected
    deliver(box, received(media("wamid.retry", WA_STRANGER, "image", "4001")))
    with outbound_double() as outbound:
        outbound.fail("GET", f"{GRAPH}/4001")
        run_pending_jobs()
        _item, message = only_message(box)
        assert (message.media_status, files_of(box, message.sysid)) == ("pending", ())
        outbound.respond("GET", f"{GRAPH}/4001", status=503, json={})
        box.at(timezone.now() + timedelta(minutes=10))
        _item, message = only_message(box)
        assert message.media_status == "pending"
        meta_serves(outbound, "4001", JPEG)
        box.at(timezone.now() + timedelta(hours=1))
        outbound.assert_all_used()
    _item, message = only_message(box)
    assert message.media_status == "stored" and len(files_of(box, message.sysid)) == 1


def test_the_file_goes_with_the_text_past_the_retention(connected):
    """Acceptance (#211): the file follows the conversation's retention (soft deleted, purged by the core)."""
    box = connected
    old = timezone.now() - timedelta(days=731)
    deliver(box, received(media("wamid.old", WA_STRANGER, "image", "5001", at=old, caption="antiga")))
    with outbound_double() as outbound:
        meta_serves(outbound, "5001", JPEG)
        run_pending_jobs()
    _item, message = only_message(box)
    with box.clinic.as_user(box.side.reception) as actor:
        url = FileService().download_url(actor=actor, attachment_id=message.attachment_id)
    with box.clinic.as_system():
        assert inbox.retention_job() == 1
        row = ConversationMessage.objects.get()
    assert (row.text, row.media_id, row.media_status) == ("", "", "removed") and row.redacted_at is not None
    assert files_of(box, row.pk) == ()
    reception = Client()
    reception.force_login(box.side.reception)
    assert reception.get(url).status_code == 404
