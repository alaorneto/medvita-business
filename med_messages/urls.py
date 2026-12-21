from django.urls import path

from . import inbox_views, views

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
    path("settings/surveys/", views.settings_survey_add, name="settings_survey_add"),
    path("settings/surveys/<uuid:rule_id>/", views.settings_survey, name="settings_survey"),
    # Configurações › Pesquisa de satisfação (#91): the NPS by professional.
    path("survey/", views.survey_report, name="survey_report"),
    # Configurações › Uso das mensagens (#92): the month by channel and the estimated cost.
    path("usage/", views.usage, name="usage"),
    # Campanhas (#129): the rail's "Relacionamento", for who changes the center.
    path("campaigns/", views.campaigns, name="campaigns"),
    path("campaigns/<uuid:campaign_id>/cancel/", views.campaign_cancel, name="campaign_cancel"),
    path("settings/templates/new/", views.settings_template, name="settings_template_new"),
    path("settings/templates/<uuid:template_id>/", views.settings_template, name="settings_template"),
    # Conversas (#120): the patients' messages to the clinic, on the rail's "Relacionamento".
    path("inbox/", inbox_views.inbox, name="inbox"),
    path("inbox/setup/", inbox_views.inbox_setup, name="inbox_setup"),
    path("inbox/settings/", inbox_views.inbox_settings, name="inbox_settings"),
    path("inbox/replies/", inbox_views.quick_replies, name="quick_replies"),
    path("inbox/<uuid:conversation_id>/", inbox_views.conversation, name="conversation"),
    path("inbox/<uuid:conversation_id>/reply/", inbox_views.reply, name="conversation_reply"),
    path("inbox/<uuid:conversation_id>/reopen/", inbox_views.reopen, name="conversation_reopen"),
    path("inbox/<uuid:conversation_id>/assignment/", inbox_views.assignment, name="conversation_assignment"),
    path("inbox/<uuid:conversation_id>/status/", inbox_views.status, name="conversation_status"),
]
