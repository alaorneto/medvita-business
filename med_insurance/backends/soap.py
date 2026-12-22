"""SOAP 1.1 over HTTPS to an operator's TISS webservice, by the core's ``OutboundService`` (ADR 6).

The WSDL of TISS 04.03.00 is ``document/literal`` with an empty ``soapAction``. A SOAP fault comes
with HTTP 500 and is still an answer: the body goes back with its status, and the reader of the
answer decides. Only a cut body is ``Unavailable`` here; the core raises it for a network failure.
The host must be in ``runtime.outbound_hosts`` of the manifest: each operator enters the list by an
issue after its homologation (ADR 6). None is declared yet: the manifest has no ``outbound_hosts``
(the core refuses an empty list), and the core refuses every call.
"""

from __future__ import annotations

import base64

from skeleton.service_api import Unavailable

from .base import Answer

# An answer of any of the operations is a few kilobytes; the cap only stops a wrong address from filling memory.
MAX_RESPONSE = 256 * 1024


class SoapBackend:
    def eligibility(self, *, url: str, message: bytes) -> Answer:
        return self._post(url, message)

    def authorization(self, *, url: str, message: bytes) -> Answer:
        return self._post(url, message)

    def authorization_status(self, *, url: str, message: bytes) -> Answer:
        return self._post(url, message)

    def _post(self, url: str, message: bytes) -> Answer:
        from skeleton.service_api.outbound import OutboundService

        response = OutboundService().request(
            actor=None,
            method="POST",
            url=url,
            headers=(("Content-Type", "text/xml; charset=ISO-8859-1"), ("SOAPAction", '""')),
            body=message,
            max_response_bytes=MAX_RESPONSE,
        )
        if response.truncated:
            raise Unavailable()
        return Answer(response.status, base64.b64decode(response.body_base64 or b""))
