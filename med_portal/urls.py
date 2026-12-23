from django.urls import path

from . import views

app_name = "med_portal"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    path("patients/<uuid:patient_id>/access/", views.patient_access, name="patient_access"),
    path("patients/<uuid:patient_id>/invite/", views.invite, name="invite"),
    path("links/<uuid:link_id>/revoke/", views.revoke, name="revoke"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/portal/", views.settings_portal, name="settings_portal"),
    path("settings/terms/", views.settings_terms, name="settings_terms"),
    path("settings/terms/new/", views.settings_term_new, name="settings_term_new"),
    path("settings/terms/<uuid:term_id>/", views.settings_term, name="settings_term"),
]
