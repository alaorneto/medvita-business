"""Where "Mensagens" is in the menu of each person (#228): only presentation, every page authorizes.

Who reads the inbox has it under "Atendimento"; a professional, who only sees the conversations
forwarded to them, under "Meu trabalho", through a route of its own. Until the inbox exists, only who
manages the organization's access sees the entry, which leads to turning it on.
"""

from __future__ import annotations

from typing import Any


def _use(actor: Any) -> str:
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import InboxService

    def load() -> str:
        service = InboxService()
        if not service.is_set_up(actor=actor):
            return "answer" if "access.manage" in AccessService().capabilities(actor=actor) else ""
        try:
            service.inbox(actor=actor)
        except NotFound:
            return "forwarded" if service.can_receive(actor=actor) else ""
        return "answer"

    return request_memo("med_messages.menu", actor.pk, load)


def inbox_visible(*, actor: Any) -> bool:
    return _use(actor) == "answer"


def forwarded_visible(*, actor: Any) -> bool:
    return _use(actor) == "forwarded"


def waiting(*, actor: Any) -> int | None:
    """How many patients wait for an answer, beside the entry; nothing when nobody does."""
    from .service_api import InboxService

    return InboxService().waiting_count(actor=actor) or None


def register_menu() -> None:
    from skeleton.system.navigation_counts import register_navigation_count
    from skeleton.system.navigation_visibility import register_navigation_visibility

    register_navigation_visibility("med_messages:inbox", inbox_visible)
    register_navigation_visibility("med_messages:forwarded", forwarded_visible)
    register_navigation_count("med_messages:inbox", waiting)
    register_navigation_count("med_messages:forwarded", waiting)
