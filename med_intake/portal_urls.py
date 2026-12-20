"""Pages of the portal (``runtime.portal_urls``): ``/portal/<org>/apps/med_intake/``, for the external person (#47)."""

from django.urls import path

from . import portal_views

urlpatterns = [
    path("<uuid:request_id>/", portal_views.answer, name="answer"),
]
