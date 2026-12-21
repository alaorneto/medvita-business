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
    # Resultados recebidos (#42): what the laboratories sent, checked and confirmed by a person.
    path("results/", views.results, name="results"),
    path("results/<uuid:result_id>/", views.result, name="result"),
    path("results/<uuid:result_id>/pdf/", views.result_pdf, name="result_pdf"),
    path("results/<uuid:result_id>/link/", views.result_link, name="result_link"),
    path("results/<uuid:result_id>/dismiss/", views.result_dismiss, name="result_dismiss"),
    path("setup/", views.setup, name="setup"),
    # Configurações › Interoperabilidade: the establishment at the RNDS.
    path("settings/", views.settings, name="settings"),
    # Configurações › Laboratórios (#42): the sources and their secrets, shown once.
    path("settings/labs/", views.labs, name="labs"),
    path("settings/labs/<uuid:source_id>/rotate/", views.lab_rotate, name="lab_rotate"),
    path("settings/labs/<uuid:source_id>/active/", views.lab_active, name="lab_active"),
]
