"""Pages of the portal (``runtime.portal_urls``): ``/portal/<org>/apps/med_telehealth/``, for the external person (#133)."""

from django.urls import path

from . import portal_views

urlpatterns = [
    path("<uuid:appointment_id>/enter/", portal_views.enter, name="enter"),
]
