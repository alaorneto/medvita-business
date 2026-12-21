"""Pages of the portal (``runtime.portal_urls``): ``/portal/<org>/apps/med_prescription/``, for the external person (#131)."""

from django.urls import path

from . import portal_views

urlpatterns = [
    path("renovar/", portal_views.renewals, name="renewals"),
]
