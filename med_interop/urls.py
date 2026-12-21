from django.urls import path

from . import views

app_name = "med_interop"
urlpatterns = [
    path("", views.home, name="home"),
    path("vaccines/", views.vaccines, name="vaccines"),
    path("vaccines/<uuid:vaccine_id>/", views.vaccine, name="vaccine"),
    # The "Vacinas" tab of the patient page (slot ``med_patients.tabs``).
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
    path("records/<uuid:record_id>/send/", views.send, name="send"),
    path("records/<uuid:record_id>/correct/", views.correct, name="correct"),
    # The FHIR export of a chart (#41): POST only, authorized on every request.
    path("charts/<uuid:chart_id>/export/", views.export_chart, name="export"),
    path("setup/", views.setup, name="setup"),
    # Configurações › Interoperabilidade: the establishment at the RNDS.
    path("settings/", views.settings, name="settings"),
]
