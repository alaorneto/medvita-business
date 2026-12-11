from django.urls import path

from . import views

app_name = "med_messages"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # The "Mensagens" tab of the patient page (slot ``med_patients.tabs``).
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
]
