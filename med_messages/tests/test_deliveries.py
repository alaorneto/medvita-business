"""Delivery of each message and the month's usage (#92): Meta's statuses move a message forward, the month adds up.

The signature check, the reading of Meta's payload and its effect are tested on their own; the
webhook's route (``/hooks/<org>/med_messages/whatsapp/``) is tested end to end, with the platform's
app secret and verify token written as secrets of the instance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from .. import deliveries, services
from ..backends import ProviderEvent
from ..backends.whatsapp import parse_statuses, phone_number_ids, signature_ok
from ..service_api import MessagesService
from . import scenario

ready = scenario.ready
whatsapp = scenario.whatsapp
NUMBER = "109876543210"
SECRET = "app-secret-de-teste"  # noqa: S105 - a test value


def payload(*statuses, number=NUMBER):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "556130000000", "phone_number_id": number},
                            "statuses": list(statuses),
                        },
                    }
                ],
            }
        ],
    }


def status(provider_id, name, at, **extra):
    return {"id": provider_id, "status": name, "timestamp": str(int(at.timestamp())), "recipient_id": "5561", **extra}


def test_meta_signature(subtests):
    """Negative (#92): only the HMAC-SHA256 of the raw body with the app secret is accepted."""
    body = b'{"object":"whatsapp_business_account"}'
    good = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert signature_ok(body, good, SECRET)
    for header, secret, sent in (
        (good, "outro-segredo", body),
        (good, SECRET, body + b" "),
        (good.removeprefix("sha256="), SECRET, body),
        ("sha256=", SECRET, body),
        ("", SECRET, body),
        (good, "", body),
        (good.replace("sha256=", "sha1="), SECRET, body),
    ):
        with subtests.test(header=header[:12], secret=secret):
            assert not signature_ok(sent, header, secret)


def test_reading_meta_statuses():
    at = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    events = parse_statuses(
        payload(
            status("wamid.1", "delivered", at),
            status("wamid.2", "failed", at, errors=[{"code": 131026, "title": "texto que ecoa o número"}]),
            status("wamid.3", "deleted", at),
            status("", "read", at),
            {"id": "wamid.4", "status": "read", "timestamp": "não é número"},
            "lixo",
        )
    )
    assert events == (
        ProviderEvent("wamid.1", "delivered", at),
        ProviderEvent("wamid.2", "failed", at, "invalid_recipient"),
    )
    assert parse_statuses({"object": "page", "entry": []}) == ()
    assert phone_number_ids(payload(number="1")) == frozenset({"1"})


def test_whatsapp_price_and_cost(subtests):
    """Unit (#92): Meta's price by the day it holds from; the cost counts the delivered messages only."""
    for category, day, expected in (
        ("utility", date(2026, 10, 1), Decimal("0.035")),
        ("marketing", date(2026, 12, 31), Decimal("0.3217")),
        ("utility", date(2026, 9, 30), None),
        ("authentication", date(2026, 12, 1), None),
    ):
        with subtests.test(category=category, day=day):
            assert services.whatsapp_price(category, day) == expected
    assert services.next_month(date(2026, 12, 31)) == date(2027, 1, 1)
    assert services.next_month(date(2027, 1, 31)) == date(2027, 2, 1)
    assert services.category_of("med_messages.reminder") == "utility"


def send_reminders(ready, count):
    """Book ``count`` patients and send their reminders to the double; returns the messages, sent."""
    patients = [
        ready.patient(full_name=f"Paciente {index}", phone=f"6197777{index:04d}", email=f"p{index}@example.test")
        for index in range(count)
    ]
    for patient in patients:
        ready.book(patient)
    queued = [ready.messages(patient)[0] for patient in patients]
    ready.at(max(row.send_at for row in queued) + timedelta(seconds=30))
    return patients


def test_statuses_move_messages_forward_and_the_month_adds_up(ready, whatsapp):
    """Integration (#92): delivered, read and failed from Meta's statuses; the month's total is the sends'."""
    patients = send_reminders(ready, 4)
    assert len(whatsapp.sent) == 4
    with ready.clinic.as_system():
        from ..models import Message

        ids = {row.patient_id: row.provider_id for row in Message.objects.all()}
    first, second, third, fourth = (ids[patient.sysid] for patient in patients)
    now = timezone.now()
    calls = (
        # Out of order: read arrives before delivered, and the batch comes again.
        payload(status(first, "read", now + timedelta(minutes=5)), status(first, "delivered", now)),
        payload(status(first, "read", now + timedelta(minutes=5)), status(first, "delivered", now)),
        payload(status(second, "delivered", now)),
        payload(status(third, "failed", now, errors=[{"code": 131026}])),
        # A failure after the delivery is not Meta's; a status of an unknown message is ignored.
        payload(status(second, "failed", now + timedelta(minutes=1)), status("wamid.de-outro", "read", now)),
    )
    with ready.clinic.as_system():
        changed = [deliveries.handle_whatsapp(call, phone_number_id=NUMBER) for call in calls]
        assert (
            deliveries.handle_whatsapp(payload(status(fourth, "read", now), number="999"), phone_number_id=NUMBER) == 0
        )
    assert changed == [1, 0, 1, 1, 0]
    situation = {patient.sysid: ready.messages(patient)[0] for patient in patients}
    assert [situation[patient.sysid].status for patient in patients] == ["read", "delivered", "failed", "sent"]
    assert situation[patients[0].sysid].delivered_at == now.replace(microsecond=0)
    assert situation[patients[0].sysid].read_at == (now + timedelta(minutes=5)).replace(microsecond=0)
    assert situation[patients[2].sysid].reason == "invalid_recipient"

    month = timezone.localtime(situation[patients[0].sysid].sent_at).date()
    with ready.clinic.as_user(ready.side.admin) as admin:
        (row,) = MessagesService().month_usage(actor=admin, month=month)
        assert MessagesService().month_usage(actor=admin, month=services.next_month(month)) == ()
    assert (row.channel, row.category, row.sent, row.delivered, row.read, row.failed) == (
        "whatsapp",
        "utility",
        4,
        2,
        1,
        1,
    )
    assert row.sent == len(whatsapp.sent)
    assert row.estimated_cost == Decimal("0.07")


def test_the_appointment_panel_shows_the_delivery(ready, whatsapp):
    patient = ready.patient()
    booked = ready.book(patient)
    reception = Client()
    reception.force_login(ready.side.reception)
    url = reverse("med_scheduling:appointment", args=(ready.clinic.org_a.pk, booked.sysid))
    page = reception.get(url).content.decode()
    assert "Lembrete da consulta" in page and "Na fila" in page
    (message,) = ready.messages(patient)
    ready.at(message.send_at + timedelta(seconds=30))
    with ready.clinic.as_system():
        deliveries.handle_whatsapp(
            payload(status(whatsapp_id(ready, patient), "delivered", timezone.now())), phone_number_id=NUMBER
        )
    assert "Entregue em" in reception.get(url).content.decode()
    with ready.clinic.as_user(ready.side.reception) as actor:
        (info,) = MessagesService().appointment_messages(actor=actor, appointment_id=booked.sysid)
    assert info.status == "delivered"


def whatsapp_id(ready, patient):
    with ready.clinic.as_system():
        from ..models import Message

        return Message.objects.get(patient_id=patient.sysid).provider_id


def test_only_the_admin_sees_the_usage_page(ready, whatsapp):
    (patient,) = send_reminders(ready, 1)
    org = ready.clinic.org_a.pk
    # The month of the send: near the end of a month the reminder goes out in the next one.
    month = {"month": timezone.localtime(ready.messages(patient)[0].sent_at).strftime("%Y-%m")}
    admin = Client()
    admin.force_login(ready.side.admin)
    page = admin.get(reverse("med_messages:settings_usage", args=(org,)), month)
    html = page.content.decode()
    assert page.status_code == 200 and "Utilidade" in html and "Enviadas" in html and "Custo estimado" in html
    assert admin.get(reverse("med_messages:settings_usage", args=(org,)), {"month": "2026-13"}).status_code == 400
    old = admin.get(reverse("med_messages:usage", args=(org,)), month)  # The address before #228.
    assert old.url == reverse("med_messages:settings_usage", args=(org,)) + f"?month={month['month']}"
    reception = Client()
    reception.force_login(ready.side.reception)
    assert reception.get(reverse("med_messages:settings_usage", args=(org,))).status_code in (403, 404)


VERIFY_TOKEN = "token-de-verificacao"  # noqa: S105 - a test value


def connect(ready, settings, number=NUMBER):
    """The clinic's number at Meta and the platform's two secrets of the instance."""
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    with ready.clinic.as_user(ready.side.admin) as admin:
        center = MessagesService().center(actor=admin)
        MessagesService().connect_whatsapp(
            actor=admin, phone_number_id=number, business_account_id="987654321", expected_revision=center.revision
        )
    ready.clinic.write_instance_secret("med_messages", "whatsapp_app_secret", SECRET)
    ready.clinic.write_instance_secret("med_messages", "whatsapp_verify_token", VERIFY_TOKEN)


def hook(ready, organization=None):
    return f"/hooks/{(organization or ready.clinic.org_a).pk}/med_messages/whatsapp/"


def post(ready, body, *, secret=SECRET, organization=None):
    raw = json.dumps(body).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return Client().post(
        hook(ready, organization), raw, content_type="application/json", headers={"X-Hub-Signature-256": signature}
    )


def test_the_webhook_applies_meta_statuses(ready, whatsapp, settings):
    """Integration (#92): a signed call of Meta is recorded once and its job moves the message forward."""
    connect(ready, settings)
    (patient,) = send_reminders(ready, 1)
    body = payload(status(whatsapp_id(ready, patient), "delivered", timezone.now()))
    first = post(ready, body)
    assert first.status_code == 200 and first.json() == {"received": True}
    again = post(ready, body)
    assert again.status_code == 200 and again.json().get("duplicate") is True
    ready.at(timezone.now() + timedelta(seconds=5))
    assert ready.messages(patient)[0].status == "delivered"


def test_the_webhook_refuses_what_meta_did_not_sign(ready, whatsapp, settings, subtests):
    """Negative (#92): wrong signature, another number, not Meta's body or no secret answer 401 and change nothing."""
    (patient,) = send_reminders(ready, 1)
    body = payload(status(whatsapp_id(ready, patient), "read", timezone.now()))
    with subtests.test("no app secret written yet"):
        assert post(ready, body).status_code == 401
    connect(ready, settings)
    with subtests.test("signed with another secret"):
        assert post(ready, body, secret="outro-segredo").status_code == 401
    with subtests.test("no signature"):
        response = Client().post(hook(ready), json.dumps(body).encode(), content_type="application/json")
        assert response.status_code == 401
    with subtests.test("another clinic's number"):
        assert (
            post(ready, payload(status(whatsapp_id(ready, patient), "read", timezone.now()), number="999")).status_code
            == 401
        )
    with subtests.test("not a body of Meta"):
        assert post(ready, {"object": "page", "entry": []}).status_code == 401
    with subtests.test("organization B has no number"):
        assert post(ready, body, organization=ready.clinic.org_b).status_code == 401
    ready.at(timezone.now() + timedelta(seconds=5))
    assert ready.messages(patient)[0].status == "sent"


def test_the_webhook_answers_meta_confirmation_only_with_the_token(ready, settings, subtests):
    """Negative (#92): Meta's GET gets ``hub.challenge`` back only with the platform's verify token."""
    connect(ready, settings)
    for token, mode, expected in (
        (VERIFY_TOKEN, "subscribe", 200),
        ("outro", "subscribe", 404),
        (VERIFY_TOKEN, "unsubscribe", 404),
    ):
        with subtests.test(token=token, mode=mode):
            response = Client().get(
                hook(ready), {"hub.mode": mode, "hub.verify_token": token, "hub.challenge": "1158201444"}
            )
            assert response.status_code == expected
            if expected == 200:
                assert response.content.decode() == "1158201444"
