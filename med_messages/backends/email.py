"""E-mail by the instance's SMTP (ADR 1: Amazon SES), through the core's ``MailService``."""

from __future__ import annotations

from skeleton.service_api import InvalidInput

from .base import OutgoingMessage, SendResult


class EmailBackend:
    channel = "email"

    def send(self, *, message: OutgoingMessage) -> SendResult:
        """Queue the e-mail in the job's transaction; the core sends it after the commit, with retries.

        The message is "sent" when the core takes it (ADR 1: bounces come with their own issue).
        """
        from skeleton.service_api.mail import MailService

        try:
            receipt = MailService().send(
                actor=None,
                to=message.to,
                subject=message.subject,
                text=message.text,
                idempotency_key=f"message:{message.message_id}",
            )
        except InvalidInput:
            return SendResult(error="invalid_recipient")
        return SendResult(provider_id=str(receipt.sysid))
