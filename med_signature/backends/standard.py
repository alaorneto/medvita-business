"""The PSC API of DOC-ICP-17.01 § 6.4, through the core's ``OutboundService`` (``docs/adr.md``).

One client for every PSC that follows the standard: a backend gives the base address of its
``/v0/oauth`` and the names of its instance secrets. ``login_hint`` is never sent: it would put
the professional's CPF in a URL (``AGENTS.md``), and the PSC lets the holder choose the
certificate without it. The token, the code, the verifier and the answers never go to a log or
an error; a refusal is a code of ``base.ERRORS``.
"""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import urlencode, urlsplit

from skeleton.service_api import Forbidden, InvalidInput, Unavailable

from .base import Credentials, DiscoveredCertificate, HashToSign, PscError, Token

SCOPE = "signature_session"
SHA256_OID = "2.16.840.1.101.3.4.2.1"


def _answer(response: Any) -> Any:
    try:
        return json.loads(base64.b64decode(response.body_base64 or b"") or b"null")
    except ValueError:
        return None


def _status_error(status: int) -> PscError:
    if status in (401, 403):
        return PscError("unauthorized")
    return PscError("provider_error")


class StandardPscBackend:
    """A PSC of the standard API at ``base_url`` (``https://<host>/<path>/v0/oauth``)."""

    code = ""
    label = ""
    base_url = ""
    client_id_secret = ""
    client_secret_secret = ""

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or ""

    def credentials(self) -> Credentials:
        from skeleton.service_api.app_secrets import AppSecretService

        service = AppSecretService()
        client_id = service.get(actor=None, name=self.client_id_secret)
        client_secret = service.get(actor=None, name=self.client_secret_secret)
        if client_id is None or client_secret is None:
            raise PscError("not_configured")
        return Credentials(client_id=client_id.reveal(), client_secret=client_secret.reveal())

    def authorize_url(
        self, *, credentials: Credentials, redirect_uri: str, state: str, code_challenge: str, lifetime: int
    ) -> str:
        query = urlencode(
            {
                "response_type": "code",
                "client_id": credentials.client_id,
                "redirect_uri": redirect_uri,
                "scope": SCOPE,
                "lifetime": str(int(lifetime)),
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "state": state,
            }
        )
        return f"{self.base_url}/authorize?{query}"

    def _request(self, method: str, path: str, *, headers: tuple[tuple[str, str], ...], body: str | None) -> Any:
        from skeleton.service_api.outbound import OutboundService

        try:
            response = OutboundService().request(
                actor=None, method=method, url=f"{self.base_url}/{path}", headers=headers, body=body
            )
        except Unavailable:
            raise PscError("network_error") from None
        except (Forbidden, InvalidInput):
            raise PscError("provider_error") from None
        if not 200 <= response.status < 300:
            raise _status_error(response.status)
        answer = _answer(response)
        if not isinstance(answer, dict):
            raise PscError("provider_error")
        return answer

    def exchange(self, *, credentials: Credentials, code: str, code_verifier: str, redirect_uri: str) -> Token:
        body = urlencode(
            {
                "grant_type": "authorization_code",
                "client_id": credentials.client_id,
                "client_secret": credentials.client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        )
        answer = self._request(
            "POST", "token", headers=(("Content-Type", "application/x-www-form-urlencoded"),), body=body
        )
        token = answer.get("access_token")
        expires_in = answer.get("expires_in")
        if not isinstance(token, str) or not token or type(expires_in) is not int or expires_in <= 0:
            raise PscError("provider_error")
        return Token(
            access_token=token,
            expires_in=expires_in,
            identification_type=str(answer.get("authorized_identification_type") or "").upper(),
            identification="".join(ch for ch in str(answer.get("authorized_identification") or "") if ch.isdigit()),
        )

    def certificate(self, *, access_token: str) -> DiscoveredCertificate:
        answer = self._request(
            "GET",
            "certificate-discovery",
            headers=(("Authorization", f"Bearer {access_token}"), ("from_authorization", "true")),
            body=None,
        )
        found = answer.get("certificates")
        if answer.get("status") != "S" or not isinstance(found, list) or not found or not isinstance(found[0], dict):
            raise PscError("no_certificate")
        alias, certificate = found[0].get("alias"), found[0].get("certificate")
        if not isinstance(alias, str) or not isinstance(certificate, str) or not certificate:
            raise PscError("no_certificate")
        return DiscoveredCertificate(alias=alias[:200], certificate=certificate)

    def sign(self, *, access_token: str, alias: str, hashes: tuple[HashToSign, ...]) -> dict[str, str]:
        body = json.dumps(
            {
                "certificate_alias": alias,
                "hashes": [
                    {
                        "id": item.id,
                        "alias": item.alias,
                        "hash": base64.b64encode(item.digest).decode("ascii"),
                        "hash_algorithm": SHA256_OID,
                        "signature_format": "RAW",
                    }
                    for item in hashes
                ],
            }
        )
        answer = self._request(
            "POST",
            "signature",
            headers=(("Authorization", f"Bearer {access_token}"), ("Content-Type", "application/json")),
            body=body,
        )
        signatures = answer.get("signatures")
        if not isinstance(signatures, list):
            raise PscError("provider_error")
        result = {
            str(item.get("id")): item.get("raw_signature")
            for item in signatures
            if isinstance(item, dict) and isinstance(item.get("raw_signature"), str)
        }
        if set(result) != {item.id for item in hashes}:
            raise PscError("provider_error")
        return result
