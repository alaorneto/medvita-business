from django.urls import path

from . import inbox_views, views

app_name = "med_messages"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # The "Mensagens" tab of the patient page (slot ``med_patients.tabs``).
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
    # Configurações › Mensagens e portal (#228): one screen that leads to the first tab, and a page per tab.
    path("settings/", views.settings, name="settings"),
    path("settings/start/", views.settings_start, name="settings_start"),
    path("settings/reminders/", views.settings_reminders, name="settings_reminders"),
    path("settings/reminders/new/", views.settings_rule_add, name="settings_rule_add"),
    path("settings/reminders/<uuid:rule_id>/", views.settings_rule, name="settings_rule"),
    path("settings/surveys/", views.settings_surveys, name="settings_surveys"),
    path("settings/surveys/new/", views.settings_survey_add, name="settings_survey_add"),
    path("settings/surveys/<uuid:rule_id>/", views.settings_survey, name="settings_survey"),
    path("settings/templates/", views.settings_templates, name="settings_templates"),
    path("settings/templates/new/", views.settings_template, name="settings_template_new"),
    path("settings/templates/<uuid:template_id>/", views.settings_template, name="settings_template"),
    path("settings/whatsapp/", views.settings_whatsapp, name="settings_whatsapp"),
    path("settings/whatsapp/check/", views.settings_whatsapp_check, name="settings_whatsapp_check"),
    path("settings/usage/", views.settings_usage, name="settings_usage"),
    path("settings/conversations/", inbox_views.settings_inbox, name="settings_inbox"),
    # The addresses before #228, which lead to the pages above.
    path("survey/", views.survey_report, name="survey_report"),
    path("usage/", views.usage, name="usage"),
    # Campanhas (#129), from Mensagens, for who changes the center.
    path("campaigns/", views.campaigns, name="campaigns"),
    path("campaigns/new/", views.campaign_new, name="campaign_new"),
    path("campaigns/<uuid:campaign_id>/cancel/", views.campaign_cancel, name="campaign_cancel"),
    # Mensagens (#120, #228): the patients' messages to the clinic, and those forwarded to a professional.
    path("inbox/", inbox_views.inbox, name="inbox"),
    path("forwarded/", inbox_views.forwarded, name="forwarded"),
    path("inbox/setup/", inbox_views.inbox_setup, name="inbox_setup"),
    path("inbox/settings/", inbox_views.inbox_settings, name="inbox_settings"),
    path("inbox/replies/", inbox_views.quick_replies, name="quick_replies"),
    path("inbox/replies/new/", inbox_views.quick_reply_new, name="quick_reply_new"),
    path("inbox/<uuid:conversation_id>/", inbox_views.conversation, name="conversation"),
    path("inbox/<uuid:conversation_id>/reply/", inbox_views.reply, name="conversation_reply"),
    path("inbox/<uuid:conversation_id>/reopen/", inbox_views.reopen, name="conversation_reopen"),
    path("inbox/<uuid:conversation_id>/forward/", inbox_views.forward, name="conversation_forward"),
    path("inbox/<uuid:conversation_id>/assignment/", inbox_views.assignment, name="conversation_assignment"),
    path("inbox/<uuid:conversation_id>/status/", inbox_views.status, name="conversation_status"),
]
