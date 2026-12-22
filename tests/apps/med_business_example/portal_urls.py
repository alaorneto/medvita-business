"""Pages of the reference app in the portal (tests only)."""

from uuid import UUID

from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.views.decorators.http import require_safe

from skeleton.web.views import portal_page


@portal_page
@require_safe
def page(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    return HttpResponse("Material")


urlpatterns = [
    path("", page, name="home"),
    path("lista/", page, name="list"),
]
