"""Pages of the portal, for the external person (``runtime.portal_urls``): ``/portal/<org>/apps/med_portal/``."""

from django.urls import path

from . import portal_views

urlpatterns = [
    path("", portal_views.home, name="home"),
]
