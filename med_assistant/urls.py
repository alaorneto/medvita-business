from django.urls import path

from . import views

ENCOUNTER = "patients/<uuid:patient_id>/<uuid:chart_id>/<uuid:encounter_id>/"

app_name = "med_assistant"
urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.setup, name="setup"),
    # Configurações › Assistente: the screen of the manifest leads to the terms of use.
    path("settings/", views.settings, name="settings"),
    path("settings/terms/", views.settings_terms, name="settings_terms"),
    # The actions of the encounter draft (``med_records.encounter_draft_actions``).
    path(ENCOUNTER, views.encounter, name="encounter"),
    path(f"{ENCOUNTER}record/", views.record, name="record"),
    path(f"{ENCOUNTER}recordings/<uuid:recording_id>/status/", views.recording_status, name="recording_status"),
    path(f"{ENCOUNTER}drafts/<uuid:draft_id>/accept/", views.accept, name="accept"),
    path(f"{ENCOUNTER}drafts/<uuid:draft_id>/discard/", views.discard, name="discard"),
    path(f"{ENCOUNTER}summary/", views.encounter_summary, name="encounter_summary"),
    path(f"{ENCOUNTER}summary/<uuid:summary_id>/", views.summary, name="summary"),
    path(f"{ENCOUNTER}summary/<uuid:summary_id>/status/", views.summary_status, name="summary_status"),
]
