from django.urls import path

from . import views

app_name = "med_intake"
urlpatterns = [
    path("reviews/", views.pending, name="pending"),
    path("reviews/<uuid:patient_id>/", views.pending, name="patient_pending"),
    path("registration/<uuid:request_id>/", views.registration, name="registration"),
    path("patients/<uuid:patient_id>/", views.clinical, name="clinical"),
    path("patients/<uuid:patient_id>/include/", views.include, name="include"),
    path("patients/<uuid:patient_id>/<uuid:chart_id>/<uuid:encounter_id>/", views.clinical, name="import"),
    # The step "Pré-consulta" of the clinic setup assistant.
    path("setup/", views.setup, name="setup"),
    # Configurações › Prontuário › Pré-consulta (#172, #229): the forms and the form of each appointment type.
    path("settings/", views.settings, name="settings"),
    path("settings/forms/", views.settings_forms, name="settings_forms"),
    path("settings/forms/new/", views.form_new, name="form_new"),
    path("settings/forms/<uuid:form_id>/", views.form_detail, name="form"),
    path("settings/forms/<uuid:form_id>/edit/", views.form_edit, name="form_edit"),
    path("settings/forms/<uuid:form_id>/change/", views.form_change, name="form_change"),
    path("settings/forms/<uuid:form_id>/sections/<slug:section_key>/", views.section_edit, name="section_edit"),
    path(
        "settings/forms/<uuid:form_id>/sections/<slug:section_key>/questions/new/",
        views.question,
        name="question_new",
    ),
    path("settings/forms/<uuid:form_id>/questions/<slug:question_key>/", views.question, name="question"),
    path("settings/forms/<uuid:form_id>/versions/<uuid:version_id>/", views.version, name="version"),
    path("settings/types/", views.settings_types, name="settings_types"),
    path("settings/types/new/", views.type_link_add, name="type_link_add"),
    path("settings/types/<uuid:link_id>/", views.type_link, name="type_link"),
    # "Enviar pré-consulta" of the appointment page (#173): the requests and the link of each.
    path("appointments/<uuid:appointment_id>/send/", views.send, name="send"),
]
