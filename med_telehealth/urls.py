from django.urls import path

from . import views

app_name = "med_telehealth"
urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.setup, name="setup"),
    path("settings/", views.settings, name="settings"),
    path("appointments/<uuid:appointment_id>/", views.room, name="room"),
    path("appointments/<uuid:appointment_id>/enter/", views.enter, name="enter"),
    path("appointments/<uuid:appointment_id>/link/", views.patient_link, name="link"),
    path("appointments/<uuid:appointment_id>/record/", views.record, name="record"),
    path("appointments/<uuid:appointment_id>/documents/<uuid:document_id>/", views.send_document, name="send_document"),
]
