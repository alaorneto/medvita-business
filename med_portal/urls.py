from django.urls import path

from . import views

app_name = "med_portal"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    path("patients/<uuid:patient_id>/invite/", views.invite, name="invite"),
    path("links/<uuid:link_id>/revoke/", views.revoke, name="revoke"),
    path("settings/terms/", views.terms, name="terms"),
    path("settings/terms/<uuid:term_id>/", views.term, name="term"),
]
