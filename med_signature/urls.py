from django.urls import path

from . import views

app_name = "med_signature"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # Configuração › Prontuário › Assinatura digital: the clinic's A1 (the administrator).
    path("settings/", views.settings, name="settings"),
    path("settings/<uuid:certificate_id>/retire/", views.settings_retire, name="settings_retire"),
    # Assinatura digital, in the account menu: the professional's accounts at the PSC.
    path("mine/", views.mine, name="mine"),
    path("mine/link/", views.mine_link, name="mine_link"),
    path("mine/<uuid:certificate_id>/authorize/", views.mine_authorize, name="mine_authorize"),
    path("mine/<uuid:certificate_id>/retire/", views.mine_retire, name="mine_retire"),
    path("authorizations/<uuid:authorization_id>/", views.authorization, name="authorization"),
    path("authorizations/<uuid:authorization_id>/end/", views.mine_end, name="mine_end"),
    # The PSC's return (redirect_uri), registered at the PSC for each organization.
    path("psc/return/", views.psc_return, name="psc_return"),
    # #160: the author signs an issued exam report from its panel on the Prontuário.
    path("reports/<uuid:report_id>/sign/", views.report_sign, name="report_sign"),
    # #97: the author signs the signed encounter and the issued clinical document from their panels.
    path("encounters/<uuid:encounter_id>/sign/", views.encounter_sign, name="encounter_sign"),
    path("documents/<uuid:document_id>/sign/", views.document_sign, name="document_sign"),
]
