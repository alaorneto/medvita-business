"""The answer of a pre-visit form in the patient portal (#47): the person reaches it from the portal's home."""

from __future__ import annotations

from uuid import UUID

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from skeleton.web.views import portal_page

from . import portal


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def answer(request: HttpRequest, organization_id: UUID, request_id: UUID) -> HttpResponse:
    """The steps of the form, without the birth date: the portal's link already identifies the patient."""
    post = request.method == "POST"
    form = {key: request.POST.get(key, "") for key in request.POST} if post else {}
    template, context, status = portal.answer(actor=request.user, request_id=request_id, post=post, form=form)
    return render(request, template, {**context, "organization_id": organization_id}, status=status)
