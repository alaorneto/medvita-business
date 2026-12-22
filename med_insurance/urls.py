from django.urls import path

from . import views

app_name = "med_insurance"
urlpatterns = [
    path("", views.home, name="home"),
    path("issue/", views.issue, name="issue"),
    path("guides/<uuid:guide_id>/discard/", views.discard, name="discard"),
    path("guides/<uuid:guide_id>/card/", views.choose_card, name="choose_card"),
    path("operators/", views.operators, name="operators"),
    path("operators/<uuid:operator_id>/", views.operator, name="operator"),
    path("tables/<uuid:table_id>/", views.table, name="table"),
    path("billing/", views.billing, name="billing"),
    path("batches/", views.batches, name="batches"),
    path("batches/<uuid:batch_id>/", views.batch, name="batch"),
    path("batches/<uuid:batch_id>/xml/", views.batch_file, name="batch_file"),
    path("statements/", views.statements, name="statements"),
    path("statements/<uuid:statement_id>/", views.statement, name="statement"),
    path("glosses/<uuid:gloss_id>/appeal/", views.appeal, name="appeal"),
    path("statements/<uuid:statement_id>/receive/", views.receive, name="receive"),
    path("statements/<uuid:statement_id>/accept-gloss/", views.accept_gloss, name="accept_gloss"),
    path("reconciliation/", views.reconciliation, name="reconciliation"),
    path("operators/<uuid:operator_id>/webservice/", views.webservice, name="webservice"),
    path("appointments/<uuid:appointment_id>/eligibility/", views.check_eligibility, name="check_eligibility"),
    path(
        "appointments/<uuid:appointment_id>/authorization/", views.request_authorization, name="request_authorization"
    ),
    path(
        "appointments/<uuid:appointment_id>/authorization/situation/",
        views.refresh_authorization,
        name="refresh_authorization",
    ),
    path("setup/", views.setup, name="setup"),
]
