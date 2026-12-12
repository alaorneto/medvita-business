from django.urls import path

from . import views

app_name = "med_messages"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # The "Mensagens" tab of the patient page (slot ``med_patients.tabs``).
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
    # Configurações › Mensagens (#88): the reminders of each schedule, the templates and the WhatsApp.
    path("settings/", views.settings, name="settings"),
    path("settings/whatsapp/", views.settings_whatsapp, name="settings_whatsapp"),
    path("settings/rules/", views.settings_rule_add, name="settings_rule_add"),
    path("settings/rules/<uuid:rule_id>/", views.settings_rule, name="settings_rule"),
    path("settings/templates/new/", views.settings_template, name="settings_template_new"),
    path("settings/templates/<uuid:template_id>/", views.settings_template, name="settings_template"),
]
