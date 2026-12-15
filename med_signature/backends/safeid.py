"""SafeID (Safeweb), by the standard API (``docs/adr.md``): the development PSC and the second in production.

Addresses from the SafeID Integração documentation (pscsafeweb.safewebpss.com.br/Docs, read on
15/12/2026): ``…/Service/Microservice/OAuth/api/v0/oauth/{authorize,token,certificate-discovery,
signature}``. The platform's application is registered there by the product owner; its client id
and secret are the instance secrets ``safeid_client_id`` and ``safeid_client_secret``.
"""

from __future__ import annotations

from .standard import StandardPscBackend

HOST = "pscsafeweb.safewebpss.com.br"


class SafeIdBackend(StandardPscBackend):
    code = "safeid"
    label = "SafeID"
    base_url = f"https://{HOST}/Service/Microservice/OAuth/api/v0/oauth"
    client_id_secret = "safeid_client_id"  # noqa: S105 - the name of the app secret, not its value
    client_secret_secret = "safeid_client_secret"  # noqa: S105 - the name of the app secret, not its value
